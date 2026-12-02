"""A made-up team to try Larry's Hoard end to end.

Two people, two repositories with a real remote, a stand-in Jira and forge, a
planning workbook and an engine that applies prepared changes. Everything is
invented; the git repositories, the pull requests and the checks are real.
"""
from __future__ import annotations

from datetime import date, timedelta
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("RELEVO_SECRETS", "file")   # the demo's made-up tokens stay out of the real credential vault

from .core.service import Service
from .excel import xlsx

PROFILE = Path(__file__).resolve().parent.parent / "perfil.demo.json"

APP = "def parse(text):\n    \"\"\"Splits a comma separated line into clean fields.\"\"\"\n    return [part.strip() for part in text.split(\",\")]\n"
TEST = ("import unittest\n\nfrom app import parse\n\n\nclass ParseTest(unittest.TestCase):\n"
        "    def test_fields_are_trimmed(self):\n        self.assertEqual(parse(\"a, b ,c\"), [\"a\", \"b\", \"c\"])\n")
TEST_LIMIT = TEST + ("\n    def test_limit_keeps_the_first_fields(self):\n        self.assertEqual(parse(\"a,b,c,d\", limit=2), [\"a\", \"b\"])\n"
                     "\n    def test_no_limit_keeps_everything(self):\n        self.assertEqual(len(parse(\"a,b,c,d\")), 4)\n")
APP_BROKEN = ("API_KEY = \"k9Qz7LmP2xVb84Tr\"\n\n\ndef parse(text, limit=None):\n    \"\"\"Splits a comma separated line into clean fields.\"\"\"\n"
              "    fields = [part.strip() for part in text.split(\",\")]\n    return fields[:limit - 1] if limit else fields\n")
APP_FIXED = ("def parse(text, limit=None):\n    \"\"\"Splits a comma separated line into clean fields, at most ``limit`` of them.\"\"\"\n"
             "    fields = [part.strip() for part in text.split(\",\")]\n    return fields[:limit] if limit else fields\n")


def _writable_then_retry(fn, path, _exc):
    os.chmod(path, stat.S_IWRITE)      # git marks its objects read-only on Windows
    fn(path)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Demo", "-c", "user.email=demo@example.test",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


def commit(repo: Path, message: str, files: dict) -> None:
    for name, text in files.items():
        f = repo / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8", newline="\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)


def sarif(*results) -> str:
    return json.dumps({"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "analizador-demo", "rules": []}}, "results": [
        {"ruleId": rule, "level": level, "message": {"text": text},
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": file}, "region": {"startLine": line, "snippet": {"text": text}}}}]}
        for rule, level, text, file, line in results]}]}, indent=1)


def make_remote(remotes: Path, name: str, plan: dict, integration: str = "") -> Path:
    """A bare repository with main, develop and optionally an integration branch."""
    seed = remotes / (name + "-seed")
    seed.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True, capture_output=True)
    commit(seed, "Initial version", {
        "pyproject.toml": f'[tool.poetry]\nname = "{name}"\nversion = "1.4.0"\n',
        "CHANGELOG.md": "# Changelog\n\n## 1.4.0\n- Primera versión\n",
        "app.py": APP, "tests/__init__.py": "", "tests/test_app.py": TEST, ".gitignore": "__pycache__/\n",
        "reports/scan.sarif": sarif(("PY100", "warning", "Uso de assert en código de producción", "app.py", 2)),
        ".relevo-demo.json": json.dumps(plan, ensure_ascii=False, indent=1),
    })
    _git(seed, "branch", "develop")
    if integration:
        _git(seed, "checkout", "-q", "-b", integration, "develop")
        commit(seed, "Integration settings", {"deploy/pre.yml": "stage: pre\n"})
        _git(seed, "checkout", "-q", "main")
    bare = remotes / (name + ".git")
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(bare)], check=True, capture_output=True)
    shutil.rmtree(seed, onerror=_writable_then_retry)
    return bare


def clone(bare: Path, where: Path, who: str) -> Path:
    where.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", "--branch", "develop", str(bare), str(where)], check=True, capture_output=True)
    for k, v in (("user.name", who), ("user.email", f"{who.lower()}@example.test"), ("commit.gpgsign", "false")):
        _git(where, "config", k, v)
    return where


