"""Configuración del puesto y diagnóstico local sin invocar agentes."""
from __future__ import annotations

import argparse
import hashlib
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
import zipfile
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener
from xml.etree.ElementTree import ParseError

from .agents.engines import catalog
from .connectors.jira_csv import records
from .core.profile import Profile
from .core.identity import aliases
from .excel import xlsx

SIGNATURE = "relevo-puesto-1"


def _path(value):
    text = str(value or "").strip().strip('"')
    if not text:
        return ""
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError("Elige una ruta absoluta del puesto.")
    return str(path)


def _form(service, data):
    if not isinstance(data, dict):
        raise ValueError("Se esperaba la configuración del puesto.")
    incoming = data.get("repos", {})
    if not isinstance(incoming, dict) or len(incoming) > 100:
        raise ValueError("Revisa la lista de repositorios.")
    repos = {}
    for name, path in incoming.items():
        if not isinstance(name, str) or not name.strip() or len(name) > 150:
            raise ValueError("Cada repositorio necesita un nombre.")
        if not (p := _path(path)):
            raise ValueError("Elige una carpeta para cada repositorio.")
        repos[name.strip()] = p
    existing = service._read_me()
    name = str(data.get("name", "")).strip() or (existing.get("name", "") if existing.get("setup_complete") else "")
    if not name or len(name) > 120:
        raise ValueError("Escribe el nombre que aparece en el planning.")
    mode = data.get("planning_mode", "manual")
    if mode not in ("manual", "file", "browser"):
        raise ValueError("Selecciona el modo del planning.")
    jira_id = data.get("jira_id", existing.get("jira_id", ""))
    if not isinstance(jira_id, str) or len(jira_id) > 160 or any(ord(c) < 32 for c in jira_id):
        raise ValueError("Revisa el ID de cuenta de Jira.")
    return {"name": name,
            "jira_id": jira_id.strip(),
            "planning_aliases": aliases(data.get("planning_aliases", existing.get("planning_aliases", []))),
            "jira_aliases": aliases(data.get("jira_aliases", existing.get("jira_aliases", []))),
            "team": _path(data.get("team")) or existing.get("team") or str(service.team),
            "planning": _path(data.get("planning")), "planning_mode": mode,
            "jira_export": _path(data.get("jira_export")), "repos": repos,
            "engine": str(data.get("engine", "")).strip(), "model": str(data.get("model", "")).strip()}


def _station_id(path):
    return hashlib.sha256(os.path.normcase(str(Path(path).resolve())).encode("utf-8")).hexdigest()


def initial(service):
    live = service.me()
    saved = service._read_me()
    value = {key: live[key] for key in ("repos", "planning", "planning_mode", "jira_export", "engine", "model")}
    value.update(name="", team="")
    value.update({k: aliases(saved.get(k, [])) for k in ("planning_aliases", "jira_aliases")})
    value["jira_id"] = saved.get("jira_id", "")
    if "planning_mode" not in saved:
        value["planning_mode"] = "manual"
    return {"product": SIGNATURE, "settings": value, "station_id": _station_id(service.data),
            "name_configured": bool(saved.get("setup_complete") and saved.get("name")),
            "team_configured": bool(saved.get("team")),
            "engines": [{"id": key, "label": v.get("label", key)}
                        for key, v in catalog(service.profile["engines"]).items()]}


def browse(service, data):
    kind = data.get("kind", "folder")
    extensions = {"folder": (), "planning": (".xlsx", ".xlsm"), "jira": (".csv",)}
    if kind not in extensions:
        raise ValueError("Tipo de archivo desconocido.")
    folder = Path(_path(data.get("path")) or Path.home())
    if folder.is_file():
        folder = folder.parent
    query = str(data.get("filter", "")).casefold()
    entries = []
    try:
        for item in folder.iterdir():
            if item.name.startswith((".", "$")) or query not in item.name.casefold():
                continue
            try:
                directory = item.is_dir()
                if directory or (item.suffix.lower() in extensions[kind] and item.is_file()):
                    entries.append({"name": item.name, "directory": directory})
            except OSError:
                continue
    except OSError as exc:
        raise ValueError("La carpeta no existe o no se puede leer.") from exc
    entries.sort(key=lambda x: (not x["directory"], x["name"].casefold()))
    roots = [Path.home().anchor]
    if os.name == "nt":
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        roots = [chr(65 + n) + ":\\" for n in range(26) if mask & (1 << n)]
    return {"folder": str(folder), "parent": str(folder.parent), "roots": roots,
            "entries": entries[:200], "more": len(entries) > 200}


