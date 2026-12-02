import json, shutil, tempfile, unittest
from pathlib import Path

from relevo.core import vulns
from relevo.core.service import Service
from tests import helpers as H


class VulnsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = H.make_repo(self.tmp / "demo-utils")
        (self.repo / "reports").mkdir()
        (self.repo / "reports" / "deps.json").write_text(json.dumps({"dependencies": [
            {"name": "requests", "version": "2.19.0", "vulns": [{"id": "ADV-1", "description": "Fuga de cabeceras", "fix_versions": ["2.20.0"]},
                                                              {"id": "ADV-2", "description": "Redirección abierta", "fix_versions": ["2.31.0"]}]},
            {"name": "pyyaml", "version": "5.1", "vulns": [{"id": "ADV-3", "description": "Carga insegura", "fix_versions": ["5.4"]}]}]}), encoding="utf-8")
        (self.repo / "reports" / "code.json").write_text(json.dumps({"findings": [
            {"tool": "analisis", "rule": "S100", "severity": "medium", "title": "Entrada sin validar", "file": "app.py", "line": 4},
            {"tool": "analisis", "rule": "S100", "severity": "critical", "title": "Entrada sin validar", "file": "lote.py", "line": 9}]}), encoding="utf-8")
        self.s = Service(self.tmp / "puesto", self.tmp / "equipo", "Ana", str(H.PROFILE))
        self.s.set_me({"repos": {"demo-utils": str(self.repo)}})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_five_findings_become_three_stories_and_are_not_offered_twice(self):
        g = vulns.groups(self.s, "demo-utils")["groups"]
        self.assertEqual([(x["key"], x["severity"], x["count"]) for x in g],
                         [("rule:S100", "critical", 2), ("pkg:requests", "high", 2), ("pkg:pyyaml", "high", 1)])
        req = next(x for x in g if x["key"] == "pkg:requests")
        self.assertEqual((req["title"], req["fixed"]), ("Actualizar requests a 2.31.0 (2 avisos)", "2.31.0"))   # the update that closes both
        out = vulns.open_stories(self.s, "demo-utils", ["pkg:requests", "rule:S100"])
        self.assertEqual(len(out["created"]), 2)
        card = self.s.card(out["created"][0])["record"] if self.s.card(out["created"][0])["record"]["package"].startswith("requests") else self.s.card(out["created"][1])["record"]
        self.assertEqual((card["kind"], card["severity"], card["fixed"], card["owner"], card["repo"]), ("Vulnerabilidad", "Alta", "2.31.0", "Ana", "demo-utils"))
        self.assertIn("ADV-1", card["alert"]); self.assertIn("ADV-2 · Redirección abierta", card["details"])
        again = vulns.groups(self.s, "demo-utils")["groups"]
        self.assertEqual([bool(x["card"]) for x in again], [True, True, False])
        self.assertEqual(vulns.open_stories(self.s, "demo-utils", ["pkg:requests", "pkg:pyyaml"])["skipped"], ["Actualizar requests a 2.31.0 (2 avisos)"])
        self.assertEqual(len([c for c in self.s.state()["cards"]]), 3)

    def test_issues_are_brought_from_the_analysis_server_without_touching_the_checkout(self):
        import threading
        from relevo.forge import fake
        from tests.helpers import git
        forge = fake.make_server(self.tmp / "forja")
        threading.Thread(target=forge.serve_forever, daemon=True).start()
        try:
            forge.forge.state["analysis"] = [
                {"key": "k1", "project": "equipo:demo-utils", "rule": "python:S5131", "severity": "BLOCKER", "message": "Salida sin escapar", "component": "equipo:demo-utils:web/vista.py", "line": 12},
                {"key": "k2", "project": "equipo:demo-utils", "rule": "python:S5131", "severity": "MAJOR", "message": "Salida sin escapar", "component": "equipo:demo-utils:web/otra.py", "line": 3},
                {"key": "k3", "project": "otro", "rule": "x", "severity": "INFO", "message": "de otro proyecto", "component": "otro:a.py"}]
            profile = json.loads(H.PROFILE.read_text(encoding="utf-8"))
            profile.setdefault("scans", {})["sonar"] = {"url": forge.url.rstrip("/"), "projects": {"demo-utils": "equipo:demo-utils"}}
            team = self.tmp / "equipo2"; team.mkdir()
            (team / "perfil.json").write_text(json.dumps(profile), encoding="utf-8")
            s = Service(self.tmp / "puesto2", team, "Ana")
            s.set_me({"repos": {"demo-utils": str(self.repo)}})
            with self.assertRaises(ValueError):
                vulns.fetch(s, "demo-utils")                               # no token on this workstation yet
            s.set_me({"tokens": {"sonar": "token-de-ana"}})
            before = git(self.repo, "status", "--porcelain")
            self.assertEqual(vulns.fetch(s, "demo-utils"), {"repo": "demo-utils", "count": 2})
            self.assertEqual(git(self.repo, "status", "--porcelain"), before)   # nothing was written into the checkout
            view = vulns.overview(s)
            g = next(x for x in view["repos"][0]["groups"] if x["key"] == "rule:python:S5131")
            self.assertEqual((g["severity"], g["count"], g["package"]), ("critical", 2, "web/otra.py, web/vista.py"))
            self.assertTrue(view["server"]["token"] and view["repos"][0]["server"]["fetched"])
        finally:
            forge.shutdown(); forge.server_close()

    def test_a_repository_that_is_not_linked_says_so(self):
        self.assertEqual(vulns.groups(self.s, "otro")["linked"], False)


if __name__ == "__main__":
    unittest.main()