PLAN_UTILS = {"DEMO-17": {
    "trabajo": [{"files": {"app.py": APP_BROKEN, "tests/test_app.py": TEST_LIMIT},
                 "say": "Added an optional field limit to parse().", "commit": "Add an optional field limit to parse"}],
    "arreglar": [{"files": {"app.py": APP_FIXED, "pyproject.toml": '[tool.poetry]\nname = "demo-utils"\nversion = "1.5.0"\n',
                            "CHANGELOG.md": "# Changelog\n\n## 1.5.0\n- parse() admite un límite de campos\n\n## 1.4.0\n- Primera versión\n"},
                  "say": "Fixed the off-by-one, removed the hard-coded key, bumped the version and the changelog.",
                  "commit": "Fix the field limit and release 1.5.0"}],
    "revisar": [{"say": "app.py:4 — limit=0 returns every field; acceptable, documented as 'no limit'.", "verdict": "APPROVE"}],
}}
PLAN_PROC = {"DEMO-48": {
    "trabajo": [{"files": {"app.py": APP_FIXED, "tests/test_app.py": TEST_LIMIT}, "say": "The processor now accepts a field limit.",
                 "commit": "Validate the deployment output with a field limit"}],
    "revisar": [{"say": "No defects found.", "verdict": "APPROVE"}],
}}


# The fake Jira numbers new stories from 101. Title keys also work if another local story was created first.
PLAN_PROC["Contar los campos del lote"] = {"trabajo": [{
    "files": {"app.py": APP + "\n\ndef count_fields(text):\n    return len(parse(text)) if text.strip() else 0\n",
              "tests/test_count.py": "import unittest\nfrom app import count_fields\n\nclass CountTest(unittest.TestCase):\n    def test_three_fields(self):\n        self.assertEqual(count_fields('a, b, c'), 3)\n"},
    "commit": "Count fields in a processing batch"}]}
PLAN_UTILS["DEMO-72"] = {"trabajo": [{"files": {
    "docs/index.md": "# Índice\n\n- [Guía del parser](parser.md)\n",
    "docs/parser.md": "# Parser\n\nLa función parse divide una línea CSV simple en campos.\n",
    "pyproject.toml": '[tool.poetry]\nname = "demo-utils"\nversion = "1.4.1"\n',
    "CHANGELOG.md": "# Changelog\n\n## 1.4.1\n- Documentar el parser en el índice.\n\n## 1.4.0\n- Primera versión\n",
}, "commit": "Index the parser documentation"}]}


COORD_TICKET = "DEMO-80"
COORD_TITLE = "Normalizar los códigos del lote"
COORD_DETAILS = ("Actualizar la librería demo-utils y el consumidor demo-procesador. "
                 "Publicar 1.6.0 antes de actualizar la copia local que usa el procesador. "
                 "Quitar espacios y códigos vacíos, y convertir los códigos a mayúsculas.")
COORD_MODULE = """def normalized_codes(raw):
    return [code.strip().upper() for code in raw.split(",") if code.strip()]
"""
COORD_TEST = """import unittest
from demo_utils import normalized_codes

class CodesTest(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(normalized_codes(" a1, , b2 "), ["A1", "B2"])
"""
PLAN_UTILS[f"{COORD_TICKET} · demo-utils · {COORD_TITLE}"] = {"trabajo": [{"files": {
    "demo_utils/__init__.py": COORD_MODULE, "tests/test_codes.py": COORD_TEST,
    "pyproject.toml": '[tool.poetry]\nname = "demo-utils"\nversion = "1.6.0"\n',
    "CHANGELOG.md": "# Changelog\n\n## 1.6.0\n- Normaliza códigos de lote.\n\n## 1.4.0\n- Primera versión\n",
}, "commit": "Release batch code normalization in demo-utils 1.6.0"}]}
PLAN_PROC[f"{COORD_TICKET} · demo-procesador · {COORD_TITLE}"] = {"trabajo": [{"files": {
    "vendor/__init__.py": "", "vendor/demo_utils/__init__.py": COORD_MODULE,
    "vendor/demo_utils/VERSION": "1.6.0\n",
    "batch.py": 'from vendor.demo_utils import normalized_codes\n\ndef build_batch(raw):\n    return {"codes": normalized_codes(raw)}\n',
    "tests/test_batch.py": 'import unittest\nfrom batch import build_batch\n\nclass BatchTest(unittest.TestCase):\n    def test_batch(self):\n        self.assertEqual(build_batch(" a1, , b2 "), {"codes": ["A1", "B2"]})\n',
}, "commit": "Use the bundled demo-utils 1.6.0 in batch processing"}]}


