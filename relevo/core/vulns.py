"""From an analysis report to stories: findings grouped so that one story fixes one thing.

A vulnerable dependency reported five times is one update, not five tickets. Findings in code are
grouped by rule. Groups are ordered by the worst severity they contain, and a group that already
has an open story is shown with it instead of being offered again.
"""
from __future__ import annotations

import re

import json
import time

from ..connectors._http import ConnectorError
from ..connectors.sonar import Sonar
from . import reports

ORDER = ["critical", "high", "medium", "low", "info"]
LABEL = {"critical": "Crítica", "high": "Alta", "medium": "Media", "low": "Baja"}


def _package(text: str) -> tuple[str, str]:
    name, _, version = (text or "").strip().partition(" ")
    return name, version.strip()


def _target(findings: list[dict]) -> str:
    """The highest fixed version any finding of the group names: updating to it closes them all."""
    versions = []
    for f in findings:
        versions += re.findall(r"\d+(?:\.\d+)+", f.get("fix") or "")
    key = lambda v: tuple(int(x) for x in v.split("."))
    return max(versions, key=key) if versions else ""


def groups(service, repo: str) -> dict:
    path = (service._read_me().get("repos") or {}).get(repo, "")
    if not path:
        return {"repo": repo, "linked": False, "groups": [], "files": [], "errors": []}
    read = reports.read_folder(path, service.profile["scans"]["reports"])
    fetched = _store(service, repo)
    if fetched.is_file():        # what «Traer del servidor» saved for this repository; it is not written into the checkout
        try:
            read["findings"] = read["findings"] + reports.parse(json.loads(fetched.read_text(encoding="utf-8")))
            read["files"] = read["files"] + ["servidor de análisis"]
        except (ValueError, OSError) as e:
            read["errors"] = read["errors"] + [f"informe del servidor: {e}"]
    by_key: dict[str, list] = {}
    for f in read["findings"]:
        name, _ = _package(f.get("package", ""))
        by_key.setdefault(("pkg:" + name.lower()) if name else ("rule:" + (f.get("rule") or f.get("title") or "")), []).append(f)
    cards = [c for c in service._cards().values() if c["record"]["repo"] == repo and c["record"]["kind"] == "Vulnerabilidad"]
    out = []
    for key, items in by_key.items():
        worst = min((f["severity"] for f in items), key=lambda s: ORDER.index(s) if s in ORDER else len(ORDER))
        if key.startswith("pkg:"):
            name, version = _package(items[0]["package"])
            target = _target(items)
            title = f"Actualizar {name}" + (f" a {target}" if target else "") + f" ({len(items)} {'aviso' if len(items) == 1 else 'avisos'})"
            match = lambda c: _package(c["record"].get("package", ""))[0].lower() == name.lower()
            group = {"kind": "dependencia", "package": name, "version": version, "fixed": target}
        else:
            rule = key[5:]
            files = sorted({f["file"] for f in items if f["file"]})
            title = f"Corregir {rule}: {items[0]['title']}"[:160]
            match = lambda c, rule=rule: rule and rule in (c["record"].get("alert") or "")
            group = {"kind": "código", "package": ", ".join(files)[:200], "version": "", "fixed": ""}
        card = next((c for c in cards if match(c)), None)
        group.update(key=key, title=title, severity=worst, count=len(items), rules=sorted({f["rule"] for f in items if f["rule"]})[:12],
                     findings=[{"rule": f["rule"], "title": f["title"], "file": f["file"], "line": f["line"], "fix": f["fix"]} for f in items[:20]],
                     card=card["id"] if card else "", ticket=card["record"]["ticket"] if card else "")
        out.append(group)
    out.sort(key=lambda g: (ORDER.index(g["severity"]) if g["severity"] in ORDER else len(ORDER), -g["count"], g["title"]))
    return {"repo": repo, "linked": True, "groups": out, "files": read["files"], "errors": read["errors"]}


def _store(service, repo: str):
    return service.data / "informes" / (re.sub(r"[^\w.-]", "_", repo) + ".json")


def _server(service) -> dict:
    cfg = service.profile["scans"].get("sonar") or {}
    return {"url": cfg.get("url", ""), "projects": cfg.get("projects") or {}, "token": bool(service._saved_tokens().get("sonar"))}


def overview(service) -> dict:
    names = sorted({*(service._read_me().get("repos") or {})})
    server = _server(service)
    out = []
    for n in names:
        g = groups(service, n)
        stored = _store(service, n)
        g["server"] = {"project": server["projects"].get(n, ""), "fetched": stored.stat().st_mtime if stored.is_file() else 0}
        out.append(g)
    return {"repos": out, "server": {"url": server["url"], "token": server["token"]}}


def fetch(service, repo: str) -> dict:
    """Brings the open issues of this repository from the analysis server and keeps them on this workstation."""
    server = _server(service)
    project = server["projects"].get(repo, "")
    token = service._saved_tokens().get("sonar", "")
    if not (server["url"] and project):
        raise ValueError("El perfil del equipo no dice qué proyecto del servidor de análisis corresponde a este repositorio (scans.sonar).")
    if not token:
        raise ValueError("Falta el token del servidor de análisis en este puesto.")
    try:
        found = Sonar(server["url"], token).issues(project)
    except ConnectorError as e:
        raise ValueError(f"El servidor de análisis no contestó: {e}")
    path = _store(service, repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    generic = [{"tool": f["tool"], "rule": f["rule"], "severity": f["severity"], "title": f["title"], "file": f["file"], "line": f["line"]} for f in found]
    path.write_text(json.dumps({"findings": generic, "fetched": time.time(), "project": project}, ensure_ascii=False), encoding="utf-8")
    return {"repo": repo, "count": len(found)}


def open_stories(service, repo: str, keys: list[str]) -> dict:
    """One vulnerability story per chosen group. A group that already has a story is skipped."""
    wanted, made, skipped = set(keys), [], []
    known = service.profile["repositories"].get(repo) or {}
    for g in groups(service, repo)["groups"]:
        if g["key"] not in wanted:
            continue
        if g["card"]:
            skipped.append(g["title"])
            continue
        details = "\n".join(f"- {f['rule']} · {f['title']}" + (f" ({f['file']}" + (f":{f['line']}" if f["line"] else "") + ")" if f["file"] else "")
                            + (f" → {f['fix']}" if f["fix"] else "") for f in g["findings"])
        record = {"title": g["title"], "owner": service.author, "repo": repo, "kind": "Vulnerabilidad",
                  "severity": LABEL.get(g["severity"], "Por confirmar"), "alert": ", ".join(g["rules"])[:300],
                  "package": (g["package"] + (" " + g["version"] if g["version"] else ""))[:300], "affected": g["version"], "fixed": g["fixed"],
                  "details": details[:1800]}
        if known.get("component"):
            record["component"] = known["component"]
        made.append(service.create(record, summary="Abierta desde el informe de análisis")["id"])
    return {"created": made, "skipped": skipped}
