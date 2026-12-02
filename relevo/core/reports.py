"""Readers for security reports. Reports are data: nothing in them is executed."""
from __future__ import annotations

import json
from pathlib import Path

from . import findings as F


def _sarif(doc: dict) -> list[dict]:
    out = []
    for run in doc.get("runs") or []:
        tool = ((run.get("tool") or {}).get("driver") or {}).get("name") or "sarif"
        rules = {r.get("id"): r for r in ((run.get("tool") or {}).get("driver") or {}).get("rules") or [] if isinstance(r, dict)}
        for res in run.get("results") or []:
            rule = res.get("ruleId") or ""
            meta = rules.get(rule) or {}
            level = res.get("level") or (meta.get("defaultConfiguration") or {}).get("level") or "warning"
            sev = (res.get("properties") or {}).get("security-severity") or (meta.get("properties") or {}).get("security-severity")
            if sev is not None:
                try:
                    s = float(sev)
                    level = "critical" if s >= 9 else "high" if s >= 7 else "medium" if s >= 4 else "low"
                except (TypeError, ValueError):
                    pass
            loc = ((res.get("locations") or [{}])[0].get("physicalLocation") or {})
            file = (loc.get("artifactLocation") or {}).get("uri") or ""
            region = loc.get("region") or {}
            msg = (res.get("message") or {}).get("text") or (meta.get("shortDescription") or {}).get("text") or rule
            anchor = (res.get("partialFingerprints") or {}).get("primaryLocationLineHash") or (region.get("snippet") or {}).get("text") or msg
            out.append(F.make(tool, rule, level, msg[:300], file, region.get("startLine") or 0, anchor=str(anchor)))
    return out


def _npm_audit(doc: dict) -> list[dict]:
    out = []
    for name, v in (doc.get("vulnerabilities") or {}).items():
        via = [x for x in v.get("via") or [] if isinstance(x, dict)]
        title = via[0].get("title") if via else f"Dependencia vulnerable: {name}"
        fix = v.get("fixAvailable")
        fix_text = f"Actualizar a {fix.get('name')}@{fix.get('version')}" if isinstance(fix, dict) else ("Hay corrección disponible" if fix else "")
        out.append(F.make("npm-audit", str(via[0].get("source") if via else name), v.get("severity"), title, "package-lock.json",
                          package=f"{name} {v.get('range', '')}".strip(), fix=fix_text, anchor=name))
    return out


def _pip_audit(doc) -> list[dict]:
    deps = doc.get("dependencies") if isinstance(doc, dict) else doc
    out = []
    for dep in deps or []:
        for vuln in dep.get("vulns") or []:
            fixes = vuln.get("fix_versions") or []
            out.append(F.make("pip-audit", vuln.get("id", ""), "high", (vuln.get("description") or vuln.get("id") or "")[:300],
                              "poetry.lock", package=f"{dep.get('name')} {dep.get('version')}",
                              fix=("Actualizar a " + ", ".join(fixes)) if fixes else "", anchor=f"{dep.get('name')}|{vuln.get('id')}"))
    return out


def _generic(doc) -> list[dict]:
    items = doc.get("findings") or doc.get("issues") or [] if isinstance(doc, dict) else doc
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        out.append(F.make(it.get("tool") or "informe", str(it.get("rule") or it.get("id") or ""), it.get("severity"),
                          str(it.get("title") or it.get("message") or "")[:300], it.get("file") or it.get("component") or "",
                          it.get("line") or 0, package=it.get("package") or "", fix=it.get("fix") or ""))
    return out


def parse(doc) -> list[dict]:
    if isinstance(doc, dict) and "runs" in doc:
        return _sarif(doc)
    if isinstance(doc, dict) and "vulnerabilities" in doc and "auditReportVersion" in doc:
        return _npm_audit(doc)
    if (isinstance(doc, dict) and "dependencies" in doc) or (isinstance(doc, list) and doc and "vulns" in doc[0]):
        return _pip_audit(doc)
    return _generic(doc)


def inspect_sarif(report: dict) -> list[dict]:
    """Offline SARIF view: rule, level, path, message for each result."""
    return [{"rule": f["rule"], "level": f["severity"], "path": f["file"], "message": f["title"], "line": f["line"]}
            for f in _sarif(report)]


def read_folder(repo: str, patterns: list[str]) -> dict:
    """All findings from the report files of a checkout. Returns {"findings", "files", "errors", "newest"}."""
    root = Path(repo)
    findings, files, errors, newest, seen = [], [], [], 0.0, set()
    for pat in patterns:
        for p in sorted(root.glob(pat)):
            if not p.is_file() or p in seen or p.stat().st_size > 20_000_000:
                continue
            seen.add(p)
            try:
                found = parse(json.loads(p.read_text(encoding="utf-8-sig")))
            except (ValueError, OSError) as e:
                errors.append(f"{p.name}: {e}")
                continue
            files.append(p.relative_to(root).as_posix())
            newest = max(newest, p.stat().st_mtime)
            findings.extend(found)
    uniq = {f["id"]: f for f in findings}
    return {"findings": list(uniq.values()), "files": files, "errors": errors, "newest": newest}
