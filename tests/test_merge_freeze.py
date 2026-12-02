import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from relevo.browser import pw
from relevo.core import operation_recovery as operations, rules
from relevo.core.chain import Run, Wait
from relevo.core.service import Service
from relevo.web.server import make_server
from tests.test_rules import scope, update


class MergeFreezeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.a = Service(root / "ana", root / "team", "Ana")
        self.b = Service(root / "bea", root / "team", "Bea")
        for service in (self.a, self.b):
            service.set_me({"repos":{"lib": str(root), "other":str(root)}})
        self.active = {"start":"2020-01-01T00:00:00Z","end":"2100-01-01T00:00:00Z"}

    def test_exclusive_end_offsets_and_union_of_team_and_repo(self):
        update(self.a,scope(self.a),merge_freeze={"start":"2026-11-20T12:00+01:00","end":"2026-11-20T12:00Z"})
        update(self.b,scope(self.b,"repo:lib"),merge_freeze={"start":"2026-11-20T12:00Z","end":"2026-11-20T13:00Z"})
        self.assertEqual(scope(self.b)["values"]["merge_freeze"]["start"],"2026-11-20T11:00:00Z")
        at = lambda h: datetime(2026,11,20,h,tzinfo=timezone.utc)
        self.assertIsNone(rules.frozen_until(self.a,"lib",at(10)))
        self.assertEqual(rules.frozen_until(self.a,"lib",at(11)), "2026-11-20T13:00:00Z")
        self.assertEqual(rules.frozen_until(self.a,"other",at(11)), "2026-11-20T12:00:00Z")
        self.assertIsNone(rules.frozen_until(self.a,"other",at(12)))
        self.assertEqual(rules.frozen_until(self.b,"lib",at(12)), "2026-11-20T13:00:00Z")
        self.assertIsNone(rules.frozen_until(self.b,"lib",at(13)))

    def test_older_profile_events_and_clients_preserve_new_window(self):
        old = {k:v for k,v in scope(self.a)["values"].items() if k != "merge_freeze"}
        self.a.log.append("",rules.EVENT,{"scope":"team","changes":{"max_fix":4},"previous":{"max_fix":None}})
        previous = scope(self.b)
        self.assertIsNone(previous["values"]["merge_freeze"])
        update(self.a,scope(self.a),merge_freeze=self.active)
        rules.save(self.b,{"scope":"team","revision":previous["revision"],"values":{**old,"max_fix":4,"approvals":2}})
        self.assertEqual(scope(self.b)["values"]["merge_freeze"],self.active)
        for window in ({"start":"2026-11-20T10:00","end":"2030-01-01T00:00Z"},
                       {"start":"2026-11-20T10:00Z","end":"2026-11-20T10:00Z"}):
            with self.assertRaises(ValueError):
                update(self.b,scope(self.b),merge_freeze=window)

    def context(self, hop=0):
        cid = self.a.create({"title":"Entrega", "repo":"lib", "ticket":"DEMO-1","owner":"Ana"})["id"]
        sha, branch, base = "a"*40, ("develop" if hop else "feature/DEMO-1"), ("main" if hop else "develop")
        forge = Mock(repo="org/lib",api="http://localhost/demo")
        pr = {"number":12,"head":branch,"base":base,"ci_sha":sha}
        live = dict(pr,head=sha,branch=branch,state="open",mergeable_state="clean",head_repo=forge.repo,base_repo=forge.repo)
        forge.get.return_value = live
        forge.reviews.return_value = {"changes":[],"approved":["Ana"]}
        forge.checks.return_value = {"state":"success"}
        ctx = {"cid":cid, "rec":{"repo":"lib"},"repo":"","ticket":"DEMO-1","branch":branch,"cfg":{},
               "forge":forge,"chain":{"hop":hop, "prs":{str(hop):pr}}}
        return ctx, forge, live

    def test_policy_saved_by_other_workstation_during_checks_stops_promotion(self):
        ctx, forge, _ = self.context(hop=1)
        def checks(sha):
            update(self.b,scope(self.b,"repo:lib"),merge_freeze=self.active)
            return {"state":"success"}
        forge.checks.side_effect = checks
        with self.assertRaisesRegex(Wait,"2100-01-01 00:00:00 UTC"):
            self.a.chain._fusionar(ctx,Run(),False)
        forge.merge.assert_not_called()
        self.assertFalse(self.a._card(ctx["cid"])["chain"].get("pending_operation"))

    def test_clock_crosses_start_after_receipt_then_reconciliation_accepts_existing_merge(self):
        ctx, forge, live = self.context()
        with patch.object(rules,"frozen_until",side_effect=[None,None,self.active["end"]]):
            with self.assertRaises(Wait):
                self.a.chain._fusionar(ctx,Run(),False)
        forge.merge.assert_not_called()
        self.assertIsNone(self.a._card(ctx["cid"])["chain"]["pending_operation"])
        update(self.b,scope(self.b),merge_freeze=self.active)
        receipt = operations.begin(self.a.chain,ctx,"fusionar",sha=live["head"],head=live["branch"],base=live["base"],number=12)
        with self.assertRaisesRegex(Wait,"Fusiones congeladas"):
            operations.reconcile(self.a.chain,ctx,receipt)
        live.update(state="merged",merge_sha="b"*40)
        _, result = operations.reconcile(self.a.chain,ctx,receipt)
        self.assertEqual(result["receipt"]["merge_sha"],"b"*40)
        self.assertEqual(self.a.chain._fusionar(ctx,Run(),False)[1]["set"]["hop"],1)
        forge.merge.assert_not_called()

    @unittest.skipUnless(pw.installed() and pw.channels(),"Se necesita un navegador local.")
    def test_browser_saves_utc_window_and_shows_timezone(self):
        from playwright.sync_api import sync_playwright
        server = make_server(self.a,"127.0.0.1",0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel=pw.channels()[0],headless=True)
            try:
                page = browser.new_page(timezone_id="Europe/Madrid")
                page.goto(server.url)
                page.get_by_role("button",name="Reglas del equipo").click()
                page.get_by_text("Europe/Madrid",exact=False).wait_for()
                page.get_by_label("Inicio (UTC)").fill("2026-11-20T11:00")
                page.get_by_label("Fin (UTC)").fill("2026-11-20T12:00")
                page.get_by_role("button",name="Guardar reglas").click()
                page.get_by_text("Reglas guardadas para el equipo.").wait_for()
                self.assertEqual(scope(self.b)["values"]["merge_freeze"]["start"],"2026-11-20T11:00:00Z")
                page.get_by_role("button",name="Quitar ventana de este ámbito").click()
                with page.expect_response(lambda r: r.url.endswith("/api/rules") and r.request.method=="POST"):
                    page.get_by_role("button",name="Guardar reglas").click()
                self.assertIsNone(scope(self.a)["values"]["merge_freeze"])
            finally:
                browser.close()
