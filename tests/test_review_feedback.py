import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from relevo import demo
from relevo.agents.demo_agent import REVIEW_EXAMPLE
from relevo.browser import pw
from relevo.core import gitobs
from relevo.core.service import Service
from relevo.web.server import make_server
from tests.helpers import make_repo, git
from tests.test_server import call


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="relevo-feedback-"))
        self.addCleanup(shutil.rmtree, root, onerror=demo._writable_then_retry)
        self.s = Service(root / "desk", root / "team", "Ana")
        source = make_repo(root / "source")
        (source / ".relevo-demo.json").write_text("{}")
        git(source, "add", ".relevo-demo.json")
        git(source, "commit", "-qm", "Prepared demo")
        self.s.set_me({"repos": {"demo": str(source)}, "engine": "demo"})
        self.cid = self.s.create({"title":"Contar los campos del lote", "repo":"demo", "component":"Librería",
                                  "ticket":"DEMO-18", "owner":"Ana"})["id"]
        self.repo = Path(gitobs.prepare_task_tree(self.s.data, self.cid, str(source), "feature/DEMO-18", "develop"))
        self.head = git(self.repo, "rev-parse", "HEAD").strip()
        self.s.recovery.acquire(self.cid, "pr", True).close()
        (self.repo / "app.py").write_text("def count_fields(value):\n    return len(value.split())\n")
        tests = self.repo / "tests"
        tests.mkdir(exist_ok=True)
        (tests / "test_count.py").write_text("import unittest\nfrom app import count_fields\n")
        self.s.chain.reviews.capture(self.cid, str(self.repo), self.head)
        self.srv = make_server(self.s, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = f"/api/cards/{self.cid}/changes"
        _, proposal = call(self.srv, self.url)
        file = next(f for f in proposal["files"] if f["path"] == "app.py")
        _, kept = call(self.srv, self.url, {"action":"keep", "target":file["id"], "revision":proposal["revision"]})
        self.body = {"action":"request_changes", "target":file["hunks"][0]["id"], "revision":kept["revision"],
                     "head": self.head, "comment":REVIEW_EXAMPLE}

    def test_retry_feedback_keeps_choices_and_returns_to_review(self):
        status, result = call(self.srv, self.url, self.body)
        self.assertEqual(status, 200, result)
        self.assertEqual((result["status"], result["revision"]), ("pending", self.body["revision"] + 1))
        files = {f["path"]: f for f in result["files"]}
        self.assertEqual(files["app.py"]["hunks"][0]["choice"], "keep")
        self.assertFalse(files["tests/test_empty_input.py"]["hunks"][0]["choice"])
        subprocess.run([sys.executable,"-B","-m","unittest","discover","-s","tests","-p","test_empty_input.py"],
                       cwd=self.repo, check=True, capture_output=True)
        self.assertEqual(git(self.repo,"rev-parse","HEAD").strip(), self.head)
        self.assertFalse(self.s.card(self.cid)["chain"]["prs"])
        self.assertEqual(call(self.srv,self.url,self.body)[0],409)
        self.assertEqual(self.s.card(self.cid)["measurement"]["turns"][-1]["station"],"corregir_revision")
        self.assertTrue(any(REVIEW_EXAMPLE in ev["text"] for ev in self.s.card(self.cid)["history"]))

    def test_concurrent_editor_and_engine_failure_leave_original_edits(self):
        wrong_head = {**self.body, "head": "0"*40}
        self.assertEqual(call(self.srv, self.url, wrong_head)[0],409)
        def racing_engine(cid, scratch, source, feedback):
            self.assertEqual(json.loads(feedback)["archivo"],"app.py")
            self.assertIn("count_fields",json.loads(feedback)["fragmento"])
            (scratch / "app.py").write_text("engine edition\n")
            (self.repo / "app.py").write_text("human edition\n")
        bad = {**self.body, "comment": "petición fuera de la demo"}
        self.assertEqual(call(self.srv,self.url,bad)[0],400)
        self.assertEqual(call(self.srv,self.url)[1]["revision"],self.body["revision"])
        with patch.object(self.s.chain, "correct_proposal", side_effect=racing_engine):
            self.assertEqual(call(self.srv,self.url,self.body)[0],409)
        self.assertEqual((self.repo/"app.py").read_text(), "human edition\n")
        self.assertEqual(call(self.srv,self.url)[1]["status"],"stale")

    def test_recover_reply_lost_after_git_applied_corrected_tree(self):
        reviews = self.s.chain.reviews
        settle = reviews._settle_correction
        def lose_reply(repo, state):
            if state.get("next_correction"):
                raise RuntimeError("Respuesta perdida después de aplicar Git")
            return settle(repo, state)
        with patch.object(reviews, "_settle_correction", side_effect=lose_reply):
            with self.assertRaisesRegex(RuntimeError, "Respuesta perdida"):
                reviews.request_changes(self.cid, self.body)
        self.assertTrue((self.repo/"tests/test_empty_input.py").is_file())
        _, observed = call(self.srv, self.url)
        self.assertEqual(observed["revision"], self.body["revision"] + 1)
        self.assertEqual(observed["status"], "pending")
        self.assertEqual(call(self.srv,self.url,self.body)[0],409)
        status, kept = call(self.srv,self.url,{"action":"keep","target":"all","revision":observed["revision"]})
        self.assertEqual(status,200,kept)
        self.assertNotIn("next_correction",reviews.state(self.cid))

    @unittest.skipUnless(pw.installed() and pw.channels(), "Se necesita un navegador local.")
    def test_request_from_diff_in_browser(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel=pw.channels()[0], headless=True)
            try:
                page = browser.new_page()
                page.goto(self.srv.url)
                page.get_by_role("button",name="Revisar cambios").click()
                page.get_by_role("button",name="Comentar fragmento").first.click()
                page.get_by_role("button",name="Usar petición de ejemplo").click()
                page.get_by_role("button",name="Enviar corrección").click()
                page.get_by_role("heading",name="tests/test_empty_input.py").wait_for()
                self.assertFalse(page.get_by_role("button",name="Aplicar y continuar").is_enabled())
            finally:
                browser.close()