def _local_git(args, repo=None):
    git = shutil.which("git")
    if not git:
        return ""
    try:
        p = subprocess.run([git, *args], cwd=repo, timeout=4, capture_output=True,
                           encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"})
        return p.stdout.strip() if not p.returncode else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _planning(path, profile):
    with zipfile.ZipFile(path) as book:
        if sum(part.file_size for part in book.infolist()) > 80_000_000:
            raise ValueError("El libro supera el tamaño de revisión del asistente.")
    cfg = profile["planning"]
    sheet = xlsx.read_sheet(path, cfg.get("sheet", ""))
    row = int(cfg.get("header_row", 1))
    header = {col: str(v).strip() for ref, v in sheet["cells"].items()
              if (match := re.fullmatch(r"([A-Z]+)([0-9]+)", ref)) and int(match[2]) == row
              for col in [match[1]]}
    missing = []
    for key in ("title", "owner", "ticket"):
        spec = cfg.get("columns", {}).get(key, "")
        if not (spec[4:].upper() in header if spec.lower().startswith("col:") else spec in header.values()):
            missing.append(spec or key)
    if missing:
        raise ValueError("Revisa las columnas del perfil: " + ", ".join(missing))
    return "Hoja «" + sheet["sheet"] + "» y columnas de historia, responsable e ID legibles."


def diagnose(service, data):
    values = _form(service, data)
    checks = []
    def add(label, state, detail):
        checks.append({"label": label, "state": state, "detail": detail})

    add("Python", "ok", sys.version.split()[0])
    git = _local_git(["--version"])
    add("Git", "ok" if git else "attention", git or "No se encontró Git en la ruta del puesto.")
    target = Path(values["team"])
    team_ok = target.is_dir() and os.access(target, os.R_OK)
    add("Carpeta de equipo", "ok" if team_ok else "attention",
        "Accesible para lectura." if team_ok else "Elige una carpeta de equipo existente y accesible.")
    profile = service.profile
    if target != service.team or (target / "perfil.json").is_file():
        try:
            profile = Profile.load(target / "perfil.json" if (target / "perfil.json").is_file() else "")
            from .core import local_templates
            _, template = local_templates.active(service, target)
            profile = local_templates.overlay(profile, template)
            add("Perfil de equipo", "ok" if profile.path else "info",
                "Se leyó perfil.json." if profile.path else "Se usarán las convenciones generales.")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, re.error):
            add("Perfil de equipo", "attention", "El perfil.json de esa carpeta no se puede cargar.")

    for name, path in values["repos"].items():
        ok = _local_git(["rev-parse", "--is-inside-work-tree"], path) == "true"
        add(name, "ok" if ok else "attention", "Checkout Git local verificado." if ok else "La carpeta no es un checkout Git legible.")
    if not values["repos"]:
        add("Repositorios", "info", "Puedes vincular un checkout cuando lo necesites.")
    if values["planning"]:
        try:
            detail = _planning(values["planning"], profile)
            add("Planning", "ok", detail)
        except (OSError, ValueError, zipfile.BadZipFile, KeyError, IndexError, ParseError, xlsx.ExcelError) as exc:
            add("Planning", "attention", str(exc) if isinstance(exc, (ValueError, xlsx.ExcelError)) else "No se pudo leer el libro seleccionado.")
    else:
        add("Planning", "info", "Elige una exportación para comprobar sus columnas.")
    if values["jira_export"]:
        try:
            with open(values["jira_export"], "rb") as stream:
                content = stream.read(2_000_001)
            if len(content) > 2_000_000:
                raise ValueError("Selecciona un CSV de hasta 2 MB.")
            rows = records(content.decode("utf-8-sig"), profile["ticket"]["pattern"])
            add("CSV de Jira", "ok", f"Cabeceras válidas. {len(rows)} historias con ID legible.")
        except (OSError, ValueError, UnicodeError) as exc:
            add("CSV de Jira", "attention", str(exc) if type(exc) is ValueError else "Selecciona un CSV legible en UTF-8.")
    else:
        add("CSV de Jira", "info", "Opcional si el equipo ya ha configurado el conector de Jira.")
    url = profile["jira"].get("url", "")
    host = urlsplit(url).hostname if url else None
    add("Jira en línea", "info", ("Servidor previsto: " + host + ". " if host else "") +
        "Para verificar acceso, utiliza Conexiones → Jira → Probar.")
    eng = values["engine"] or profile["chain"].get("engine", "")
    cfg = catalog(profile["engines"]).get(eng)
    if not eng:
        add("Modelo", "info", "Sin motor seleccionado. El tablero y los textos funcionan sin modelo.")
    elif cfg and eng == "copilot-vscode":
        from .copilot.worker import REGISTRY, key_for
        registered = []
        for name, path in values["repos"].items():
            try:
                if (REGISTRY / (key_for(path) + ".json")).is_file():
                    registered.append(name)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue
        if registered:
            add("Modelo", "info", "Vínculo local registrado con el editor para " + ", ".join(registered) +
                ". La sesión se comprueba en Conexiones.")
        else:
            add("Modelo", "attention", "Sin vínculo local para los checkouts elegidos. En VS Code abre el checkout y usa Larry's Hoard: Conectar modelo.")
    else:
        argv = (cfg or {}).get("argv") or []
        executable = bool(argv and shutil.which(str(argv[0])))
        detail = "Ejecutable disponible; la sesión y el modelo se prueban en Conexiones." if executable else "No se encontró el ejecutable del motor elegido."
        add("Modelo", "ok" if executable else "attention", detail)
    return {"checks": checks}


