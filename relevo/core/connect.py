"""Connecting a workstation with as little typing as possible.

Everything here looks at what the machine already has: git and its remotes, the
credentials git or the forge command line already hold, the editor and its
extensions, the system proxy. Each connection can be tried with a harmless read.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from ..agents import engines
from ..connectors._http import ConnectorError
from ..connectors.github import GitHub
from ..connectors.jira import Jira

_TOKEN_CACHE: dict[str, tuple[float, str, str]] = {}
_USER_CACHE: dict = {}


def _out(argv: list[str], cwd: str | None = None, timeout: float = 10, stdin: str | None = None, env: dict | None = None) -> str:
    exe = shutil.which(argv[0])
    if not exe:
        return ""
    cmd = ["cmd", "/c", exe, *argv[1:]] if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")) else [exe, *argv[1:]]
    try:
        p = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           env={**os.environ, **(env or {})}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return p.stdout.strip() if p.returncode == 0 else ""


# -- git remotes ---------------------------------------------------------------
def parse_remote(url: str) -> dict | None:
    """host, owner/repo and name from an https or ssh remote."""
    m = re.match(r"(?:https?://(?:[^@/]+@)?|ssh://(?:[^@/]+@)?|[^@/]+@)([^/:]+)(?::\d+)?[:/](.+?)(?:\.git)?/?$", url.strip())
    if not m:
        return None
    host, path = m.group(1), m.group(2)
    url = url.strip()
    kind, web = "github", f"https://{host}"
    scm = re.match(r"(?:(.*?)/)?scm/(.+)$", path)           # https clone of a self-hosted server: [context/]scm/PROJECT/repo
    if scm:
        kind, path = "bitbucket", scm.group(2)
        web += "/" + scm.group(1) if scm.group(1) else ""
    elif re.search(r"(^|[.-])bitbucket([.-]|$)", host, re.I) or re.search(r":7999/", url):
        kind = "bitbucket"                                   # ssh clone: the web context is not in the remote
    elif re.search(r"(^|[.-])gitlab([.-]|$)", host, re.I):
        kind = "gitlab"
    path = re.sub(r"^projects/", "", path)
    return {"host": host, "path": path, "name": path.split("/")[-1], "url": url, "kind": kind, "web": web}


def api_for(host: str, kind: str = "github", web: str = "") -> str:
    if kind == "bitbucket":
        return (web or f"https://{host}").rstrip("/") + "/rest/api/1.0"
    return "https://api.github.com" if host.lower() == "github.com" else f"https://{host}/api/v3"


def scan_repos(root: str, depth: int = 3, limit: int = 400) -> list[dict]:
    """Checkouts under a folder, each with its remote. Does not descend into a checkout."""
    found, base = [], Path(root)
    if not base.is_dir():
        return found
    stack = [(base, 0)]
    while stack and len(found) < limit:
        folder, d = stack.pop()
        if (folder / ".git").exists():
            url = _out(["git", "-C", str(folder), "remote", "get-url", "origin"])
            info = parse_remote(url) if url else None
            entry = {"path": str(folder.resolve()), "name": (info or {}).get("name") or folder.name}
            if info:
                entry.update(host=info["host"], remote_path=info["path"], kind=info["kind"], web=info["web"])
                entry["github_candidate"] = info["kind"] == "github"
                entry["supported"] = info["kind"] in ("github", "bitbucket")
            found.append(entry)
            continue
        if d >= depth:
            continue
        try:
            for child in folder.iterdir():
                if child.is_dir() and not child.name.startswith((".", "$")) and child.name not in ("node_modules", "__pycache__", "venv", ".venv"):
                    stack.append((child, d + 1))
        except OSError:
            pass
    return sorted(found, key=lambda r: r["name"].lower())


# -- credentials the machine already has -----------------------------------------
def found_token(host: str) -> tuple[str, str]:
    """A token for the forge host from the forge command line or from git's credential store. ("", "") when there is none.

    Nothing is written anywhere: the token is asked again when it is needed (kept in memory for ten minutes).
    """
    hit = _TOKEN_CACHE.get(host)
    if hit and time.time() - hit[0] < 600:
        return hit[1], hit[2]
    token, source = _out(["gh", "auth", "token", "--hostname", host], timeout=6), "la sesión de gh"
    if not token:
        # never let this open a sign-in window or a prompt: it only reads what is already stored
        reply = _out(["git", "-c", "credential.interactive=false", "credential", "fill"], stdin=f"protocol=https\nhost={host}\n\n", timeout=8,
                     env={"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "", "SSH_ASKPASS": ""})
        m = re.search(r"^password=(.+)$", reply, re.M)
        token, source = (m.group(1).strip() if m else ""), "el gestor de credenciales de git"
        u = re.search(r"^username=(.+)$", reply, re.M)
        _USER_CACHE[host] = u.group(1).strip() if u and m else ""
    if len(token) < 8 or " " in token:
        token, source = "", ""
    _TOKEN_CACHE[host] = (time.time(), token, source)
    return token, source


def found_user(host: str) -> str:
    """The user name stored beside the credential ``found_token`` returned, when it came from git."""
    found_token(host)
    return _USER_CACHE.get(host, "")


def host_of(api: str) -> str:
    host = re.sub(r"^https?://", "", api).split("/")[0]
    return "github.com" if host == "api.github.com" else host


# -- the picture of this workstation ------------------------------------------------
def editor() -> dict:
    version = _out(["code", "--version"], timeout=12)
    if not version:
        return {"installed": False}
    ext = _out(["code", "--list-extensions"], timeout=20).lower().split()
    return {"installed": True, "version": version.splitlines()[0], "copilot": any(e.startswith("github.copilot") for e in ext),
            "bridge": any("relevo" in e for e in ext)}


def install_bridge() -> str:
    vsix = Path(__file__).resolve().parents[1] / "copilot" / "relevo-copilot.vsix"
    if not vsix.is_file():
        raise ValueError("No se encuentra el paquete de la extensión.")
    if not shutil.which("code"):
        raise ValueError("No se encuentra VS Code en este puesto (comando «code»).")
    out = _out(["code", "--install-extension", str(vsix), "--force"], timeout=90)
    if not out:
        raise ValueError("VS Code no dejó instalar la extensión. Puede que el puesto solo admita extensiones aprobadas.")
    return "Extensión instalada. En VS Code: paleta de comandos → «Larry's Hoard: Conectar modelo»."


def select_jira_browser(service, enable):
    from ..connectors.jira import BrowserJira
    cfg = service.profile["jira"]
    url = cfg.get("url", "").rstrip("/")
    if enable:
        if not url:
            raise ValueError("Configura primero la dirección de Jira en el perfil.")
        try:
            detail = BrowserJira(url, service.data).verify(cfg.get("project", ""))
        except ConnectorError as exc:
            return {"ok": False, "detail": str(exc)}
    else:
        detail = "Sesión de Jira desvinculada del conector de lectura."
    with service._lock:
        me = service._read_me()
        if enable:
            me["jira_browser_url"] = url
        else:
            me.pop("jira_browser_url", None)
        service._write_me(me)
    return {"ok": True, "detail": detail}


def overview(service) -> dict:
    p, me = service.profile, service._read_me()
    api, jira_url = p["forge"].get("api", ""), p["jira"].get("url", "")
    saved = service._saved_tokens()
    names = sorted({*p["repositories"], *(p["forge"].get("repos") or {}), *(me.get("repos") or {}),
                    *(c["record"]["repo"] for c in service._cards().values() if c["record"]["repo"])})
    host = host_of(api) if api else ""
    token, source = (saved.get("forge", ""), "guardado en este puesto") if saved.get("forge") else (found_token(host) if host else ("", ""))
    cur = service.engine()
    proxies = urllib.request.getproxies()
    from ..browser import pw
    return {
        "git": {"version": _out(["git", "--version"]).replace("git version ", ""), "name": _out(["git", "config", "--global", "user.name"]),
                "email": _out(["git", "config", "--global", "user.email"])},
        "repos": [{"name": n, "path": (me.get("repos") or {}).get(n, ""), "forge": (p["forge"].get("repos") or {}).get(n, "")} for n in names],
        "scan_root": me.get("scan_root", ""),
        "forge": {"api": api, "host": host, "kind": service.forge_kind() if api else "", "connected": bool(api and token), "source": source,
                  "token_page": ("" if not host else re.sub(r"/rest/api/[\d.]+$", "", api) + "/account" if service.forge_kind() == "bitbucket"
                                 else f"https://{host}/settings/tokens/new?scopes=repo&description=Larry%27s%20Hoard")},
        "jira": {"url": jira_url, "connected": bool(jira_url and saved.get("jira")), "project": p["jira"].get("project", ""),
                 "browser_session": bool(jira_url and service._read_me().get("jira_browser_url") == jira_url.rstrip("/")),
                 "token_page": (jira_url.rstrip("/") + "/secure/ViewProfile.jspa?selectedTab=com.atlassian.pats.pats-plugin:jira-user-personal-access-tokens"
                                if jira_url and "atlassian.net" not in jira_url else "https://id.atlassian.com/manage-profile/security/api-tokens" if jira_url else ""),
                 "export": me.get("jira_export", "")},
        "tokens_where": service.secrets.where,
        "engines": {"current": cur["name"] if cur else "", "label": cur["label"] if cur else "", "list": service.engine_list(), "editor": editor()},
        "browser": pw.status(),
        "network": {"proxy": proxies.get("https") or proxies.get("http") or "", "certificates": "almacén del sistema"},
        "python": sys.version.split()[0],
    }


# -- actions ---------------------------------------------------------------------------
def link_repos(service, root: str) -> dict:
    """Finds checkouts under ``root`` and links the ones the team knows by name. Proposes the forge when the profile has none."""
    found = scan_repos(root)
    me = service._read_me()
    known = {*service.profile["repositories"], *(service.profile["forge"].get("repos") or {}),
             *(c["record"]["repo"] for c in service._cards().values() if c["record"]["repo"])}
    repos = dict(me.get("repos") or {})
    linked = []
    for r in found:
        if (r["name"] in known or not known) and repos.get(r["name"]) != r["path"]:
            repos[r["name"]] = r["path"]
            linked.append(r["name"])
    service.set_me({"repos": repos, "scan_root": root})
    hosts = sorted({r["host"] for r in found if r.get("host")})
    proposal = None
    unsupported = sorted({r["host"] for r in found if r.get("host") and not r["supported"]})
    if len(hosts) == 1 and not unsupported and not service.profile["forge"].get("api"):
        with_remote = [r for r in found if r.get("host")]
        kind = with_remote[0]["kind"]
        web = next((r["web"] for r in with_remote if r["web"].count("/") > 2), with_remote[0]["web"])   # an https remote knows the context
        proposal = {"kind": kind, "api": api_for(hosts[0], kind, web), "repos": {r["name"]: r["remote_path"] for r in with_remote}}
    return {"found": found, "linked": linked, "proposal": proposal, "manual_hosts": unsupported}


def save_team_forge(service, api: str, repos: dict, kind: str = "") -> None:
    """Writes the forge of the team into the shared profile, so the rest of the team does not have to."""
    path = service.team / "perfil.json"
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    forge = data.setdefault("forge", {})
    forge.update(kind=kind if kind in ("github", "bitbucket") else "bitbucket" if "/rest/api/1" in api else "github", api=api.rstrip("/"))
    forge["repos"] = {**(forge.get("repos") or {}), **{k: v for k, v in repos.items() if re.fullmatch(r"[\w.-]+/[\w./-]+", v or "")}}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    service.reload_profile()


def diagnostic(service) -> dict:
    """What a person can paste to whoever helps them: every check, no tokens, no personal paths."""
    view = overview(service)
    home = str(Path.home())

    def clean(text) -> str:
        return str(text).replace(home, "~").replace(home.replace(chr(92), "/"), "~")

    lines = [f"Larry's Hoard · diagnóstico del puesto · Python {view['python']} · {sys.platform}",
             f"Git: {view['git'].get('version') or 'no encontrado'}",
             f"Repositorios enlazados: {sum(1 for r in view['repos'] if r['path'])} de {len(view['repos'])}",
             f"Forja: {view['forge'].get('host') or 'sin configurar'} · credencial: {view['forge'].get('source') or 'ninguna'}",
             f"Jira: {'con dirección' if view['jira'].get('url') else 'sin dirección'} · token: {'sí' if view['jira'].get('connected') else 'no'}",
             f"Credenciales guardadas en: {service.secrets.where}",
             f"Motor en uso: {view['engines'].get('label') or 'ninguno'} · disponibles: "
             + (", ".join(e['label'] for e in view['engines']['list'] if e['available']) or "ninguno"),
             f"Motores permitidos por el perfil: {', '.join(service.profile['chain'].get('engines_allowed') or []) or 'todos'}",
             f"Editor: {view['engines']['editor'].get('version') or 'no encontrado'} · Copilot: {'sí' if view['engines']['editor'].get('copilot') else 'no'}"
             f" · extensión de Larry's Hoard: {'sí' if view['engines']['editor'].get('bridge') else 'no'}",
             f"Navegador: Playwright {view['browser'].get('version') or 'sin instalar'} · {', '.join(view['browser'].get('channels') or []) or 'sin Edge ni Chrome'}",
             f"Red: proxy {'sí' if view['network'].get('proxy') else 'no'} · certificados del {view['network'].get('certificates')}", ""]
    for what, label in (("git", "Git"), ("forge", "Forja"), ("jira", "Jira"), ("browser", "Navegador")):
        out = test(service, what)
        lines.append(f"[{'bien' if out['ok'] else 'FALLA'}] {label}: {clean(out['detail'])}")
    return {"text": "\n".join(lines)}


def test(service, what: str) -> dict:
    """A harmless read through one connection. Returns {"ok", "detail"}."""
    try:
        if what == "forge":
            api = service.profile["forge"].get("api", "")
            token = service._tokens().get("forge", "")
            if not (api and token):
                return {"ok": False, "detail": "Falta la dirección de la forja en el perfil o una credencial en este puesto."}
            if service.forge_kind() == "bitbucket":
                from ..connectors.bitbucket import Bitbucket
                who = Bitbucket(api, "x/x", token, service._tokens().get("forge_user", "")).whoami()
            else:
                who = GitHub(api, "x/x", token).whoami()
            if not who:
                return {"ok": False, "detail": "La forja contesta, pero no reconoce la credencial de este puesto."}
            return {"ok": True, "detail": f"Conectado como {who}."}
        if what == "jira":
            jira = service.jira()
            if not jira:
                return {"ok": False, "detail": "Falta la dirección de Jira en el perfil o el token en este puesto."}
            from ..connectors.jira import BrowserJira
            if isinstance(jira, BrowserJira):
                return {"ok": True, "detail": jira.verify(service.profile["jira"].get("project", ""))}
            who, cfg = jira.myself(), service.profile["jira"]
            if not cfg.get("project"):
                return {"ok": True, "detail": f"Conectado como {who}."}
            lacking = jira.missing_required(cfg["project"], cfg.get("issue_type", "Story"), (cfg.get("create_fields") or {}).keys())
            if lacking:
                return {"ok": False, "detail": f"Conectado como {who}, pero al crear un ticket en {cfg['project']} este Jira exige campos que el perfil no rellena: "
                                               + ", ".join(lacking) + ". Añádelos en jira.create_fields del perfil del equipo."}
            return {"ok": True, "detail": f"Conectado como {who}." + ("" if lacking is None else f" Los tickets de {cfg['project']} se pueden crear con lo que hay en el perfil.")}
        if what == "git":
            repos = [(n, p) for n, p in (service._read_me().get("repos") or {}).items() if p]
            if not repos:
                return {"ok": False, "detail": "No hay ningún repositorio enlazado."}
            lines = []
            for name, path in repos[:6]:
                heads = _out(["git", "-C", path, "ls-remote", "--heads", "origin"], timeout=20, env={"GIT_TERMINAL_PROMPT": "0"})
                lines.append(f"{name}: " + (f"{len(heads.splitlines())} ramas en el remoto" if heads else "sin respuesta del remoto"))
            return {"ok": all("ramas" in l for l in lines), "detail": "; ".join(lines)}
        if what == "engine":
            eng = service.engine()
            if not eng:
                return {"ok": False, "detail": "No hay ningún motor disponible en este puesto."}
            tmp = tempfile.mkdtemp(prefix="relevo-prueba-")
            try:
                subprocess.run(["git", "init", "-q", tmp], capture_output=True)
                out = engines.run(eng["cfg"], "Ticket: PRUEBA-1\nStation: prueba\n\nThis is a connection test. Do not change any file. Reply with the single word READY.",
                                  tmp, model=eng.get("model", ""), timeout=120)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            return {"ok": bool(out["ok"]), "detail": f"{eng['label']} respondió en {out['seconds']} s: " + (out["output"].strip().splitlines() or ["(sin texto)"])[-1][:160]}
        if what == "browser":
            from ..browser import pw
            return pw.selftest(service)
    except (ConnectorError, engines.EngineError, OSError, ValueError) as e:
        return {"ok": False, "detail": str(e)[:300]}
    return {"ok": False, "detail": "Prueba desconocida."}
