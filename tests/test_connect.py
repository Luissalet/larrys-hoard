import json, shutil, tempfile, unittest
from pathlib import Path

from relevo.browser import pw
from relevo.core import connect
from relevo.core.service import Service
from tests import helpers as H


class ConnectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_remotes(self):
        self.assertEqual(connect.parse_remote("git@forja.example.test:equipo/demo-utils.git")["path"], "equipo/demo-utils")
        self.assertEqual(connect.parse_remote("https://ana@forja.example.test/equipo/demo-utils")["host"], "forja.example.test")
        self.assertEqual(connect.parse_remote("ssh://git@forja.example.test:7999/equipo/demo-utils.git")["name"], "demo-utils")
        self.assertEqual(connect.api_for("github.com"), "https://api.github.com")
        self.assertEqual(connect.api_for("forja.example.test"), "https://forja.example.test/api/v3")

    def test_a_new_workstation_links_itself_from_one_folder(self):
        # two checkouts whose remotes point at the same forge; the team profile knows nothing yet
        for name in ("demo-utils", "demo-procesador"):
            repo = H.make_repo(self.tmp / "repos" / "grupo" / name)
            H.git(repo, "remote", "add", "origin", f"git@forja.example.test:equipo/{name}.git")
        H.make_repo(self.tmp / "repos" / "sin-remoto")
        s = Service(self.tmp / "puesto", self.tmp / "equipo", "Ana", "")
        out = connect.link_repos(s, str(self.tmp / "repos"))
        self.assertEqual(sorted(out["linked"]), ["demo-procesador", "demo-utils", "sin-remoto"])
        self.assertEqual(out["proposal"]["api"], "https://forja.example.test/api/v3")
        connect.save_team_forge(s, **out["proposal"])
        self.assertEqual(s.profile["forge"]["repos"]["demo-utils"], "equipo/demo-utils")
        saved = json.loads((self.tmp / "equipo" / "perfil.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["forge"]["api"], "https://forja.example.test/api/v3")
        view = connect.overview(s)
        self.assertEqual([(r["name"], bool(r["path"])) for r in view["repos"]], [("demo-procesador", True), ("demo-utils", True), ("sin-remoto", True)])
        self.assertFalse(view["forge"]["connected"])                 # nobody has credentials for that host here
        self.assertIn("forja.example.test/settings/tokens/new", view["forge"]["token_page"])
        self.assertFalse(connect.test(s, "forge")["ok"])

    def test_checkout_path_and_forge_slug_are_separate(self):
        base = self.tmp / "Mis repos"
        checkout = H.make_repo(base / "parser")
        service = Service(self.tmp / "puesto", self.tmp / "equipo", "Ana")
        for origin, candidate in [("git@github.com:equipo/parser.git", "github"),
                                  ("https://bitbucket.example.test/scm/equipo/parser.git", "bitbucket"),
                                  ("https://gitlab.example.test/equipo/parser.git", None)]:
            H.git(checkout, "config", "remote.origin.url", origin)
            result = connect.link_repos(service, str(base))
            self.assertEqual(service.me()["repos"]["parser"], str(Path(checkout).resolve()))
            if candidate:
                self.assertEqual(result["proposal"]["kind"], candidate)
                self.assertEqual(result["proposal"]["repos"]["parser"], "equipo/parser")
            else:
                self.assertIsNone(result["proposal"])
                self.assertEqual(result["manual_hosts"], ["gitlab.example.test"])

    def test_harmless_reads_through_each_connection(self):
        info, forge = H.demo_team(self.tmp / "demo")
        try:
            s = Service(info["ana"], info["team"], "Ana")
            self.assertEqual(connect.test(s, "forge"), {"ok": True, "detail": "Conectado como Ana."})
            self.assertEqual(connect.test(s, "jira"), {"ok": True, "detail": "Conectado como Ana. Los tickets de DEMO se pueden crear con lo que hay en el perfil."})
            git = connect.test(s, "git")
            self.assertTrue(git["ok"], git)
            eng = connect.test(s, "engine")
            self.assertIn("Motor de demostración", eng["detail"])
            view = connect.overview(s)
            self.assertTrue(view["forge"]["connected"] and view["jira"]["connected"])
            self.assertEqual(view["engines"]["current"], "demo")
        finally:
            forge.shutdown(); forge.server_close()

    @unittest.skipUnless(pw.installed() and pw.channels(), "needs the playwright package and an installed browser")
    def test_browser_recipe_and_capture(self):
        page = self.tmp / "hoja.html"
        page.write_text("<title>Planning</title><input id='t-name-box'><input id='cell'><p id='msg'></p><script>"
                        "let target='';const nb=document.querySelector('#t-name-box'),c=document.querySelector('#cell');"
                        "nb.addEventListener('keydown',e=>{if(e.key==='Enter'){target=nb.value;c.focus();}});"
                        "c.addEventListener('keydown',e=>{if(e.key==='Enter'){document.querySelector('#msg').textContent=target+'='+c.value;nb.value='';}});</script>", encoding="utf-8")
        s = Service(self.tmp / "puesto", self.tmp / "equipo", "Ana", str(H.PROFILE))
        card = s.create({"title": "Historia", "owner": "Ana", "ticket": "DEMO-9"})
        try:
            steps = [{"goto": "{url}"}, {"wait": "#t-name-box"}, {"click": "#t-name-box"}, {"type": "{cell}"}, {"press": "Enter"},
                     {"type": "{value}"}, {"press": "Enter"}, {"expect": ["#msg", "{cell}={value}"]}, {"read": ["#msg", "escrito"]}, {"screenshot": "planning-{cell}"}]
            s.profile.data["browser_recipes"]["planning_demo"] = steps
            out = s.run_recipe(card["id"], "planning_demo", {"url": page.as_uri(), "cell": "AD12"}, headless=True)
            self.assertEqual(out["read"]["escrito"], "AD12=DEMO-9")
            v = s.card(card["id"])
            self.assertEqual(v["captures"][0]["file"], "planning-AD12.png")
            self.assertTrue((self.tmp / "equipo" / "evidencias" / card["id"] / "planning-AD12.png").stat().st_size > 1000)
            with self.assertRaises(ValueError) as ctx:
                s.run_recipe(card["id"], "planning_demo", {"url": page.as_uri(), "cell": "AD12", "value": "OTRO"}, headless=True) if False else \
                    s.profile.data["browser_recipes"].__setitem__("rota", [{"goto": page.as_uri()}, {"click": "#no-existe"}]) or s.run_recipe(card["id"], "rota", headless=True)
            self.assertIn("Paso 2 (click)", str(ctx.exception))
        finally:
            pw.close()


if __name__ == "__main__":
    unittest.main()
