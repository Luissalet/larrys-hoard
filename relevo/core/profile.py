"""Team profile: the rules of one team as data.

The product ships only ``perfil.demo.json``. A real team keeps its own profile
outside the repository and points the server at it.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

DEFAULT: dict = {
    "team": "Equipo",
    "fields": {
        "title": "Historia", "owner": "Responsable", "ticket": "ID Jira", "repo": "Repositorio",
        "component": "Componente", "kind": "Tipo de trabajo", "details": "Alcance",
        "integration": "Rama de integración verificada", "branch": "Rama de trabajo",
        "pr": "Referencia de PR", "base": "Base observada", "ci": "Checks",
        "head": "Revisión actual de la PR", "tested": "Revisión comprobada",
        "evidence": "Evidencia de los checks", "promotion": "Evidencia de promoción",
        "alert": "Referencia de alerta", "severity": "Severidad", "package": "Dependencia o archivo",
        "affected": "Versión observada", "fixed": "Versión corregida", "scan": "Evidencia de cierre de alerta",
        "blocker": "Bloqueo", "handoff": "Nota para el equipo",
    },
    "long_fields": ["details", "handoff", "evidence"],
    "options": {
        "kind": ["Desarrollo", "Vulnerabilidad"],
        "ci": ["Pendientes", "En verde", "Fallidos"],
        "severity": ["Por confirmar", "Baja", "Media", "Alta", "Crítica"],
    },
    "ticket": {"pattern": r"[A-Z][A-Z0-9_]+-[1-9][0-9]*", "url": ""},
    "branch": {"pattern": "feature/{ticket}", "base": "develop"},
    "commit": {"pattern": "{ticket} {message}"},
    # "@integration" stands for the integration branch confirmed on the card.
    "components": {
        "Librería": {"first_pr_base": "develop", "merge_first": "", "promotion": ["develop", "main"],
                     "release_files": ["CHANGELOG.md"], "version_file": "pyproject.toml"},
        "Servicio": {"first_pr_base": "@integration", "merge_first": "@integration",
                     "promotion": ["@integration", "develop", "main"]},
    },
    "integration_options": ["staging", "qa"],
    "planning": {
        "sheet": "Historias", "header_row": 1,
        "columns": {"title": "Título", "details": "Descripción", "owner": "Responsable", "ticket": "ID JIRA"},
    },
    "tickets": {"todo": ["To Do", "Por hacer", "Open", "Abierto", "Backlog", "Analysing"],
                "done": ["Done", "Hecho", "Closed", "Cerrado", "Resolved", "Resuelto"]},
    # sonar: {"url": "https://…", "projects": {"repository name": "project key"}} lets «Análisis» bring the open issues of the server.
    "scans": {"reports": ["reports/*.sarif", "reports/*.json"], "block_on": ["critical", "high"], "secrets": True,
              "sonar": {"url": "", "projects": {}}},
    # The chain: which engine does the thinking, how many repair rounds, where a person must confirm.
    "chain": {"engine": "", "model": "", "review": True, "max_fix": 3, "gates": ["fusionar"], "approvals": 1, "engines_allowed": [], "retry_flaky": True,
              "checks": {"*": []}, "ci_timeout": 600, "merge_method": "merge", "require_up_to_date": True},
    "engines": {},
    # create_fields: extra fields this Jira demands when creating an issue, exactly as its API takes them,
    # e.g. {"components": [{"name": "Backend"}], "customfield_10011": "EPIC-1"}.
    "jira": {"url": "", "project": "", "issue_type": "Story", "create_fields": {},
             "status": {"start": "In Progress", "review": "In Review", "done": "Done"}},
    "forge": {"kind": "", "api": "", "repos": {}},
    # Which repository a story belongs to: {"name": {"component": "Librería", "match": "regex over title and description"}}
    "repositories": {},
    # Step lists for things done in a browser because they have no API here (see relevo/browser/pw.py).
    "browser_recipes": {},
    "pr": {
        "proof": True,       # append what was checked, by whom and on which commit to the pull request body
        "title": "{ticket} {title}",
        "body": ("## Qué cambia\n{title}\n{details}\n\nTicket: {ticket_url}\n\n## Comprobaciones\n{checks}\n\n"
                 "## Seguridad\n{scan_summary}\n"),
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        # maps that a team replaces as a whole
        if k in ("components", "fields", "options", "columns", "gates", "repos", "checks", "engines", "repositories", "browser_recipes") or not isinstance(v, dict) or not isinstance(out.get(k), dict):
            out[k] = copy.deepcopy(v) if k != "options" else {**out.get(k, {}), **copy.deepcopy(v)}
        else:
            out[k] = _merge(out[k], v)
    return out


class Profile:
    def __init__(self, data: dict | None = None, path: str = ""):
        self.data = _merge(DEFAULT, data or {})
        self.path = path
        opts = self.data["options"]
        opts["component"] = ["Por confirmar"] + list(self.data["components"])
        opts["integration"] = [""] + list(self.data["integration_options"])
        self._ticket = re.compile(self.data["ticket"]["pattern"])

    @classmethod
    def load(cls, path) -> "Profile":
        if not path:
            return cls()
        p = Path(path)
        return cls(json.loads(p.read_text(encoding="utf-8-sig")), str(p))

    def __getitem__(self, k):
        return self.data[k]

    def public(self) -> dict:
        return {**self.data, "path": self.path}

    # -- record validation ---------------------------------------------------
    def blank(self) -> dict:
        return {k: self.data["options"].get(k, [""])[0] for k in self.data["fields"]}

    def clean(self, raw: dict) -> dict:
        fields, opts = self.data["fields"], self.data["options"]
        rec = {}
        for key, label in fields.items():
            value = raw.get(key, opts.get(key, [""])[0])
            if value is None:
                value = ""
            limit = 1800 if key in self.data["long_fields"] else 320
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f"Revisa el campo «{label}».")
            value = value.strip()
            if key in opts and value not in opts[key]:
                raise ValueError(f"Valor desconocido en «{label}».")
            rec[key] = value
        rec["ticket"] = rec["ticket"].upper()
        if rec["ticket"] and not self._ticket.fullmatch(rec["ticket"]):
            raise ValueError("El ID de ticket no tiene el formato del equipo (por ejemplo EQUIPO-123).")
        if not rec["title"] or not rec["owner"]:
            raise ValueError("Indica una historia y un responsable.")
        if not rec["ticket"] and any(rec[k] for k in ("branch", "pr", "promotion")):
            raise ValueError("Registra primero el ID del ticket de esta historia.")
        return rec

    # -- derived names -------------------------------------------------------
    def component(self, name: str) -> dict | None:
        return self.data["components"].get(name)

    def resolve(self, value: str, record: dict) -> str:
        return record.get("integration", "") if value == "@integration" else value

    def target(self, record: dict) -> str:
        comp = self.component(record.get("component", ""))
        return self.resolve(comp["first_pr_base"], record) if comp else ""

    def merge_first(self, record: dict) -> str:
        comp = self.component(record.get("component", ""))
        return self.resolve(comp.get("merge_first", ""), record) if comp else ""

    def promotion(self, record: dict) -> list[str]:
        comp = self.component(record.get("component", ""))
        return [self.resolve(b, record) or "la rama de integración" for b in comp["promotion"]] if comp else []

    def branch_hint(self, record: dict) -> str:
        if not record.get("ticket"):
            return ""
        return self.data["branch"]["pattern"].format(ticket=record["ticket"], key=record["ticket"])

    def ticket_in_branch(self, ticket: str, branch: str) -> bool:
        return bool(ticket and re.search(r"(?<![A-Za-z0-9])" + re.escape(ticket) + r"(?![A-Za-z0-9])", branch or ""))

    def ticket_url(self, ticket: str) -> str:
        u = self.data["ticket"].get("url") or ""
        return u.format(ticket=ticket, key=ticket) if (u and ticket) else ""

    def commit_message(self, ticket: str, message: str) -> str:
        return self.data["commit"]["pattern"].format(ticket=ticket, key=ticket, message=message)
