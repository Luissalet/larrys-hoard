"""Editable team policy. Updates replicate over the team's existing event log."""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import nullcontext
from datetime import datetime, timezone
import os
import subprocess

from . import findings

REPO_FILES = ("AGENTS.md", ".github/copilot-instructions.md")
REPO_FILE_LIMIT = 4096


def repository_instructions(repo, base):
    """Read regular blobs from the task's common ancestor with its trusted base, without fetching."""
    receipt = {"base": base, "commit": "", "files": [], "status": "base no disponible"}
    excerpts = []
    if not repo or not base:
        return receipt, excerpts
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1", "LC_ALL": "C"}

    def git(*args):
        return subprocess.run(["git", "--no-replace-objects", "-C", str(repo), *args],
                              capture_output=True, env=env, timeout=10)

    try:
        if git("check-ref-format", "refs/heads/" + base).returncode:
            return receipt, excerpts
        local_only = not git("remote").stdout.strip()
        ref = ("refs/heads/" if local_only else "refs/remotes/origin/") + base
        ancestor = git("merge-base", "HEAD", ref)
        if ancestor.returncode:
            return receipt, excerpts
        commit = ancestor.stdout.decode("ascii").strip()
        receipt.update(base=(base if local_only else "origin/" + base), commit=commit)
        entries = git("ls-tree", "-l", "-z", commit, "--", *REPO_FILES)
        if entries.returncode:
            return receipt, excerpts
        receipt["status"] = "sin archivos"
        for raw in entries.stdout.split(b"\0"):
            if not raw:
                continue
            attr, path = raw.decode("ascii").split("\t", 1)
            mode, kind, blob, size = attr.split()
            if path not in REPO_FILES:
                continue
            file = {"path": path, "blob": blob}
            receipt["files"].append(file)
            if mode not in ("100644", "100755") or kind != "blob":
                file["status"] = "tipo no admitido"
                continue
            file["bytes"] = int(size)
            if file["bytes"] > REPO_FILE_LIMIT:
                file["status"] = "supera 4 KiB"
                continue
            data = git("cat-file", "blob", blob)
            try:
                body = data.stdout.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                body = ""
            if data.returncode or not body or any(ord(c) < 32 and c not in "\r\n\t" for c in body):
                file["status"] = "sin texto UTF-8 legible"
                continue
            if findings.scan_added_lines([(path, n, line) for n, line in enumerate(body.splitlines(), 1)]):
                file["status"] = "posible credencial"
                continue
            file["status"] = "incluido"
            excerpts.append({"path": path, "instructions": body})
        if receipt["files"]:
            receipt["status"] = "leído"
    except (OSError, subprocess.TimeoutExpired, ValueError):
        receipt["status"] = "lectura incompleta"
    return receipt, excerpts

EVENT = "rules.changed"
MERGE_POLICY_LOCK = "rules:merge-dispatch"
ROOT = "base"
DEFAULTS = {"instructions": "", "max_fix": None, "approvals": None,
            "pause_push": None, "pause_merge": None, "review": None, "merge_freeze": None}
BOOLEANS = ("pause_push", "pause_merge", "review")
LIMITS = {"max_fix": 10, "approvals": 20}


class RulesConflict(ValueError):
    def __init__(self, current):
        super().__init__("Otra persona ha actualizado estas reglas. Compara ambas versiones para guardar tu borrador.")
        self.current = current


def _instant(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:\d\d)", value):
        raise ValueError("Indica la fecha, la hora y la zona horaria de la congelación.")
    if not value.endswith("Z") and (int(value[-5:-3]) > 23 or int(value[-2:]) > 59):
        raise ValueError("El desplazamiento de la zona horaria no es válido.")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("La fecha de la congelación no es válida.") from None


def _window(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"start", "end"}:
        raise ValueError("La ventana de congelación necesita inicio y fin.")
    start, end = _instant(value["start"]), _instant(value["end"])
    if start >= end:
        raise ValueError("El fin de la congelación debe ser posterior al inicio.")
    return {k: t.isoformat().replace("+00:00", "Z") for k, t in (("start", start), ("end", end))}


def _clean(values):
    if not isinstance(values, dict) or set(values) != set(DEFAULTS):
        raise ValueError("El formulario de reglas está incompleto.")
    text = values["instructions"]
    if not isinstance(text, str) or len(text) > 4000 or any(ord(c) < 32 and c not in "\r\n\t" for c in text):
        raise ValueError("Las instrucciones deben contener texto de hasta 4 000 caracteres.")
    for key, top in LIMITS.items():
        n = values[key]
        if n is not None and (type(n) is not int or not 0 <= n <= top):
            raise ValueError(f"El valor de {key} debe ser un entero entre 0 y {top}.")
    for key in BOOLEANS:
        if values[key] is not None and type(values[key]) is not bool:
            raise ValueError("Selecciona una opción válida para las paradas y la revisión.")
    return {**values, "instructions": text.replace("\r\n", "\n").strip(), "merge_freeze": _window(values["merge_freeze"])}


def _empty():
    return {"revision": ROOT, "values": dict(DEFAULTS), "author": "", "time": None,
            "conflicts": [], "snapshots": {ROOT: dict(DEFAULTS)}}


