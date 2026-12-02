from __future__ import annotations

import concurrent.futures
import tempfile
import time
from datetime import date, timedelta
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from relevo.browser import pw
from relevo.core.jornada import EXAMPLE, jornada
from relevo.core.service import Service
from relevo.excel.xlsx import write_simple
from tests.helpers import PROFILE, make_repo


class JornadaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        self.s = Service(home / "data", author="Ana", profile_path=PROFILE)
        book = home / "plan.xlsx"
        today = date.today().isoformat()
        write_simple(book, "Historias", [
            ["Título", "Descripción", "Responsable", "ID JIRA", "Fecha de asignación"],
            ["Mejorar el informe", "Cambio para lib-uno", "Ana", "", today],
            ["Añadir indicador", "Cambio para fn-dos", "Ana", "", today],
            ["Revisar salida", "lib-uno y fn-dos", "Ana", "", today],
            ["Cambiar nombre", "Cambio para lib-uno", "Bea", "DEMO-80", today]])
        self.s.set_me({"planning": str(book), "repos": {
            "lib-uno": str(make_repo(home / "lib-uno")),
            "fn-dos": str(make_repo(home / "fn-dos", integration="staging"))}})
        self.s.profile.data["planning"]["columns"]["assigned_on"] = "Fecha de asignación"
        self.s.profile.data["repositories"] = {
            "lib-uno": {"component": "Librería"}, "fn-dos": {"component": "Tarea"}}
        self.s.profile.data["jira"]["project"] = "DEMO"
        self.jira = Mock()
        self.jira.same_title.return_value = []
        self.jira.mine.return_value = [
            {"title": "Mejorar el informe", "details": "", "owner": "Ana", "ticket": "DEMO-13"}]
        self.jira.get.side_effect = lambda key: {"title": "Mejorar el informe" if key == "DEMO-13" else "Añadir indicador", "owner": "Ana", "status": "Open"}
        self.jira.same_title.return_value = []
        self.jira.create.return_value = "DEMO-14"
        self.jira.assigned_today.return_value = list(self.jira.mine.return_value)
        self.s.jira = lambda: self.jira

    def test_two_repos_query_execution_and_concurrent_double_submission(self):
        before = self.s.log.all()
        preview = jornada(self.s, "¿Qué me han encargado hoy?")
        self.assertEqual(self.s.log.all(), before)
        self.assertEqual([i["status"] for i in preview["items"]], ["ready", "ready", "omitted"])
        self.assertEqual(preview["items"][1]["route"]["integration"], "staging")
        start = self.s.chain.start
        def through_branch(cid, until, review_changes):
            self.assertTrue(review_changes)
            self.assertEqual(until, "pr")
            # Exercise the real ticket and branch stations in local repositories; stop before a model call.
            for _ in range(2):
                start(cid, "paso")
                self.s.chain.wait(cid)
                if any(step["station"] == "rama" and step["state"] == "ok" for step in self.s.card(cid)["chain"]["steps"]):
                    break
        with patch.object(self.s.chain, "start", side_effect=through_branch) as dispatched:
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                replies = list(pool.map(lambda _: jornada(self.s, EXAMPLE), range(2)))
            limit = time.monotonic() + 30
            while self.s._jornada_dispatch.pending and time.monotonic() < limit:
                time.sleep(.05)
            self.assertFalse(self.s._jornada_dispatch.pending)
        states = sorted(tuple(i["status"] for i in r["items"]) for r in replies)
        self.assertEqual(states, [("existing", "existing", "omitted"), ("started", "started", "omitted")])
        self.assertEqual(dispatched.call_count, 2)
        self.assertEqual(self.jira.create.call_count, 1, [(c["chain"]["steps"], c["history"][-1]) for c in self.s.state()["cards"]])
        self.assertEqual([r["ticket"] for r in self.s.planning_rows()["rows"]], ["DEMO-13", "DEMO-14", ""])
        cards = [self.s.card(c)["effective"] for c in self.s._cards()]
        self.assertEqual({(c["ticket"], c["repo"]) for c in cards}, {("DEMO-13", "lib-uno"), ("DEMO-14", "fn-dos")})
        from relevo.core.gitobs import branch_exists
        for c in cards:
            self.assertTrue(branch_exists(self.s.me()["repos"][c["repo"]], "feature/" + c["ticket"]))

    def test_ambiguous_tickets_and_finished_card_do_not_start(self):
        self.jira.mine.return_value.append(dict(self.jira.mine.return_value[0], ticket="DEMO-42"))
        self.s.create({"title": "Añadir indicador", "owner": "Ana", "repo": "fn-dos", "component": "Tarea",
                       "ticket": "DEMO-44", "pr": "PR 2"})
        with patch.object(self.s.chain, "start") as start:
            result = jornada(self.s, EXAMPLE)
            start.assert_not_called()
        self.assertTrue(all(i["status"] == "omitted" for i in result["items"]))
        with self.assertRaises(ValueError):
            jornada(self.s, "No crees ramas, sólo explícame qué harías")

    def test_select_one_from_preview_ignores_unselected_and_new_assignment(self):
        initial = self.s.log.all()
        preview = jornada(self.s, "Consulta mi jornada")
        first, second, blocked = preview["items"]
        self.assertEqual(second["first_pr_base"], "staging")
        self.assertNotIn("selection_key", blocked)
        self.assertEqual(self.s.log.all(), initial)
        new = {"title":"Un cuarto encargo", "details":"lib-uno", "ticket":"DEMO-89", "owner":"Ana"}
        self.jira.mine.return_value.append(new)
        self.jira.assigned_today.return_value.append(new)
        with patch.object(self.s._jornada_dispatch, "start") as started:
            result = jornada(self.s, "Consulta mi jornada", selected=[second["selection_key"]])
        self.assertEqual([(i["title"], i["status"]) for i in result["items"]], [(second["title"], "started")])
        self.assertEqual(started.call_count, 1)
        self.assertEqual([c["record"]["title"] for c in self.s._cards().values()], [second["title"]])

    def test_selected_batch_rejects_changed_owner_or_destination_before_any_write(self):
        from relevo.core.jornada import SelectionChanged
        preview = jornada(self.s, "Consulta mi jornada")
        keys = [i["selection_key"] for i in preview["items"] if "selection_key" in i]
        before = self.s.log.all()
        book = Path(self.s.me()["planning"])
        original_book = book.read_bytes()
        with patch.object(self.s._jornada_dispatch, "start") as started:
            self.s.profile.data["components"]["Tarea"]["first_pr_base"] = "develop"
            with self.assertRaises(SelectionChanged):
                jornada(self.s, "Consulta mi jornada", selected=keys)
            self.s.profile.data["components"]["Tarea"]["first_pr_base"] = "@integration"
            write_simple(book, "Historias", [
                ["Título", "Descripción", "Responsable", "ID JIRA", "Fecha de asignación"],
                ["Mejorar el informe", "Cambio para lib-uno", "Ana", "", date.today().isoformat()],
                ["Añadir indicador", "Cambio para fn-dos", "Bea", "", date.today().isoformat()]])
            updated_book = book.read_bytes()
            self.assertNotEqual(original_book, updated_book)
            with self.assertRaises(SelectionChanged):
                jornada(self.s, "Consulta mi jornada", selected=keys)
            with self.assertRaises(ValueError):
                jornada(self.s, EXAMPLE, selected=[])
            started.assert_not_called()
        self.assertEqual(self.s.log.all(), before)
        self.assertEqual(book.read_bytes(), updated_book)
        self.jira.create.assert_not_called()

    @unittest.skipUnless(pw.installed() and pw.channels(), "Requiere un navegador local.")
    def test_browser_rechecks_selection_then_starts_only_one_assignment(self):
        import threading
        from playwright.sync_api import sync_playwright
        from relevo.web.server import make_server
        server = make_server(self.s, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with sync_playwright() as driver, patch.object(self.s._jornada_dispatch, "start") as started:
            browser = driver.chromium.launch(channel=pw.channels()[0], headless=True)
            try:
                page = browser.new_page()
                page.goto(server.url)
                page.get_by_role("button", name="Consultar mis encargos").click()
                first = page.get_by_role("checkbox", name="DEMO-13 · Mejorar el informe")
                other = page.get_by_role("checkbox", name="Añadir indicador")
                first.check()
                other.check()
                self.s.profile.data["components"]["Tarea"]["first_pr_base"] = "develop"
                page.get_by_role("button", name="Iniciar selección (2)").click()
                page.get_by_role("button", name="Actualizar consulta").click()
                other.check()
                page.get_by_role("button", name="Iniciar selección (1)").click()
                page.locator("#jornada-results").get_by_text("Enviada a la cadena", exact=False).wait_for()
                self.assertEqual(started.call_count, 1)
                self.assertEqual([c["record"]["title"] for c in self.s._cards().values()], ["Añadir indicador"])
            finally:
                browser.close()

    def test_offline_export_reconciles_owner_and_status_without_writes(self):
        export = Path(self.temp.name) / "jira.csv"
        export.write_text("Issue key;Summary;Status;Assignee\n"
                          "DEMO-13;Mejorar el informe;Open;Ana\n"
                          "DEMO-66;Añadir indicador;Done;Ana\n"
                          "DEMO-81;Encargo de otra persona;Open;Bea\n", encoding="utf-8")
        self.s.set_me({"jira_export": str(export)})
        self.s.jira = lambda: None
        before = self.s.log.all()
        rows = jornada(self.s, "Consulta mi jornada")["items"]
        self.assertEqual(self.s.log.all(), before)
        by_title = {row["title"]: row for row in rows}
        self.assertEqual(by_title["Mejorar el informe"]["ticket"], "DEMO-13")
        self.assertIn("CSV Jira", by_title["Mejorar el informe"]["sources"])
        self.assertEqual(by_title["Añadir indicador"]["status"], "omitted")
        self.assertNotIn("Encargo de otra persona", by_title)

    def test_complete_jira_pagination(self):
        from relevo.connectors.jira import Jira
        jira = Jira("http://127.0.0.1")
        jira._api = Mock(side_effect=[
            {"startAt": 0, "total": 2, "issues": [{"key": "TEST-1", "fields": {"summary": "A"}}]},
            {"startAt": 1, "total": 2, "issues": [{"key": "TEST-2", "fields": {"summary": "B"}}]}])
        self.assertEqual([i["ticket"] for i in jira.mine("Ana")], ["TEST-1", "TEST-2"])
        self.assertIn("startAt=1", jira._api.call_args.args[1])

    def test_scope_excludes_old_and_undated_assignments_and_honours_team_daily_queue(self):
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        write_simple(self.s.me()["planning"], "Historias", [
            ["Título", "Descripción", "Responsable", "ID JIRA", "Fecha de asignación"],
            ["Encargo antiguo", "lib-uno", "Ana", "DEMO-90", yesterday],
            ["Sin fecha", "lib-uno", "Ana", "", ""],
            ["Marcar hoy", "fn-dos", "Ana", "", date.today().strftime("%d/%m/%Y")],
        ])
        old = {"title": "Encargo antiguo", "details": "lib-uno", "owner": "Ana", "ticket": "DEMO-90"}
        team = {"title": "Cola acordada", "details": "lib-uno", "owner": "Ana", "ticket": "DEMO-91"}
        self.jira.mine.return_value = [old, team]
        self.jira.assigned_today.side_effect = lambda who, project, jql: [team] if jql else []
        self.s.profile.data["jira"]["daily_jql"] = "filter = 123"
        normal = jornada(self.s, "Consulta mi jornada")
        self.assertEqual({r["title"] for r in normal["items"]}, {"Marcar hoy", "Cola acordada"})
        strict = jornada(self.s, "Consulta mi jornada sólo asignadas hoy")
        self.assertEqual([r["title"] for r in strict["items"]], ["Marcar hoy"])
        self.assertEqual(strict["excluded"], 3)
        self.assertEqual(strict["scope"], "today")
        self.jira.create.assert_not_called()
