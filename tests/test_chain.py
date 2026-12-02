import shutil, tempfile, threading, unittest
from pathlib import Path

from relevo import demo
from relevo.connectors.github import GitHub
from relevo.connectors.jira import Jira
from relevo.core.service import Service
from relevo.forge import fake


class ChainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.forge = fake.make_server(self.tmp / "forja")
        threading.Thread(target=self.forge.serve_forever, daemon=True).start()
        self.info = demo.build(self.tmp, self.forge)
        self.ana = Service(self.info["ana"], self.info["team"], "Ana")
        self.bea = Service(self.info["bea"], self.info["team"], "Bea")

    def tearDown(self):
        self.forge.shutdown(); self.forge.server_close()
        shutil.rmtree(self.tmp, onerror=demo._writable_then_retry)

    def card(self, service, ticket):
        return next(c for c in service.state()["cards"] if c["effective"]["ticket"] == ticket)

    def go(self, service, cid, confirm=""):
        service.chain.start(cid, "final", confirm)
        service.chain.wait(cid, 240)
        v = service.card(cid)
        return v, v["chain"]["steps"][-1]

    def test_jornada_from_homepage_to_reviewed_first_pr(self):
        import time
        from tests.test_server import call
        from relevo.core.jornada import EXAMPLE
        from relevo.web.server import make_server
        from urllib.request import urlopen

        srv = make_server(self.ana, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with urlopen(srv.url) as response:
            html = response.read().decode()
        self.assertEqual(html.count('id="jornada-command"'), 1)
        self.assertNotIn('id="sayText"', html)
        self.assertIn(EXAMPLE, html)
        before = len(self.ana.log.all())
        status, preview = call(srv, "/api/say", {"text": "Consulta mi jornada"})
        self.assertEqual((status, preview["mode"], len(self.ana.log.all())), (200, "preview", before))
        self.assertGreaterEqual(preview["excluded"], 1)
        self.assertNotIn("Medición del lote anterior", {i["title"] for i in preview["items"]})
        status, result = call(srv, "/api/say", {"text": EXAMPLE})
        self.assertEqual(status, 200)
        self.assertEqual([i["status"] for i in result["items"]], ["started"] * 3)
        cid = next(i["card"] for i in result["items"] if i["title"] == "Contar los campos del lote")
        for item in result["items"]:
            end = time.monotonic() + 60
            while time.monotonic() < end:
                card = self.ana.card(item["card"])
                if card["chain"]["steps"] and not self.ana.chain.running(item["card"]):
                    break
                time.sleep(.15)
            self.assertTrue(card["chain"]["steps"], item)
        status, review = call(srv, f"/api/cards/{cid}/changes")
        self.assertEqual(status, 200, review)
        self.assertEqual((status, review["status"]), (200, "pending"), (review, self.ana.card(cid)["chain"]["steps"], self.ana.chain.status(cid)))
        rec = self.ana.card(cid)["effective"]
        self.assertEqual((rec["ticket"], rec["repo"], rec["branch"]), ("DEMO-101", "demo-procesador", "feature/DEMO-101"))
        self.assertFalse(rec["pr"])
        self.assertIn("DEMO-101", {r["ticket"] for r in self.ana.planning_rows()["rows"]})
        status, kept = call(srv, f"/api/cards/{cid}/changes", {"revision": review["revision"], "action": "keep", "target": "all"})
        self.assertEqual(status, 200, kept)
        status, applied = call(srv, f"/api/cards/{cid}/changes", {"revision": kept["revision"], "action": "apply"})
        self.assertEqual(status, 200, applied)
        limit = time.monotonic() + 90
        while time.monotonic() < limit:
            after = self.ana.card(cid)
            if after["chain"]["prs"] and not self.ana.chain.running(cid):
                break
            time.sleep(.15)
        self.assertEqual(after["chain"]["steps"][-1]["station"], "pr", after["chain"]["steps"][-1])
        self.assertEqual(after["chain"]["prs"]["0"]["base"], "staging")
        self.assertFalse(after["chain"]["prs"]["0"].get("merged"))
        _, duplicate = call(srv, "/api/say", {"text": EXAMPLE})
        self.assertEqual(duplicate["started"], 0)

    def test_library_story_from_ticket_to_main(self):
        ana, hub = self.ana, GitHub(self.forge.url, "equipo/demo-utils", "Bea")
        # This independent, explicitly authorized release exercises promotion all the way to main.
        cid = ana.create({"title": "Limitar los campos del parser de utilidades", "owner": "Ana",
                          "ticket": "DEMO-17", "repo": "demo-utils", "component": "Librería"})["id"]
        v, last = self.go(ana, cid)
        stations = [(s["station"], s["state"]) for s in v["chain"]["steps"]]
        # the work broke a test, left a credential and forgot the release files: one repair round fixed the three
        self.assertIn(("comprobar", "ok"), stations)
        self.assertEqual(v["chain"]["fix"], 0)
        self.assertTrue(any("arreglo 1 aplicado" in (s["detail"] or "") for s in v["chain"]["steps"]))
        self.assertEqual((last["station"], last["state"], last.get("resume")), ("fusionar", "waiting", "auto"))
        self.assertIn("aprobación", last["detail"])
        self.assertEqual(v["effective"]["pr"], "#1 · demo-utils")
        self.assertEqual(v["effective"]["ci"], "En verde")
        self.assertEqual(Jira(self.forge.url, "Ana").get("DEMO-17")["status"], "In Review")
        pr = hub.get(1)
        self.assertEqual((pr["base"], pr["branch"], pr["author"]), ("develop", "feature/DEMO-17", "Ana"))
        log = [l for l in subprocess_log(self.info["repos"]["ana"]["demo-utils"], "feature/DEMO-17")]
        self.assertEqual(log[:2], ["DEMO-17 Fix the field limit and release 1.5.0", "DEMO-17 Add an optional field limit to parse"])
        # Bea sees it in the team's pull requests and approves; meanwhile develop moves on
        mine = [p for p in self.bea.merges()["prs"] if p["repo"] == "demo-utils"]
        self.assertEqual([(p["number"], p["waits"], p["ticket"]) for p in mine], [(1, "falta 1 aprobación", "DEMO-17")])
        self.bea.pr_review("demo-utils", 1, "APPROVE")
        other = demo.clone(self.forge.forge.bare("equipo/demo-utils"), self.tmp / "otro", "Carlos")
        demo.commit(other, "DEMO-60 unrelated change", {"docs/notes.md": "x\n"})
        demo._git(other, "push", "-q", "origin", "develop")
        # the chain brings the branch up to date, re-checks, pushes, waits for CI again and stops at the gate
        v, last = self.go(ana, cid)
        self.assertEqual((last["station"], last["state"]), ("fusionar", "waiting"))
        self.assertIn("Parada antes de fusionar", last["detail"])
        self.assertTrue(any(s["station"] == "al_dia" and s["state"] == "ok" for s in v["chain"]["steps"]))
        v, last = self.go(ana, cid, confirm="fusionar")
        # merged into develop; the promotion to main is opened by itself and waits for its own approval
        self.assertEqual(hub.get(1)["state"], "merged")
        self.assertEqual((last["station"], last["hop"], last["state"]), ("fusionar", 1, "waiting"))
        promo = hub.get(2)
        self.assertEqual((promo["base"], promo["branch"]), ("main", "develop"))
        hub.review(2, "APPROVE")
        v, last = self.go(ana, cid, confirm="fusionar")
        self.assertEqual((last["station"], last["state"]), ("cierre", "ok"))
        self.assertEqual(v["flow"]["status"], "Completada")
        self.assertIn("Fusionada en main", v["effective"]["promotion"])
        self.assertEqual(Jira(self.forge.url, "Ana").get("DEMO-17")["status"], "Done")
        self.assertEqual(self.bea.card(cid)["flow"]["status"], "Completada")       # the teammate sees it too

    def test_service_story_merges_the_integration_branch_and_a_new_story_gets_its_ticket(self):
        v = self.card(self.bea, "DEMO-48")                     # the demo already ran Bea's chain
        last = v["chain"]["steps"][-1]
        self.assertEqual((last["station"], last["state"]), ("fusionar", "waiting"))
        self.assertTrue(v["observed"]["git"]["merged_first"])
        self.assertEqual(GitHub(self.forge.url, "equipo/demo-procesador", "Ana").get(1)["base"], "staging")
        self.assertEqual(len(self.ana.jira_pull()["created"]), 2)               # DEMO-17 and DEMO-72 were assigned in Jira


def subprocess_log(repo, ref="HEAD"):
    import subprocess
    return subprocess.run(["git", "-C", repo, "log", "--format=%s", "-n", "5", ref], capture_output=True, text=True, encoding="utf-8").stdout.splitlines()


if __name__ == "__main__":
    unittest.main()