def _scopes(service):
    scopes = {"team": _empty()}
    cfg = service.profile.data
    names = set(service.me().get("repos", {})) | set(cfg.get("repositories", {})) | set((cfg.get("forge") or {}).get("repos", {}))
    for name in names:
        scopes["repo:" + name] = _empty()
    for event in service.log.all():
        if event.get("type") != EVENT:
            continue
        data = event.get("data") or {}
        scope = data.get("scope")
        if not isinstance(scope, str) or (scope != "team" and not scope.startswith("repo:")):
            continue
        state = scopes.setdefault(scope, _empty())
        changes, previous = data.get("changes"), data.get("previous")
        if not isinstance(changes,dict) or not isinstance(previous,dict) or any(k not in DEFAULTS for k in changes):
            continue
        try:
            proposal = _clean({**state["values"], **changes})
        except ValueError:
            continue
        clash = any(state["values"][k] not in (previous.get(k), v) for k, v in changes.items())
        if clash:
            state["conflicts"].append({"id":event["id"], "author":event["author"], "changes":dict(changes)})
        else:
            state["values"] = proposal
            state["author"] = event["author"]
            state["time"] = event["ts"]
            removed = data.get("resolve", [])
            if isinstance(removed,list):
                state["conflicts"] = [c for c in state["conflicts"] if c["id"] not in removed]
        state["revision"] = hashlib.sha256((state["revision"] + "|" + event["id"]).encode()).hexdigest()[:20]
        state["snapshots"][state["revision"]] = dict(state["values"])
    return scopes


def _defaults(service):
    cfg = service.profile["chain"]
    gates = cfg.get("gates") or []
    return {"instructions":"", "max_fix":cfg.get("max_fix",3), "approvals":cfg.get("approvals",1),
            "pause_push":"subir" in gates,"pause_merge":"fusionar" in gates,"review":cfg.get("review",True), "merge_freeze":[]}


def _effective(base, values):
    result = dict(base)
    for k in DEFAULTS:
        if k == "instructions":
            result[k] = "\n\n".join(s for s in (base[k], values[k]) if s)
        elif k == "merge_freeze":
            result[k] = base[k] + ([values[k]] if values[k] else [])
        elif values[k] is not None:
            result[k] = values[k]
    return result


def _published(service, scopes):
    base = _defaults(service)
    team = _effective(base,scopes["team"]["values"])
    out = []
    for key in sorted(scopes,key=lambda k:(k!="team",k.casefold())):
        entry = scopes[key]
        parent = base if key=="team" else team
        out.append({"id":key,"label":"Todo el equipo" if key=="team" else key[5:],
                    **{k:v for k,v in entry.items() if k!="snapshots"},
                    "inherited":parent,"effective":_effective(parent,entry["values"])})
    return {"scopes":out}


def view(service):
    return _published(service,_scopes(service))


def save(service, body):
    if not isinstance(body,dict):
        raise ValueError("Se esperaba un formulario de reglas.")
    scope, revision = body.get("scope"), body.get("revision")
    if not isinstance(scope,str) or not isinstance(revision,str):
        raise ValueError("Falta el ámbito o la revisión.")
    submitted = body.get("values")
    if not isinstance(submitted, dict):
        raise ValueError("El formulario de reglas está incompleto.")
    # A previous client cannot remove a policy field it never received.
    values = _clean({"merge_freeze": None, **submitted})
    resolve = body.get("resolve",[])
    if not isinstance(resolve,list) or any(not isinstance(v,str) for v in resolve):
        raise ValueError("Lista de propuestas concurrentes no válida.")
    freeze_lock = service.log.exclusive(MERGE_POLICY_LOCK) if "merge_freeze" in submitted else nullcontext()
    with freeze_lock, service._lock:
        scopes = _scopes(service)
        if scope not in scopes:
            raise ValueError("Selecciona el equipo o un repositorio registrado.")
        entry = scopes[scope]
        old = entry["snapshots"].get(revision)
        clash = old is None
        changes = {} if old is None else {k:values[k] for k in submitted if old[k]!=values[k]}
        clash |= old is not None and any(entry["values"][k] not in (old[k],v) for k,v in changes.items())
        if clash or any(i not in {c["id"] for c in entry["conflicts"]} for i in resolve):
            raise RulesConflict(_published(service,scopes))
        changes={k:v for k,v in changes.items() if entry["values"][k]!=v}
        if changes or resolve:
            service.log.append("", EVENT, {"scope":scope, "changes":changes,
                "previous":{k:old[k] for k in changes}, "resolve":resolve})
        return view(service)


def frozen_until(service, repo, now=None):
    """End of the current continuous team/repository freeze, including adjoining windows."""
    scopes = _scopes(service)
    windows = []
    for scope in ("team", "repo:" + repo):
        window = scopes.get(scope, {}).get("values", {}).get("merge_freeze")
        if window:
            windows.append((_instant(window["start"]), _instant(window["end"])))
    now = now or datetime.now(timezone.utc)
    end = None
    for start, stop in sorted(windows):
        if start <= (end or now) and stop > now:
            end = max(end or stop, stop)
    return end.isoformat().replace("+00:00", "Z") if end else None


def for_run(service, repo):
    scopes=_scopes(service)
    team=scopes["team"]
    local=scopes.get("repo:"+repo,_empty())
    effective=_effective(_effective(_defaults(service),team["values"]),local["values"])
    cfg=dict(service.profile["chain"])
    cfg.update({k:effective[k] for k in ("max_fix","approvals","review")})
    gates=[g for g in cfg.get("gates",[]) if g not in ("subir","fusionar")]
    cfg["gates"]=gates+[g for g,k in (("subir","pause_push"),("fusionar","pause_merge")) if effective[k]]
    text=""
    for label,entry in (("Team", team),("Repository "+repo,local)):
        if entry["values"]["instructions"]:
            text += "\n\n"+label+" working instructions:\n"+entry["values"]["instructions"]
    revision=hashlib.sha256(json.dumps({"policy":effective,"team":team["revision"],"repo":local["revision"]},
                                      ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:16]
    receipt={"id":revision,"team":team["revision"],"repo":local["revision"]}
    return cfg,text,receipt