def team_profile(forge_url: str, engine: str = "demo") -> dict:
    prof = json.loads(PROFILE.read_text(encoding="utf-8"))
    prof["planning"]["columns"]["assigned_on"] = "Fecha de asignación"
    prof["jira"] = {"url": forge_url.rstrip("/"), "project": "DEMO", "issue_type": "Story",
                    "status": {"start": "In Progress", "review": "In Review", "done": "Done"}}
    prof["forge"] = {"kind": "github", "api": forge_url.rstrip("/"), "repos": {"demo-utils": "equipo/demo-utils", "demo-procesador": "equipo/demo-procesador"}}
    prof["repositories"] = {"demo-utils": {"component": "Librería", "match": "parser|utilidades|informe|índice"},
                            "demo-procesador": {"component": "Proceso", "match": "procesador|despliegue"}}
    prof["chain"] = {"engine": engine, "review": True, "max_fix": 3, "gates": ["fusionar"], "approvals": 1,
                     "checks": {"*": [f'"{sys.executable}" -m unittest discover -q']}, "ci_timeout": 120}
    return prof


def seed_workstation(service):
    """Add the starter library to demo desks, including desks created by older versions."""
    from .core import rules
    from .core.knowledge import Knowledge

    if any(e["type"] == "demo.library-ready" for e in service.log.by_author(service.log.slug)):
        return
    books = Knowledge(service)
    titles = {d["title"] for d in books.list({"archived": "all"})["items"]}
    examples = [
        {"title": "Primera PR de un proceso de ejemplo", "repo": "demo-procesador", "category": "Entrega", "engine_context": True,
         "tags": ["ramas", "staging"],
         "body": "Parte de develop actualizado. Incorpora a la rama de trabajo la rama de integración verificada del servicio. En demo-procesador es staging. Abre allí la primera PR. Después de validar, promueve a develop y finalmente a main."},
        {"title": "Validar antes de promover una librería", "repo": "demo-utils", "category": "Entrega", "engine_context": True,
         "tags": ["librería", "pruebas", "release"],
         "body": "Abre la primera PR de la rama de trabajo hacia develop. Vincula el ticket y el resultado de las pruebas al commit revisado. Comprueba la versión y el changelog antes de promover a main."},
        {"title": "Revisar los cambios de Copilot", "category": "Desarrollo", "tags": ["diff", "Copilot", "revisión"],
         "url": "https://code.visualstudio.com/docs/agents/run/review-code-edits",
         "body": "En Larry's Hoard, abre Revisar cambios desde la ficha. En la vista en paralelo puedes conservar un fragmento y descartar otro. Aplica la selección cuando hayas decidido sobre todos los fragmentos."},
        {"title": "Registrar una historia del planning", "category": "Planificación", "tags": ["Excel", "Jira", "ticket"],
         "body": "Comprueba primero si la fila o el proyecto de Jira ya tienen una historia para el encargo. Registra el ID en el planning antes de crear la rama. Si falta el repositorio, aclara el destino en la ficha."},
    ]
    for entry in examples:
        if entry["title"] not in titles:
            books.create(entry)
    team = next(scope for scope in rules.view(service)["scopes"] if scope["id"] == "team")
    if team["revision"] == rules.ROOT:
        instructions = "Incluye el ticket en cada commit y cubre el comportamiento nuevo con una prueba. En el relevo indica qué se ha validado y qué queda por revisar."
        rules.save(service, {"scope": "team", "revision": team["revision"],
                             "values": {**team["values"], "instructions": instructions}})
    service.log.append("", "demo.library-ready", {})


