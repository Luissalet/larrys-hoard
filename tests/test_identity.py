import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import unquote

from relevo import setup
from relevo.connectors.jira import Jira
from relevo.connectors.jira_csv import records
from relevo.core.identity import Assignments
from relevo.core.jornada import jornada
from relevo.core.service import Service
from relevo.excel.xlsx import write_simple


class AssignmentIdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aliases ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.s = Service(self.root / "local", self.root / "equipo", "Juanma")
        self.data = setup.initial(self.s)["settings"]
        self.data.update(name="Juanma", planning_aliases=["Juan María"], jira_aliases=["JM Robledo"])
        setup.save(self.s, self.data)

    def test_source_specific_exact_names_and_local_storage(self):
        ident = self.s.assignments()
        self.assertTrue(ident.in_planning("  JUAN   MARI\u0301A  "))
        for other in ["Juan", "Juan Maria", "José Juan", "JM Robledo", "Juan María Q.", ""]:
            self.assertFalse(ident.in_planning(other))
        self.assertFalse(ident.jira().matches({"owner": "Juan María"}))
        self.assertTrue(ident.jira().matches({"owner": "jm robledo"}))
        self.assertFalse(ident.is_card_owner("Juan María"))
        self.assertTrue(ident.is_card_owner("Juan María", {"owner": "Juan María"}))
        self.assertNotIn("jira_aliases", self.s.state()["me"])
        self.assertEqual(setup.initial(Service(self.s.data))["settings"]["planning_aliases"], ["Juan María"])

    def test_planning_rows_and_canonical_card_owner(self):
        book = self.root / "plan.xlsx"
        write_simple(book, "Historias", [["Título", "Responsable", "ID JIRA"],
            ["Mi historia", "Juan María", ""], ["Otra historia", "Juan", ""],
            ["Tercera", "Juan María Q.", ""], ["Sólo alias de Jira", "JM Robledo", ""]])
        self.s.set_me({"planning": str(book)})
        self.assertEqual([r["row"] for r in self.s.planning_rows()["rows"]], [2])
        card = self.s.card(self.s.planning_import([2, 3, 4, 5])["created"][0])
        self.assertEqual(card["record"]["owner"], "Juanma")
        self.assertEqual(card["planning"]["owner"], "Juan María")
        self.assertFalse(any(d["id"] == "planning-owner" for d in card["drift"]))

    def test_myself_preferred_and_custom_jql_cannot_import_other_owners(self):
        jira = Jira("https://jira.example.invalid")
        me = {"displayName": "JM Robledo", "accountId": "a-1"}
        def read(method, path, *args):
            if path == "/myself":
                return me
            self.assertIn("currentUser()", unquote(path))
            return {"total":0, "issues":[]}
        with patch.object(jira, "_api", side_effect=read):
            owner = self.s.jira_owner(jira)
            jira.mine(owner)
            jira.assigned_today(owner)
        mock = Mock(spec=Jira)
        self.s.jira = lambda: mock
        mock.current_account.return_value = me
        mock.mine.return_value = [
            {"ticket":"TST-1","title":"Mía","details":"","owner":"JM Robledo","status":"Open","assignee":{"accountId":"a-1"}},
            {"ticket":"TST-2","title":"Homónimo","details":"","owner":"JM Robledo","status":"Open","assignee":{"accountId":"a-2"}},
            {"ticket":"TST-3","title":"Cerrada","details":"","owner":"JM Robledo","status":"Done","assignee":{"accountId":"a-1"}}]
        self.s.profile.data["jira"]["jql"] = "project = TST"
        self.assertEqual(self.s.jira_pull()["seen"], 1)
        self.assertEqual([c["record"]["ticket"] for c in self.s._cards().values()], ["TST-1"])
        self.assertFalse(self.s.assignments().jira({"displayName":"Juan","accountId":"a-2"}).account)

    def test_pinned_account_and_csv_assignments(self):
        self.data["jira_id"] = "id-11"
        self.data["jira_export"] = str(self.root / "Jira.csv")
        today = date.today().isoformat()
        csv = "Issue key,Summary,Assignee,Assignee ID,Assigned on\n" + "\n".join([
            f"TST-1,A,JM Robledo,id-11,{today}", f"TST-2,B,JM Robledo,id-22,{today}",
            f"TST-3,C,Juanma,,{today}"])
        Path(self.data["jira_export"]).write_text(csv, encoding="utf-8")
        setup.save(self.s, self.data)
        owner = self.s.assignments().jira({"displayName":"JM Robledo","accountId":"id-22"})
        self.assertFalse(owner.account)
        self.assertEqual([r["ticket"] for r in records(csv) if owner.matches(r)], ["TST-1"])
        summary = jornada(self.s, "Consulta mi jornada", "today")
        self.assertEqual([r["ticket"] for r in summary["items"]], ["TST-1"])

    def test_merge_view_uses_only_forge_login(self):
        self.s.profile.data["forge"]["repos"] = {"demo":"org/demo"}
        forge = Mock()
        forge.whoami.return_value = "login-real"
        forge.list_open.return_value = [
            {"number":i, "author":who, "mergeable_state":"clean", "head":"abc", "branch":"demo"}
            for i,who in enumerate(("Juanma","JM Robledo","login-real"),1)]
        forge.reviews.return_value={"approved":[], "changes":[]}
        forge.checks.return_value={"state":"success", "detail":""}
        self.s.forge = lambda _: forge
        self.assertEqual([p["mine"] for p in self.s.merges()["prs"]], [False,False,True])


if __name__ == "__main__":
    unittest.main()
