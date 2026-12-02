"""What the finder knows besides stories: every setting with the place where it is changed, and the
product documentation by section. Nothing here is fetched: it is this catalogue, the active profile
and the Markdown files shipped with the product."""
from __future__ import annotations

import re
from pathlib import Path

from ..connectors.jira_csv import folded

ROOT = Path(__file__).resolve().parents[2]
DOCS = (("README.md", "Qué es y qué hace"), ("PRIMEROS-PASOS.md", "Primeros pasos"),
        ("REFERENCIAS.md", "Inspiraciones y decisiones de diseño"),
        ("relevo/copilot/PROBAR.md", "Recorrido de prueba"), ("CONTRATO.md", "Contrato de la API"))

# (id, title, what it is for, extra words people type, where it opens)
STATION = [
    ("planning", "Excel del planning", "Fichero del planning en este puesto.", "hoja excel xlsx ruta fichero", "planning"),
    ("planning_mode", "Cómo se escribe en el planning", "En el fichero, a mano o en la hoja en línea con el navegador.", "modo hoja en linea google drive navegador manual", "planning_mode"),
    ("jira_export", "Exportación de Jira en CSV", "Para trabajar sin token de Jira.", "csv exportar sin token", "jira_export"),
    ("repos", "Repositorios de este puesto", "Carpeta de cada checkout.", "checkout carpeta git clonar ruta repo", "repo:"),
    ("engine", "Motor que hace el trabajo", "Modelo o asistente que edita el código.", "copilot modelo agente asistente ia motor", "engine"),
    ("model", "Modelo del motor", "Nombre del modelo, si el motor deja elegir.", "modelo gpt claude copilot version", "model"),
    ("tk_jira", "Token de Jira", "Se guarda en el almacén de credenciales del puesto.", "token credencial contraseña api pat jira", "tk_jira"),
    ("tk_forge", "Token de la forja", "Para abrir y fusionar pull requests. Normalmente no hace falta: se usa la credencial de git.", "token credencial github pat pull request", "tk_forge"),
]
CONNECT = [
    ("git", "Conexión: Git", "Versión, identidad y prueba de los remotos.", "git remoto identidad nombre correo"),
    ("repos", "Conexión: buscar y enlazar repositorios", "Indica la carpeta de tus checkouts y se enlazan solos.", "enlazar repos carpeta escanear checkout"),
    ("forge", "Conexión: forja", "Credencial y prueba de la plataforma de pull requests.", "github forja token pull request pr credencial"),
    ("jira", "Conexión: Jira", "Token, proyecto y campos obligatorios al crear tickets.", "jira token proyecto campos obligatorios"),
    ("engine", "Conexión: motor y editor", "VS Code, Copilot y la extensión de Larry's Hoard.", "vs code copilot extension vsix instalar modelo"),
    ("browser", "Conexión: navegador", "Playwright sobre Edge o Chrome: capturas y recetas.", "playwright navegador edge chrome captura evidencia sesion login"),
    ("diag", "Diagnóstico del puesto", "Texto con todas las comprobaciones para pedir ayuda.", "diagnostico error ayuda soporte no funciona problema"),
]
# profile keys: (path, title, extra words, editable in «Reglas del equipo»)
PROFILE = [
    ("ticket.pattern", "Patrón del ID de ticket", "regex ticket jira clave", False),
    ("branch.pattern", "Patrón del nombre de rama", "rama branch feature nombre", False),
    ("branch.base", "Rama de la que salen las ramas", "base develop main rama", False),
    ("components", "Componentes y su ruta de promoción", "libreria servicio promocion pre develop base primera pr integracion", False),
    ("repositories", "Qué repositorio toca cada historia", "repositorio componente match asignar", False),
    ("planning.sheet", "Hoja del planning", "hoja pestaña excel", False),
    ("planning.columns", "Columnas del planning", "columna titulo responsable id jira fecha asignacion", False),
    ("planning.url", "Dirección del planning en línea", "url hoja google drive en linea", False),
    ("jira.url", "Dirección de Jira", "url jira servidor", False),
    ("jira.project", "Proyecto de Jira donde se crean tickets", "proyecto clave jira crear", False),
    ("jira.issue_type", "Tipo de ticket que se crea", "story tarea tipo issue", False),
    ("jira.create_fields", "Campos obligatorios al crear tickets en Jira", "campo obligatorio requerido custom epica componente sprint", False),
    ("jira.status", "Estados de Jira que usa la cadena", "estado transicion in progress review done", False),
    ("jira.daily_jql", "Consulta de la cola diaria", "jql consulta cola hoy asignadas jornada", False),
    ("forge.api", "Dirección de la forja", "api github enterprise url", False),
    ("chain.engine", "Motor por defecto del equipo", "motor copilot por defecto", False),
    ("chain.engines_allowed", "Motores permitidos en este proyecto", "permitir solo copilot bloquear motor politica cliente", False),
    ("chain.gates", "Paradas de la cadena", "parada confirmar pausa fusionar push gate", True),
    ("chain.max_fix", "Intentos de corrección", "arreglo reintentos fix vueltas", True),
    ("chain.approvals", "Aprobaciones necesarias", "aprobacion revisor review minimo", True),
    ("chain.review", "Revisión automática del código", "revision automatica pr review", True),
    ("chain.checks", "Comprobaciones antes de subir", "test pruebas lint comando check", False),
    ("chain.merge_method", "Método de fusión", "merge squash rebase", False),
    ("scans", "Informes de análisis y severidades que bloquean", "vulnerabilidad sarif audit severidad bloquear seguridad", False),
    ("scans.sonar", "Servidor de análisis y proyecto de cada repositorio", "sonar sonarqube servidor analisis proyecto clave traer avisos", False),
    ("pr.proof", "Prueba de trabajo en el cuerpo de la PR", "prueba trabajo evidencia cuerpo pull request", False),
    ("chain.retry_flaky", "Repetir una comprobación que falla antes de arreglar", "inestable flaky reintento repetir test", False),
    ("forge.kind", "Tipo de forja", "github bitbucket tipo forja servidor", False),
    ("browser_recipes", "Recetas del navegador", "playwright receta pasos automatizar web", False),
    ("engines", "Motores propios del equipo", "motor comando cli acp definir", False),
]


