import json, subprocess
from pathlib import Path
from relevo.excel import xlsx

PROFILE = Path(__file__).resolve().parent.parent / "perfil.demo.json"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=Demo", "-c", "user.email=demo@example.test",
                           "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout


def make_repo(path: Path, integration: str = "") -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    (path / "pyproject.toml").write_text('[tool.poetry]\nname = "demo-utils"\nversion = "1.4.0"\n', encoding="utf-8")
    (path / "CHANGELOG.md").write_text("# Changelog\n\n## 1.4.0\n- Base\n", encoding="utf-8")
    (path / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    git(path, "add", "-A"); git(path, "commit", "-qm", "Base")
    git(path, "branch", "develop")
    if integration:
        git(path, "branch", integration, "develop")
    git(path, "checkout", "-q", "develop")
    return path


def commit(repo: Path, message: str, files: dict):
    for name, text in files.items():
        f = repo / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", message)


def sarif(*results):
    return json.dumps({"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "analizador-demo", "rules": []}}, "results": [
        {"ruleId": rule, "level": level, "message": {"text": text},
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": file}, "region": {"startLine": line, "snippet": {"text": text}}}}]}
        for rule, level, text, file, line in results]}]})


def make_planning(path: Path):
    rows = [["Título", "Descripción", "Esfuerzo", "Responsable", "Crear historia", "ID JIRA"],
            ["Medir el tiempo del informe", "Registrar el tiempo por ejecución.", 3, "Ana", "", ""],
            ["Revisar la validación de entrada", "Cubrir el caso vacío.", 2, "Bea", "", "DEMO-71"],
            ["Actualizar el índice de documentos", "Comprobar el índice tras publicar.", 3, "Ana", "", "DEMO-72"]]
    xlsx.write_simple(path, "Historias", rows)
    return path


def demo_team(root):
    """The made-up team with its stand-in Jira and forge running. Returns (info, forge server)."""
    import threading
    from relevo import demo
    from relevo.forge import fake
    forge = fake.make_server(Path(root) / "forja")
    threading.Thread(target=forge.serve_forever, daemon=True).start()
    return demo.build(Path(root), forge), forge
