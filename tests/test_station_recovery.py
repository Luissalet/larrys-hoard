import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from relevo import demo
from relevo.browser import pw
from relevo.core import gitobs
from relevo.core.jornada import EXAMPLE, jornada
from relevo.core.recovery import Busy
from relevo.core.service import Service
from tests import helpers as H
from tests import test_jornada


class StationRecoveryTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="relevo dos puestos "))
        self.addCleanup(shutil.rmtree, root, onerror=demo._writable_then_retry)
        self.a = Service(root / "a", root / "team", "Ana")
        self.b = Service(root / "b", root / "team", "Bea")
        source = H.make_repo(root / "origen")
        other = root / "otro"
        subprocess.run(["git", "clone", "-q", str(source), str(other)], check=True)
        self.a.set_me({"repos": {"lib": str(source)}})
        self.b.set_me({"repos": {"lib": str(other)}})
        self.cid = self.a.create({"title": "Trabajo de prueba", "owner": "Ana", "ticket": "DEMO-101",
                                  "repo": "lib", "component": "Librería"})["id"]
        self.a.recovery.announce()
        self.b.recovery.announce()

    def test_actual_process_exit_releases_claim_and_preserves_station(self):
        script = """from relevo.core.service import Service
import sys, os
s=Service(sys.argv[1], sys.argv[2], 'Ana')
lease=s.recovery.acquire(sys.argv[3],'pr',True)
s.log.append(sys.argv[3],'chain.step',{'station':'rama','state':'running'})
print('acquired',flush=True)
sys.stdin.readline()
os._exit(19)
"""
        proc = subprocess.Popen([sys.executable, "-B", "-c", script, str(self.a.data), str(self.a.team), self.cid],
                                cwd=Path(__file__).resolve().parents[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(proc.stdout.readline().strip(), "acquired")
            self.assertEqual(self.b.card(self.cid)["chain"]["recovery"]["state"], "running")
            before_exit = self.b.state()["stamp"]
            self.assertTrue(self.b.state(before_exit)["unchanged"])
            with self.assertRaises(Busy):
                self.b.recovery.resume(self.cid, take=True)
        finally:
            proc.communicate("\n", timeout=15)
        self.assertEqual(proc.returncode, 19)
        refreshed = self.b.state(before_exit)
        self.assertNotEqual(refreshed["stamp"], before_exit)
        self.assertEqual(self.a.card(self.cid)["chain"]["recovery"]["state"], "interrupted")
        self.assertEqual(self.b.card(self.cid)["chain"]["recovery"]["state"], "takeover")
        with patch.object(self.b, "resume_chain") as resumed:
            self.b.recovery.resume(self.cid, take=True)
            resumed.assert_called_once_with(self.cid, "pr")
        with self.assertRaisesRegex(ValueError,"pertenece"):
            self.a.recovery.acquire(self.cid, "pr", True)

    def test_partial_review_survives_handoff_without_a_commit_or_remote(self):
        cid = self.cid
        branch = "feature/DEMO-101"
        repo = gitobs.prepare_task_tree(self.a.data, cid, self.a.me()["repos"]["lib"], branch, "develop")
        head = H.git(repo, "rev-parse", "HEAD").strip()
        self.a.recovery.acquire(cid, "pr", True).close()
        (Path(repo) / "app.py").write_text("def run():\n    return 7\n", encoding="utf-8")
        (Path(repo) / "otra.txt").write_text("descartar\n", encoding="utf-8")
        reviews = self.a.chain.reviews
        reviews.capture(cid, repo, head)
        initial = reviews.view(cid)
        picked = next(f for f in initial["files"] if f["path"]=="app.py")
        reviews.decide(cid, {"action":"keep", "revision":initial["revision"], "target":picked["id"]})
        self.a.recovery.offer(cid, self.b.recovery.station)
        self.assertEqual(self.b.card(cid)["chain"]["recovery"]["state"], "offered")
        with self.assertRaises(ValueError):
            self.a.recovery.acquire(cid, "final", True)
        self.b.recovery.accept(cid)
        received = self.b.chain.reviews.view(cid)
        self.assertEqual(received["head"], head)
        self.assertEqual({f["path"]:f["hunks"][0]["choice"] for f in received["files"]}, {"app.py":"keep","otra.txt":""})
        discard = next(f for f in received["files"] if f["path"]=="otra.txt")
        picked = self.b.chain.reviews.decide(cid, {"action":"discard", "revision":received["revision"], "target":discard["id"]})
        self.b.chain.reviews.decide(cid, {"action":"apply", "revision":picked["revision"]})
        dest = gitobs.existing_task_tree(self.b.data, cid, self.b.me()["repos"]["lib"])
        self.b.chain.reviews.commit(cid, dest, "DEMO-101 Actualizar cálculo")
        self.assertEqual(H.git(dest, "rev-list", "--count", head+"..HEAD").strip(), "1")
        self.assertFalse((Path(dest)/"otra.txt").exists())
        self.assertEqual(H.git(repo,"rev-parse","HEAD").strip(), head)
        with self.assertRaises(ValueError):
            self.b.recovery.accept(cid)

    def test_morning_order_recovers_interrupted_card_after_restart(self):
        fixture = test_jornada.JornadaTests("test_two_repos_query_execution_and_concurrent_double_submission")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        old = fixture.s
        with patch.object(old._jornada_dispatch, "start"):
            before = jornada(old, EXAMPLE)
        cid = before["items"][0]["card"]
        old.log.append(cid, "chain.step", {"station":"rama", "state":"running", "set":{"until":"pr"}})
        fresh = Service(old.data, old.team, "Ana")
        fresh.profile = old.profile
        fresh.jira = old.jira
        with patch.object(fresh._jornada_dispatch, "start") as send:
            preview = jornada(fresh,"Consulta mi jornada")
            send.assert_not_called()
            outcome = jornada(fresh,EXAMPLE)
        self.assertEqual(next(i for i in preview["items"] if i["card"]==cid)["status"], "ready")
        self.assertEqual(next(i for i in outcome["items"] if i["card"]==cid)["status"], "started")
        calls = [c for c in send.call_args_list if c.args[0] == cid]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[-1], "pr")

    def test_measurement_distinguishes_editor_counts_and_manual_time(self):
        from relevo.core.chain import Run
        import uuid
        report = {"output": "Contexto · 2 archivos · 125 tokens de entrada contados por el editor", "ok": True, "seconds": 1.7}
        context = {"cid": self.cid, "ticket": "DEMO-101", "repo": self.a.me()["repos"]["lib"], "cfg": {}}
        for name in ("copilot-vscode", "demo"):
            engine = {"name": name, "label": name, "cfg": {}}
            with patch.object(self.a, "engine", return_value=engine), patch("relevo.core.chain.engines.run", return_value=report):
                self.a.chain._engine(context, Run(), "revisar", "Revisa el diff.")
        entry = {"key": str(uuid.uuid4()), "minutes": 2.5, "note": "Revisión del segundo archivo"}
        self.a.intervention(self.cid, entry)
        measurement = self.a.intervention(self.cid, entry)["measurement"]
        self.assertEqual([t["input_tokens"] for t in measurement["turns"]], [125, None])
        self.assertEqual([t["seconds"] for t in measurement["turns"]], [1.7, 1.7])
        self.assertEqual([i["minutes"] for i in measurement["interventions"]], [2.5])

    @unittest.skipUnless(pw.installed() and pw.channels(), "Se necesita un navegador local.")
    def test_two_browsers_handoff_a_partially_reviewed_proposal(self):
        from threading import Thread
        from playwright.sync_api import sync_playwright
        from relevo.web.server import make_server
        repo = gitobs.prepare_task_tree(self.a.data, self.cid, self.a.me()["repos"]["lib"], "feature/DEMO-101", "develop")
        head = H.git(repo, "rev-parse", "HEAD").strip()
        self.a.recovery.acquire(self.cid, "pr", True).close()
        (Path(repo) / "app.py").write_text("def run():\n    return 7\n", encoding="utf-8")
        self.a.chain.reviews.capture(self.cid, repo, head)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel=pw.channels()[0], headless=True)
            try:
                ana, bea = browser.new_page(), browser.new_page()
                for page, service in ((ana, self.a), (bea, self.b)):
                    srv = make_server(service, "127.0.0.1", 0)
                    Thread(target=srv.serve_forever, daemon=True).start()
                    self.addCleanup(srv.server_close)
                    self.addCleanup(srv.shutdown)
                    page.goto(srv.url)
                ana.get_by_role("button", name="Revisar cambios").click()
                ana.get_by_role("button", name="Conservar todo").click()
                ana.get_by_text("Conservado", exact=True).first.wait_for()
                ana.keyboard.press("Escape")
                ana.get_by_role("button", name="Entregar trabajo").click()
                ana.get_by_role("button", name="Preparar traslado").click()
                bea.get_by_role("button", name="Recibir trabajo").click()
                bea.get_by_role("button", name="Revisar cambios").click()
                bea.get_by_text("Conservado", exact=True).first.wait_for()
            finally:
                browser.close()
