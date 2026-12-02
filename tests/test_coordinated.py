import shutil
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from relevo import demo
from relevo.browser import pw
from relevo.connectors.github import GitHub
from relevo.connectors.jira import Jira
from relevo.core import coordinated, gitobs, jornada
from relevo.core.service import Service
from relevo.excel import xlsx
from relevo.forge import fake
from relevo.web.server import make_server
from tests.test_server import call


class CoordinatedTest(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, onerror=demo._writable_then_retry)
        self.hub = fake.make_server(root / "forja")
        self._serve(self.hub)
        producer = demo.PLAN_UTILS["DEMO-72"]
        consumer = {"trabajo": [{"files": {"requirements.txt": "demo-utils==1.4.1\n"},
                                  "commit": "Use the published library"}]}
        with patch.dict(demo.PLAN_UTILS, {"DEMO-101": producer}), patch.dict(demo.PLAN_PROC, {"DEMO-102": consumer}):
            self.info = demo.build(root, self.hub)
        self.s = Service(self.info["ana"], self.info["team"], "Ana")
        self.web = make_server(self.s, "127.0.0.1", 0)
        self._serve(self.web)
        self.title = "Adoptar librería demo-utils en consumidor demo-procesador"
        self.book = Path(self.info["planning"])
        xlsx.write_simple(self.book, "Historias", [
            ["Título", "Descripción", "Esfuerzo", "Responsable", "Crear historia", "ID JIRA", "Fecha de asignación"],
            [self.title, "", 3, "Ana", "", "DEMO-90", ""]])
        self.original = self.book.read_bytes()
        card = self.s.create({"owner":"Ana", "title":self.title, "ticket":"DEMO-90"},
                             planning={"row":2, "owner":"Ana", "title":self.title})
        self.parent = card["id"]
        plan = jornada._dependency_plan(self.s, [{"source":"Planning","title":self.title}], "DEMO-90")
        self.s.log.append(self.parent, "jornada.plan", {"plan":plan})
        self.url = "/api/cards/" + self.parent + "/delivery"

    def _serve(self, server):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def action(self, action, **fields):
        status, value = call(self.web, self.url, {"action": action, **fields})
        self.assertEqual(status, 200, value)
        return value

    def review_first_pr(self, role, cid):
        self.action("start", role=role)
        self.s.chain.wait(cid, 90)
        review_path = f"/api/cards/{cid}/changes"
        _, review = call(self.web, review_path)
        self.assertEqual(review["status"], "pending", self.s.chain.status(cid))
        self.assertFalse(self.s.card(cid)["chain"]["prs"])
        _, kept = call(self.web, review_path, {"revision":review["revision"], "target":"all", "action":"keep"})
        status, state = call(self.web, review_path, {"revision":kept["revision"], "action":"apply"})
        self.assertEqual(status, 200, state)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            chain = self.s.card(cid)["chain"]
            if chain["prs"] and not self.s.chain.running(cid):
                break
            if chain["steps"][-1]["state"] == "failed" and not self.s.chain.running(cid):
                break
            time.sleep(.15)
        self.assertEqual(set(chain["prs"]), {"0"}, self.s.chain.status(cid))
        return chain["prs"]["0"]

    def test_local_two_repo_delivery_and_verified_release(self):
        with ThreadPoolExecutor(2) as threads:
            prepared = list(threads.map(lambda _: self.action("prepare"), range(2)))
        self.assertEqual(prepared[0], prepared[1])
        library, consumer = [row["id"] for row in prepared[0]["steps"]]
        self.assertEqual(sum(bool(c.get("delivery_child")) for c in self.s._cards().values()), 2)
        self.assertEqual(call(self.web, self.url, {"action":"bind","role":"library","ticket":"DEMO-90"})[0], 400)
        with ThreadPoolExecutor(2) as threads:
            results = list(threads.map(lambda _: self.action("create_ticket", role="library"), range(2)))
        self.assertEqual({r["steps"][0]["ticket"] for r in results}, {"DEMO-101"})
        self.assertEqual(self.action("create_ticket", role="consumer")["steps"][1]["ticket"], "DEMO-102")
        with self.assertRaisesRegex(ValueError, "consumidor"):
            coordinated.guard_start(self.s, consumer, "pr")
        self.assertEqual(call(self.web, self.url, {"action":"start","role":"consumer"})[0], 400)
        self.assertFalse(self.s.card(consumer)["chain"]["prs"])
        lib_pr = self.review_first_pr("library", library)
        publish = {"action":"publish", "version":"1.4.1", "evidence":"registro/pruebas/demo-utils/1.4.1"}
        self.assertEqual(call(self.web, self.url, publish)[0], 400)
        hub = GitHub(self.hub.url, "equipo/demo-utils", "Bea")
        live = hub.get(lib_pr["number"])
        hub.review(live["number"], "APPROVE", "Revisión humana de prueba")
        hub.merge(live["number"], sha=live["head"])
        self.assertEqual(call(self.web, self.url, {"action":"start","role":"consumer"})[0], 400)
        status, state = call(self.web, self.url, publish)
        self.assertEqual(status, 200, state)
        self.assertEqual(state["release"]["head"], live["head"])
        self.assertIn("1.4.1", coordinated.scope_note(self.s, consumer))
        self.assertEqual(call(self.web, self.url, {**publish, "version":"1.4.9"})[0], 400)
        pr = self.review_first_pr("consumer", consumer)
        self.assertEqual(pr["base"], "staging")
        checkout = gitobs.existing_task_tree(self.s.data, consumer, self.info["repos"]["ana"]["demo-procesador"])
        self.assertEqual((Path(checkout) / "requirements.txt").read_text().strip(), "demo-utils==1.4.1")
        self.assertEqual(self.book.read_bytes(), self.original)
        self.assertFalse(self.s._card(self.parent)["chain"]["prs"])
        restarted = Service(self.info["ana"], self.info["team"], "Ana")
        self.assertEqual(coordinated.view(restarted, self.parent)["release"], state["release"])
        with self.assertRaisesRegex(ValueError, "primera PR"):
            coordinated.guard_start(self.s, consumer, "final")

    def test_lost_jira_reply_requires_confirmed_id(self):
        self.action("prepare")
        create = Jira.create
        def lost(jira, *args, **kwargs):
            create(jira, *args, **kwargs)
            raise ValueError("Respuesta de Jira perdida")
        with patch.object(Jira, "create", lost):
            self.assertEqual(call(self.web, self.url, {"action":"create_ticket","role":"library"})[0], 400)
        status, problem = call(self.web, self.url, {"action":"create_ticket","role":"library"})
        self.assertEqual(status, 400, problem)
        self.assertIn("DEMO-101", problem["error"])
        self.assertEqual(call(self.web, self.url, {"action":"bind","role":"library","ticket":"DEMO-72"})[0], 400)
        state = self.action("bind", role="library", ticket="DEMO-101")
        self.assertTrue(state["steps"][0]["bound"])
        self.assertEqual(self.action("create_ticket", role="consumer")["steps"][1]["ticket"], "DEMO-102")

    @unittest.skipUnless(pw.installed() and pw.channels(), "Playwright y navegador local necesarios")
    def test_browser_prepares_children_and_links_existing_issue(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel=pw.channels()[0], headless=True)
            try:
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(self.web.url)
                page.locator(f'button.card[data-card="{self.parent}"]').click()
                page.get_by_role("button", name="Preparar dos fichas enlazadas").click()
                panel = page.locator("[data-delivery-panel]")
                panel.locator('button[data-delivery="create_ticket"][data-role="library"]').click()
                panel.get_by_text("DEMO-101", exact=False).wait_for()
                panel.locator('button[data-delivery="bind"][data-role="consumer"]').click()
                page.get_by_label("Ticket de trabajo en Jira").fill("DEMO-17")
                page.get_by_role("button", name="Verificar ticket").click()
                panel.get_by_text("DEMO-17", exact=False).wait_for()
                self.assertEqual(panel.locator('button[data-delivery="start"][data-role="consumer"]').count(), 0)
                self.assertEqual(panel.get_by_role("button", name="Abrir ficha").count(), 2)
                self.assertEqual(errors, [])
            finally:
                browser.close()