def _dig(data, path):
    for part in path.split("."):
        data = data.get(part) if isinstance(data, dict) else None
    return data


def _short(value) -> str:
    if value in (None, "", [], {}):
        return "sin definir"
    if isinstance(value, dict):
        return ", ".join(str(k) for k in list(value)[:8]) + ("…" if len(value) > 8 else "")
    if isinstance(value, list):
        return ", ".join(str(v) for v in value[:8])
    return str(value)[:120]


def settings(service) -> list[dict]:
    out = [{"id": f"station:{i}", "title": t, "detail": d + " Se cambia en «Este puesto».", "words": w, "open": {"where": "station", "field": f}}
           for i, t, d, w, f in STATION]
    out += [{"id": f"connect:{i}", "title": t, "detail": d, "words": w, "open": {"where": "connect", "section": i}} for i, t, d, w in CONNECT]
    out.append({"id": "metrics", "title": "Métricas del equipo", "detail": "Tiempo de ciclo, espera de revisión, vueltas de arreglo y automatización.",
                "words": "metricas tiempo ciclo lead time rendimiento estadisticas informe ahorro cuanto tardamos", "open": {"where": "metrics"}})
    out.append({"id": "vulns", "title": "Historias desde el informe de análisis", "detail": "Agrupa los avisos por dependencia o por regla y abre una historia por grupo.",
                "words": "vulnerabilidad vulnerabilidades sonar sarif informe analisis seguridad dependencia cve actualizar", "open": {"where": "vulns"}})
    out.append({"id": "setup", "title": "Asistente de configuración del puesto", "detail": "Identidad, carpeta del equipo y rutas, paso a paso.",
                "words": "configurar instalar nombre carpeta equipo asistente inicio", "open": {"where": "setup"}})
    profile = service.profile.data if hasattr(service.profile, "data") else {}
    for path, title, words, in_rules in PROFILE:
        place = "Se cambia en «Reglas del equipo»." if in_rules else "Se cambia en el perfil del equipo (perfil.json)."
        out.append({"id": "profile:" + path, "title": title, "detail": f"Ahora: {_short(_dig(profile, path))}. {place}", "words": words + " " + path,
                    "open": {"where": "rules"} if in_rules else {"where": "profile", "key": path}})
    return out


def profile_value(service, key: str) -> dict:
    entry = next((p for p in PROFILE if p[0] == key), None)
    if entry is None:
        raise ValueError("Ese ajuste no existe.")
    shared = service.team / "perfil.json"
    return {"key": key, "title": entry[1], "value": _dig(service.profile.data, key),
            "file": str(shared) if shared.is_file() else "", "editable_in_rules": entry[3]}


# -- documentation -----------------------------------------------------------------------------
def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", folded(text)).strip("-") or "inicio"


def sections() -> list[dict]:
    out = []
    for rel, label in DOCS:
        try:
            text = (ROOT / rel).read_text(encoding="utf-8")
        except OSError:
            continue
        title, body, seen = label, [], set()

        def close():
            content = "\n".join(body).strip()
            if content:
                slug = _slug(title)
                while slug in seen:
                    slug += "-2"
                seen.add(slug)
                out.append({"id": f"{rel}#{slug}", "file": rel, "doc": label, "title": title, "markdown": content})

        fenced = False
        for line in text.splitlines():
            if line.startswith("```"):
                fenced = not fenced
            head = None if fenced else re.match(r"#{1,3}\s+(.*)", line)
            if head:
                close()
                title, body = head.group(1).strip(), []
            else:
                body.append(line)
        close()
    return out


def section(doc_id: str) -> dict:
    available = sections()
    hit = next((s for s in available if s["id"] == doc_id or s["file"] == doc_id), None)
    if hit is None:
        raise ValueError("Esa sección de la documentación no existe.")
    same = [s for s in available if s["file"] == hit["file"]]
    books = dict((s["file"], s["doc"]) for s in available)
    return {**hit, "siblings": [{"id": s["id"], "title": s["title"]} for s in same],
            "books": [{"file": file, "label": label} for file, label in books.items()]}


def excerpt(markdown: str, terms: list[str]) -> str:
    plain = re.sub(r"[`*_|#>]+", " ", markdown)
    plain = re.sub(r"\s+", " ", plain).strip()
    low = folded(plain)
    at = min((low.find(t) for t in terms if t in low), default=0)
    start = max(0, at - 60)
    return ("…" if start else "") + plain[start:start + 200]