def save(service, data):
    values = _form(service, data)
    if not Path(values["team"]).is_dir():
        raise ValueError("Selecciona una carpeta de equipo existente.")
    team_profile = Path(values["team"]) / "perfil.json"
    if team_profile.is_file():
        try:
            Profile.load(team_profile)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, re.error) as exc:
            raise ValueError("El perfil.json de la carpeta seleccionada no es válido.") from exc
    model = values["model"]
    if model and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}", model):
        raise ValueError("Revisa el identificador del modelo.")
    restart = values["name"] != service.author or Path(values["team"]) != service.team
    with service._lock:
        previous = service._read_me()
        saved = {**previous, **values, "setup_complete": True}
        service._write_me(saved)
    return {"saved": True, "restart": restart}


def main():
    """Primer arranque. La consulta del asistente no arranca el observador."""
    from http.server import HTTPServer
    from .__main__ import _home, serve
    from .core.service import Service
    from .web.server import Handler

    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=_home() / "puesto")
    parser.add_argument("--port", type=int, default=8840)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--open-if-ready", action="store_true",
                        help="Abrir el tablero si este puesto ya completó la configuración.")
    args = parser.parse_args()
    host = "127.0.0.1"
    base = f"http://{host}:{args.port}"
    try:
        ready = bool(args.open_if_ready and json.loads((args.data / "me.json").read_text(encoding="utf-8")).get("setup_complete"))
    except (OSError, ValueError, AttributeError):
        ready = False
    normal = argparse.Namespace(data=args.data, team=None, name=None, profile=None, share=False,
                                bind=None, port=args.port, peer=None, open=False)
    class FirstRun(Handler):
        def get(self, path, q):
            if path == "/api/templates":
                return super().get(path, q)
            if path == "/api/setup":
                return {**initial(self.server.service), "first_run": True}
            raise ValueError("Guarda el puesto para abrir el tablero.")

        def post(self, path, body):
            if path == "/api/templates":
                return super().post(path, body)
            if path == "/api/setup/check":
                return diagnose(self.server.service, body)
            if path == "/api/setup/browse":
                return browse(self.server.service, body)
            if path == "/api/setup/save":
                result = save(self.server.service, body)
                self.server.finished = True
                return {**result, "opening": True}
            raise ValueError("Guarda el puesto para abrir el tablero.")

    try:
        server = HTTPServer((host, args.port), FirstRun)
    except OSError:
        try:
            opener = build_opener(ProxyHandler({}))
            with opener.open(base + "/api/setup", timeout=2) as res:
                state = json.load(res)
            if state.get("product") != SIGNATURE or state.get("station_id") != _station_id(args.data):
                raise ValueError
        except (OSError, ValueError, KeyError, URLError):
            parser.exit(1, f"El puerto {args.port} ya está en uso por otro proceso o puesto.\n")
        active_url = base + ("/" if ready and not state.get("first_run") else "/setup.html")
        if not args.no_open:
            webbrowser.open(active_url)
        print("Larry's Hoard ya está abierto en " + active_url)
        return
    if ready:
        server.server_close()
        normal.open = not args.no_open
        serve(normal)
        return
    with server:
        server.service = Service(args.data)
        server.hosts = {f"{host}:{args.port}", f"localhost:{args.port}"}
        server.shared = False
        server.key = ""
        server.finished = False
        print("Asistente del puesto: " + base + "/setup.html", flush=True)
        if not args.no_open:
            webbrowser.open(base + "/setup.html")
        while not server.finished:
            server.handle_request()
    serve(normal)


if __name__ == "__main__":
    main()
