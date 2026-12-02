"""Create the first team profile without publishing workstation settings."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .profile import Profile


class ProfileExists(ValueError):
    pass


FLOW = {
    "servicios": {
        "label": "Biblioteca, Proceso y Tarea",
        "base": "develop",
        "integrations": ["staging", "qa"],
        "components": {
            "Librería": {"first_pr_base": "develop", "promotion": ["develop", "main"]},
            "Proceso": {"first_pr_base": "@integration", "merge_first": "@integration",
                        "promotion": ["@integration", "develop", "main"]},
            "Tarea": {"first_pr_base": "@integration", "merge_first": "@integration",
                       "promotion": ["@integration", "develop", "main"]},
        },
        "columns": {"title": "Título", "details": "Descripción", "owner": "Responsable",
                    "ticket": "Ticket", "assigned_on": "Fecha de asignación"},
    },
    "generic": {
        "label": "PR directa a main",
        "base": "main",
        "integrations": [],
        "components": {"Proyecto": {"first_pr_base": "main", "promotion": ["main"]}},
        "columns": {"title": "Título", "details": "Descripción", "owner": "Responsable",
                    "ticket": "ID JIRA", "assigned_on": "Fecha de asignación"},
    },
}
COLUMN_KEYS = ("title", "details", "owner", "ticket", "assigned_on", "repo", "component")
ALIAS = re.compile(r"[\w@][\w .@+()\[\]-]*(?:/[\w][\w .@+()\[\]-]*)?")
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")


def view(service):
    target = service.team / "perfil.json"
    external = not service._uses_team_profile
    present = os.path.lexists(target) or external
    return {"exists": present, "external": external, "team": service.profile["team"] if present else "",
            "folder": str(service.team.resolve()), "repos": sorted(
                (r for r in service.me()["repos"] if len(r) <= 150 and ALIAS.fullmatch(r)), key=str.casefold),
            "planningLinked": bool(service.me()["planning"]), "templates": FLOW}


def _object(value, label, fields):
    if not isinstance(value, dict) or set(value) - set(fields):
        raise ValueError(f"Revisa los campos de {label}.")
    return value


def _text(value, label, size, required=False):
    if not isinstance(value, str) or len(value) > size or any(ord(c) < 32 for c in value):
        raise ValueError(f"Revisa {label}.")
    value = value.strip()
    if required and not value:
        raise ValueError(f"Completa {label}.")
    return value


def _url(value, label):
    url = _text(value, label, 400).rstrip("/")
    if url:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment or
                not re.fullmatch(r"https://[a-zA-Z0-9.\-]+(?::[0-9]{1,5})?(?:/[a-zA-Z0-9_./\-]*)?", url)
                or ".." in parsed.path.split("/")):
            raise ValueError(f"Usa una dirección HTTPS sin credenciales ni parámetros en {label}.")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError(f"Revisa el puerto de {label}.") from exc
    return url


def _planning(value, flow):
    _object(value, "planning", ("sheet", "header_row", "columns"))
    sheet = _text(value.get("sheet", "Historias"), "la hoja", 31, True)
    if any(c in sheet for c in "[]:*?/\\"):
        raise ValueError("Revisa el nombre de la hoja.")
    header = value.get("header_row", 1)
    if type(header) is not int or not 1 <= header <= 1048575:
        raise ValueError("Indica un número de fila válido.")
    supplied = _object(value.get("columns", {}), "columnas", COLUMN_KEYS)
    columns = {}
    for field, raw in {**flow["columns"], **supplied}.items():
        name = _text(raw, f"la columna {field}", 100, field in ("owner", "ticket", "title"))
        if name.lower().startswith("col:"):
            letter = name[4:].upper()
            if not re.fullmatch("[A-Z]{1,3}", letter) or len(letter) == 3 and letter > "XFD":
                raise ValueError("Usa una columna entre col:A y col:XFD.")
            name = "col:" + letter
        if name:
            columns[field] = name
    if len(set(n.casefold() for n in columns.values())) != len(columns):
        raise ValueError("Cada campo del planning necesita una columna diferente.")
    return {"sheet": sheet, "header_row": header, "columns": columns}


def _routes(service, value, flow, api):
    known = service.me()["repos"]
    routes, slugs, seen = {}, {}, set()
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError("Revisa la lista de repositorios.")
    for row in value:
        _object(row, "la regla de repositorio", ("repo", "component", "keywords", "slug", "integration"))
        repo = _text(row.get("repo"), "el alias del repositorio", 150, True)
        if not ALIAS.fullmatch(repo) or repo not in known or repo.casefold() in seen:
            raise ValueError("Selecciona un alias de este puesto una sola vez.")
        seen.add(repo.casefold())
        component = _text(row.get("component"), "el componente", 64, True)
        if component not in flow["components"]:
            raise ValueError("El componente debe pertenecer a la plantilla.")
        rule = {"component": component}
        entries = row.get("keywords", [])
        if not isinstance(entries, list) or len(entries) > 24:
            raise ValueError("Usa hasta 24 expresiones literales por repositorio.")
        words = [_text(w, "la expresión de encaminamiento", 80, True) for w in entries]
        if words:
            rule["match"] = r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(set(words), key=len, reverse=True))) + r")(?!\w)"
        integration = _text(row.get("integration", ""), "la integración", 80)
        if integration:
            if flow["components"][component].get("merge_first") != "@integration" or integration not in flow["integrations"]:
                raise ValueError("La rama de integración debe pertenecer al componente y la plantilla.")
            rule["integration"] = integration
        routes[repo] = rule
        slug = _text(row.get("slug", ""), "el repositorio GitHub", 201)
        if slug:
            if not api or not SLUG.fullmatch(slug):
                raise ValueError("Para GitHub indica la API y el repositorio como organización/nombre.")
            slugs[repo] = slug
    return routes, slugs


def _profile(service, data):
    _object(data, "perfil", ("team", "template", "jira", "planning", "routes", "forge", "branch_prefix"))
    team = _text(data.get("team"), "el nombre del equipo", 100, True)
    template = _text(data.get("template", "servicios"), "la plantilla", 24)
    if template not in FLOW:
        raise ValueError("Elige una plantilla disponible.")
    flow = FLOW[template]
    prefix = _text(data.get("branch_prefix", "feature/"), "el prefijo de rama", 40)
    if prefix and not re.fullmatch(r"(?:[A-Za-z0-9][A-Za-z0-9_-]*/)+", prefix):
        raise ValueError("El prefijo de rama debe terminar en /, por ejemplo feature/.")
    jira = _object(data.get("jira", {}), "Jira", ("url", "project"))
    url = _url(jira.get("url", ""), "Jira")
    project = _text(jira.get("project", ""), "el proyecto Jira", 40).upper()
    if bool(url) != bool(project) or project and not re.fullmatch(r"[A-Z][A-Z0-9_]+", project):
        raise ValueError("Indica la URL de Jira y la clave del proyecto, por ejemplo EQUIPO.")
    forge = _object(data.get("forge", {}), "GitHub", ("api",))
    api = _url(forge.get("api", ""), "la API de GitHub")
    routes, slugs = _routes(service, data.get("routes", []), flow, api)
    return {"team": team, "branch": {"base": flow["base"], "pattern": prefix + "{ticket}"},
            "components": flow["components"], "integration_options": flow["integrations"],
            "jira": {"url": url, "project": project}, "ticket": {"url": url + "/browse/{ticket}" if url else ""},
            "planning": _planning(data.get("planning", {}), flow), "repositories": routes,
            "forge": {"api": api, "kind": "github" if api else "", "repos": slugs}}


def create(service, data):
    target = service.team / "perfil.json"
    if not service._uses_team_profile or os.path.lexists(target):
        raise ProfileExists("El equipo ya tiene un perfil activo.")
    profile = _profile(service, data)
    Profile(profile)
    # Publish a fully flushed file as a single exclusive directory operation.
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=service.team, prefix=".relevo-perfil-", suffix=".tmp",
                                         mode="w", encoding="utf-8", delete=False) as file:
            tmp = Path(file.name)
            json.dump(profile, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        if os.name == "nt":
            os.rename(tmp, target)  # Windows rename fails when the destination exists.
        else:
            os.link(tmp, target)
    except FileExistsError as exc:
        raise ProfileExists("Otro puesto ha creado el perfil del equipo.") from exc
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    service.reload_profile()
    return view(service)

