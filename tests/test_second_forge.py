"""The same story on the self-hosted forge flavour: PROJECT/slug, REST 1.0, build statuses, access tokens."""
import json, shutil, tempfile, threading, unittest
from pathlib import Path

from relevo import demo
from relevo.connectors.bitbucket import Bitbucket
from relevo.connectors.jira import Jira
from relevo.core import connect
from relevo.core.service import Service
from relevo.forge import fake


class SecondForgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.forge = fake.make_server(self.tmp / "forja")
        threading.Thread(target=self.forge.serve_forever, daemon=True).start()
        self.info = demo.build(self.tmp, self.forge)
        profile = Path(self.info["team"]) / "perfil.json"
        data = json.loads(profile.read_text(encoding="utf-8"))
        self.api = self.forge.url + "rest/api/1.0"
        data["forge"] = {"kind": "bitbucket", "api": self.api,
                         "repos": {name: "EQUIPO/" + full.split("/")[-1] for name, full in data["forge"]["repos"].items()}}
        profile.write_text(json.dumps(data), encoding="utf-8")
        self.ana = Service(self.info["ana"], self.info["team"], "Ana")
        self.bea = Service(self.info["bea"], self.info["team"], "Bea")

    def tearDown(self):
        self.forge.shutdown(); self.forge.server_close()
        shutil.rmtree(self.tmp, onerror=demo._writable_then_retry)

    def go(self, service, cid, confirm=""):
        service.chain.start(cid, "final", confirm)
        service.chain.wait(cid, 240)
        v = service.card(cid)
        return v, v["chain"]["steps"][-1]

    def test_connection_reads_who_i_am_with_a_token_or_with_user_and_password(self):
        self.assertEqual(self.ana.forge_kind(), "bitbucket")
        self.assertEqual(connect.test(self.ana, "forge"), {"ok": True, "detail": "Conectado como Ana."})
        self.assertEqual(Bitbucket(self.api, "EQUIPO/demo-utils", "cualquier-secreto", "Bea").whoami(), "Bea")   # basic auth
        view = connect.overview(self.ana)["forge"]
        self.assertEqual(view["kind"], "bitbucket")
        self.assertTrue(view["token_page"].endswith("/account"))

    def test_library_story_from_ticket_to_main(self):
        ana, hub = self.ana, Bitbucket(self.api, "EQUIPO/demo-utils", "Bea")
        cid = ana.create({"title": "Limitar los campos del parser de utilidades", "owner": "Ana",
                          "ticket": "DEMO-17", "repo": "demo-utils", "component": "Librería"})["id"]
        v, last = self.go(ana, cid)
        self.assertEqual((last["station"], last["state"], last.get("resume")), ("fusionar", "waiting", "auto"), last)
        self.assertEqual(v["effective"]["ci"], "En verde")
        pr = hub.get(1)
        self.assertEqual((pr["base"], pr["branch"], pr["author"], pr["state"]), ("develop", "feature/DEMO-17", "Ana", "open"))
        self.assertEqual(hub.checks(pr["head"])["state"], "success")
        self.assertEqual(hub.find("feature/DEMO-17", "develop")["number"], 1)
        mine = [p for p in self.bea.merges()["prs"] if p["repo"] == "demo-utils"]
        self.assertEqual([(p["number"], p["waits"], p["ticket"]) for p in mine], [(1, "falta 1 aprobación", "DEMO-17")])
        self.bea.pr_review("demo-utils", 1, "APPROVE")
        self.assertEqual(hub.reviews(1), {"approved": ["Bea"], "changes": []})
        # develop moves on: the pull request reads as behind, the chain updates the branch and waits at the gate
        other = demo.clone(self.forge.forge.bare("equipo/demo-utils"), self.tmp / "otro", "Carlos")
        demo.commit(other, "DEMO-60 unrelated change", {"docs/notes.md": "x\n"})
        demo._git(other, "push", "-q", "origin", "develop")
        self.assertEqual(hub.get(1)["mergeable_state"], "behind")
        v, last = self.go(ana, cid)
        self.assertEqual((last["station"], last["state"]), ("fusionar", "waiting"), last)
        self.assertTrue(any(s["station"] == "al_dia" and s["state"] == "ok" for s in v["chain"]["steps"]))
        v, last = self.go(ana, cid, confirm="fusionar")
        merged = hub.get(1)
        self.assertEqual(merged["state"], "merged")
        self.assertRegex(merged["merge_sha"], r"^[0-9a-f]{40}$")
        self.assertEqual((last["station"], last["hop"], last["state"]), ("fusionar", 1, "waiting"), last)
        promo = hub.get(2)
        self.assertEqual((promo["base"], promo["branch"]), ("main", "develop"))
        hub.review(2, "APPROVE")
        v, last = self.go(ana, cid, confirm="fusionar")
        self.assertEqual((last["station"], last["state"]), ("cierre", "ok"), last)
        self.assertEqual(v["flow"]["status"], "Completada")
        self.assertEqual(Jira(self.forge.url, "Ana").get("DEMO-17")["status"], "Done")

    def test_a_folder_of_checkouts_from_that_forge_links_itself(self):
        import subprocess
        root = self.tmp / "repos-corp"
        for name in ("alfa", "beta"):
            repo = root / name; repo.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", f"https://git.example.test/bitbucket/scm/proj/{name}.git"], check=True)
        s = Service(self.tmp / "puesto-nuevo", self.tmp / "equipo-nuevo", "Ana")
        out = connect.link_repos(s, str(root))
        self.assertEqual(out["manual_hosts"], [])
        self.assertEqual(out["proposal"], {"kind": "bitbucket", "api": "https://git.example.test/bitbucket/rest/api/1.0",
                                           "repos": {"alfa": "proj/alfa", "beta": "proj/beta"}})
        connect.save_team_forge(s, **out["proposal"])
        self.assertEqual(s.forge_kind(), "bitbucket")
        self.assertEqual(s.profile["forge"]["repos"]["alfa"], "proj/alfa")


if __name__ == "__main__":
    unittest.main()
