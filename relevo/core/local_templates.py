"""Workflow templates belong to one workstation. Only the selected workflow affects a team."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import closing

from .profile import Profile
from .team_start import _object, _planning, _text

FILENAME = "plantillas.sqlite3"


def _branch(value, allow_integration=False):
    if allow_integration and value == "@integration":
        return value
    value = _text(value, "la rama", 100, True)
    parts = value.split("/")
    if (not re.fullmatch(r"[\w][\w./-]*", value) or ".." in value or value.endswith(".")
            or any(not part or part.startswith(".") or part.endswith(".lock") for part in parts)):
        raise ValueError("Revisa el nombre de la rama: " + value)
    return value


def validate(data):
    _object(data, "la plantilla", ("label", "base", "prefix", "integrations", "components", "planning"))
    name = _text(data.get("label"), "el nombre de la plantilla", 100, True)
    base = _branch(data.get("base"))
    prefix = _text(data.get("prefix", ""), "el prefijo", 40)
    if prefix and not re.fullmatch(r"(?:[\w][\w-]*/)+", prefix):
        raise ValueError("El prefijo de rama debe terminar en /.")
    integrations = data.get("integrations", [])
    if not isinstance(integrations, list) or len(integrations) > 40:
        raise ValueError("Revisa las ramas de integración.")
    integrations = list(dict.fromkeys(_branch(v) for v in integrations))
    rows = data.get("components")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        raise ValueError("Añade entre uno y 64 componentes.")
    components = []
    names = set()
    for row in rows:
        _object(row, "el componente", ("name", "promotion", "merge_first"))
        component = _text(row.get("name"), "el nombre del componente", 64, True)
        if component.casefold() in names or component.casefold() == "por confirmar":
            raise ValueError("Usa un nombre diferente para cada componente.")
        names.add(component.casefold())
        steps = row.get("promotion")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 24:
            raise ValueError("Indica los destinos de la PR en orden para " + component + ".")
        steps = [_branch(value, True) for value in steps]
        merge = _branch(row["merge_first"], True) if row.get("merge_first") else ""
        if len(set(steps)) != len(steps):
            raise ValueError("Hay destinos de PR repetidos en " + component + ".")
        if "@integration" in [merge, *steps] and not integrations:
            raise ValueError("Indica las ramas que puede usar @integration.")
        components.append({"name": component, "promotion": steps, "merge_first": merge})
    plan = _planning(data.get("planning", {}), {"columns": {"title": "", "owner": "", "ticket": ""}})
    return {"label": name, "base": base, "prefix": prefix, "integrations": integrations,
            "components": components, "planning": plan}


def _db(service):
    db = sqlite3.connect(service.data / FILENAME, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS templates (id TEXT PRIMARY KEY, rev INTEGER NOT NULL, body TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS selection (team TEXT PRIMARY KEY, id TEXT NOT NULL)")
    return db


def _team(service):
    return str(service.team.resolve())


def active(service, team=None):
    if not (service.data / FILENAME).exists():
        return "", None
    with closing(_db(service)) as db:
        row = db.execute("SELECT t.id,t.rev,t.body FROM templates t JOIN selection s ON s.id=t.id WHERE s.team=?",
                         (str((team or service.team).resolve()),)).fetchone()
    return (f"{row[0]}/{row[1]}", json.loads(row[2])) if row else ("", None)


def overlay(profile, template):
    if not template:
        return profile
    components = dict(profile["components"])
    for row in template["components"]:
        name = row["name"]
        components[name] = {**components.get(name, {}), "first_pr_base": row["promotion"][0],
                            "merge_first": row["merge_first"], "promotion": row["promotion"]}
    return Profile({**profile.data, "components": components, "integration_options": template["integrations"],
                    "branch": {**profile["branch"], "base": template["base"], "pattern": template["prefix"] + "{ticket}"},
                    "planning": {**profile["planning"], **template["planning"]}}, profile.path)


def listing(service):
    if not (service.data / FILENAME).exists():
        return {"items": [], "active": ""}
    with closing(_db(service)) as db, db:
        db.execute("BEGIN")
        items = [{"id": key, "rev": rev, **json.loads(body)}
                 for key, rev, body in db.execute("SELECT id,rev,body FROM templates ORDER BY rowid")]
        selected = db.execute("SELECT id FROM selection WHERE team=?", (_team(service),)).fetchone()
    return {"items": items, "active": selected[0] if selected else ""}


def change(service, request):
    _object(request, "la operación", ("action", "id", "rev", "template"))
    action = request.get("action")
    key = _text(request.get("id", ""), "la plantilla", 32)
    rev = request.get("rev", 0)
    if type(rev) is not int or rev < 0:
        raise ValueError("Revisa la versión de la plantilla.")
    with closing(_db(service)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        stored = db.execute("SELECT rev FROM templates WHERE id=?", (key,)).fetchone() if key else None
        if key and (not stored or stored[0] != rev):
            raise ValueError("La plantilla cambió. Vuelve a abrirla antes de guardar o usarla.")
        if action == "save":
            body = json.dumps(validate(request.get("template")), ensure_ascii=False)
            key = key or uuid.uuid4().hex
            db.execute("INSERT OR REPLACE INTO templates VALUES(?,?,?)", (key, (stored[0] if stored else 0)+1, body))
        elif action == "activate":
            if key:
                db.execute("INSERT OR REPLACE INTO selection VALUES(?,?)", (_team(service), key))
            else:
                db.execute("DELETE FROM selection WHERE team=?", (_team(service),))
        else:
            raise ValueError("Acción de plantilla desconocida.")
    service.reload_profile()
    return {**listing(service), "id": key}
