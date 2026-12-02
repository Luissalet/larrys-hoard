import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from relevo import demo
from relevo.browser import pw
from relevo.core import gitobs
from relevo.core.service import Service
from relevo.web.server import make_server, shared_board
from tests import helpers


class AttentionTest(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, onerror=demo._writable_then_retry)
        self.a = Service(root / "a", root / "team", "Ana")
        self.b = Service(root / "b", root / "team", "Bea")
        self.source = helpers.make_repo(root / "source")
        clone = root / "clone"
        subprocess.run(["git", "clone", "-q", str(self.source), str(clone)], check=True)
        self.a.set_me({"repos": {"lib": str(self.source)}})
        self.b.set_me({"repos": {"lib": str(clone)}})
        self.a.recovery.announce()
        self.b.recovery.announce()
        self.cid = self.a.create({"owner":"Ana", "title":"Revisar cálculo", "repo":"lib", "component":"Librería", "ticket":"DEMO-101"})["id"]

    def propose(self):
        repo = gitobs.prepare_task_tree(self.a.data, self.cid, str(self.source), "feature/DEMO-101", "develop")
        self.a.recovery.acquire(self.cid,"pr",True).close()
        (Path(repo)/"app.py").write_text("def run():\n    return 2\n", encoding="utf-8")
        self.a.chain.reviews.capture(self.cid, repo, helpers.git(repo, "rev-parse", "HEAD").strip())
        self.record("commit","waiting","Revisa la propuesta.",attention="diff")

    def record(self, station, state, detail, **data):
        self.a.log.append(self.cid, "chain.step", dict(station=station,state=state,detail=detail,**data))

    def test_real_review_transfer_and_private_projection(self):
        self.propose()
        with patch("relevo.core.change_review._snapshot",side_effect=AssertionError("Git en la bandeja")):
            before = len(self.a.log.all())
            result = self.a.state()
            self.assertTrue(self.a.state(result["stamp"])["unchanged"])
            self.assertEqual(len(self.a.log.all()),before)
            self.assertEqual([(row["action"],row["mine"]) for row in result["attention"]],[("diff",True)])
            remote = self.b.state()["attention"][0]
            self.assertEqual((remote["kind"],remote["action"],remote["mine"]),("Diff pendiente","card",False))
        private = shared_board(self.a,"")
        self.assertNotIn("attention", private)
        self.assertNotIn("chain", private["cards"][0])
        self.a.recovery.offer(self.cid,self.b.recovery.station)
        self.assertEqual(self.a.state()["attention"][0]["action"], "card")
        offered = self.b.state()["attention"][0]
        self.assertEqual((offered["action"], offered["mine"], offered["who"]), ("transfer",True,"Bea"))
        self.b.recovery.accept(self.cid)
        self.assertEqual(self.b.state()["attention"][0]["action"],"diff")
        current = self.b.chain.reviews.view(self.cid)
        chosen = self.b.chain.reviews.decide(self.cid,dict(action="discard",target="all",revision=current["revision"]))
        self.b.chain.reviews.decide(self.cid,dict(action="apply",revision=chosen["revision"]))
        self.assertEqual(self.b.state()["attention"],[])
        self.assertEqual(self.a.state()["attention"],[])

    def test_excludes_running_automatic_waits_and_completed_operations(self):
        self.assertEqual(self.a.state()["attention"], [])
        self.a.recovery.acquire(self.cid,"pr",True).close()
        self.record("ci","waiting","Checks en curso",resume="auto")
        self.assertEqual(self.a.state()["attention"], [])
        self.record("fusionar","waiting","Otra persona debe aprobar",resume="auto",attention="approval")
        self.assertEqual(self.a.state()["attention"][0]["action"],"merges")
        self.record("fusionar","ok","Fusionada")
        self.assertEqual(self.a.state()["attention"], [])
        lease = self.a.recovery.acquire(self.cid,"pr",True)
        try:
            self.record("rama","running","Creando rama")
            self.assertEqual(self.a.state()["attention"], [])
        finally:
            lease.close()
        self.assertEqual(self.a.state()["attention"][0]["action"],"recovery")

    @unittest.skipUnless(pw.installed() and pw.channels(),"Se necesita un navegador local.")
    def test_browser_opens_the_pending_diff_and_does_not_advance_the_chain(self):
        from playwright.sync_api import sync_playwright
        self.propose()
        server = make_server(self.a,"127.0.0.1",0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel=pw.channels()[0],headless=True)
            try:
                for size in ({"width":1280,"height":800},{"width":390,"height":844}):
                    page = browser.new_page(viewport=size)
                    page.goto(server.url+"#attention")
                    page.get_by_role("heading",name="Necesita atención").wait_for()
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),size["width"])
                    page.get_by_role("button",name="Todo el equipo",exact=False).click()
                    page.get_by_role("button",name="Revisar diff").click()
                    page.get_by_role("button",name="Conservar todo").wait_for()
                    self.assertFalse(self.a.chain.running(self.cid))
                    page.keyboard.press("Escape")
                    page.go_back()
                    page.get_by_role("heading",name="Necesita atención").wait_for()
                    page.close()
            finally:
                browser.close()