def build(root: Path, forge) -> dict:
    """Creates the scratch team under ``root``. ``forge`` is a running ``relevo.forge.fake`` server rooted at ``root/forja``."""
    root = Path(root)
    f = forge.forge
    team = root / "carpeta-compartida"
    team.mkdir(parents=True)
    (team / "perfil.json").write_text(json.dumps(team_profile(forge.url), ensure_ascii=False, indent=1), encoding="utf-8")
    utils = make_remote(f.remotes, "demo-utils", PLAN_UTILS)
    proc = make_remote(f.remotes, "demo-procesador", PLAN_PROC, integration="staging")
    for key, title, who, desc in (
            (COORD_TICKET, COORD_TITLE, "Bea", COORD_DETAILS),
            ("DEMO-17", "Limitar los campos del parser de utilidades", "Ana", "parse() debe aceptar un límite opcional de campos. Publicar como 1.5.0."),
            ("DEMO-48", "Validar el despliegue del procesador", "Bea", "El procesador debe aceptar el límite de campos de la librería."),
            ("DEMO-72", "Actualizar el índice de documentos", "Ana", "Comprobar el índice tras la publicación.")):
        f.create_issue({"project": {"key": "DEMO"}, "summary": title, "description": desc, "assignee": {"name": who}}, key=key)
    book = team / "Planning-demo.xlsx"
    today = date.today().isoformat()
    xlsx.write_simple(book, "Historias", [
        ["Título", "Descripción", "Esfuerzo", "Responsable", "Crear historia", "ID JIRA", "Fecha de asignación"],
        ["Contar los campos del lote", "En demo-procesador, añadir count_fields(text) y cubrir el caso de tres campos.", 3, "Ana", "", "", today],
        ["Limitar los campos del parser de utilidades", "parse() debe aceptar un límite opcional de campos.", 2, "Ana", "", "DEMO-17", today],
        ["Validar el despliegue del procesador", "Aceptar el límite de campos.", 3, "Bea", "", "DEMO-48", today],
        ["Actualizar el índice de documentos", "Comprobar el índice tras la publicación.", 3, "Ana", "", "DEMO-72", today],
        ["Medición del lote anterior", "Revisar demo-procesador.", 2, "Ana", "", "", (date.today() - timedelta(days=7)).isoformat()],
        [COORD_TITLE, COORD_DETAILS, 5, "Bea", "", COORD_TICKET, today],
    ])
    out = {"root": str(root), "team": str(team), "planning": str(book), "repos": {}}
    for who in ("Ana", "Bea"):
        key = who.lower()
        home = root / f"puesto-{key}"
        repos = {"demo-utils": str(clone(utils, home / "repos" / "demo-utils", who)),
                 "demo-procesador": str(clone(proc, home / "repos" / "demo-procesador", who))}
        s = Service(home / "datos", team, who)
        s.set_me({"repos": repos, "planning": str(book), "tokens": {"jira": who, "forge": who}})   # made-up tokens, file store
        out[key], out["repos"][key] = str(home / "datos"), repos
    bea = Service(out["bea"], team, "Bea")
    c2 = bea.create({"title": "Validar el despliegue del procesador", "owner": "Bea", "ticket": "DEMO-48", "repo": "demo-procesador",
                     "component": "Proceso", "details": "El procesador debe aceptar el límite de campos de la librería."},
                    planning={"row": 4, "owner": "Bea", "title": "Validar el despliegue del procesador"})
    bea.create({"title": "Corregir el filtro del informe", "owner": "Bea", "ticket": "DEMO-50", "repo": "demo-informes",
                "component": "Librería", "branch": "feature/DEMO-50", "pr": "#18 · demo-informes", "base": "develop",
                "head": "abc218f", "tested": "abc218f", "ci": "En verde", "evidence": "Ejecución de muestra 81",
                "promotion": "Release de muestra 1.2.1"})
    # Bea's story is already on its way: her chain ran up to the pull request and waits for a teammate.
    bea.chain.start(c2["id"], "final")
    bea.chain.wait(c2["id"], 180)
    from .core.jornada import jornada
    parent = bea.create({"title": COORD_TITLE, "owner": "Bea", "ticket": COORD_TICKET, "details": COORD_DETAILS},
                        planning={"row": 7, "owner": "Bea", "title": COORD_TITLE})
    preview = jornada(bea, "Consulta mi jornada")
    plan = next(item["plan"] for item in preview["items"] if item["ticket"] == COORD_TICKET)
    bea.log.append(parent["id"], "jornada.plan", {"plan": dict(plan, parent_card=parent["id"])})
    out["coordinated_card"] = parent["id"]
    out["bea_card"] = c2["id"]
    return out
