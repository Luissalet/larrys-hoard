import tempfile
import unittest
from unittest.mock import patch

from relevo.connectors._http import ConnectorError
from relevo.connectors.jira import BrowserJira
from relevo.core import connect
from relevo.core.service import Service


class BrowserJiraTest(unittest.TestCase):
    def test_select_verify_read_and_remove(self):
        with tempfile.TemporaryDirectory() as folder:
            service = Service(folder, author="Demo")
            service.profile.data["jira"].update(url="https://jira.example.test", project="TEST")
            def resource(data, url):
                if url.endswith("/myself"):
                    return {"displayName": "Demo"}
                if url.endswith("/project/TEST"):
                    return {"key":"TEST"}
                if "/search?" in url:
                    return {"total": 0, "issues":[]}
                self.fail("unexpected resource")
            with patch("relevo.browser.pw.read_jira_json", side_effect=resource):
                self.assertIsNone(service.jira())
                self.assertTrue(connect.select_jira_browser(service, True)["ok"])
                self.assertTrue(connect.test(service, "jira")["ok"])
                self.assertEqual(service.jira().mine("Demo", "TEST"), [])
                with self.assertRaises(ConnectorError):
                    service.jira().create("TEST", "Prueba")
                service.profile.data["jira"]["url"] = "https://other.example.test"
                self.assertIsNone(service.jira())
                self.assertTrue(connect.select_jira_browser(service, False)["ok"])
                self.assertNotIn("jira_browser_url", service._read_me())

    def test_failed_identity_or_project_does_not_link(self):
        with tempfile.TemporaryDirectory() as folder:
            service = Service(folder, author="Demo")
            service.profile.data["jira"].update(url="https://jira.example.test", project="TEST")
            for replies in ([{}], [{"displayName":"Demo"}, {"key":"OTHER"}]):
                with patch("relevo.browser.pw.read_jira_json", side_effect=replies):
                    self.assertFalse(connect.select_jira_browser(service, True)["ok"])
                    self.assertIsNone(service.jira())

    def test_unsupported_resources_do_not_reach_browser(self):
        with patch("relevo.browser.pw.read_jira_json") as read:
            jira = BrowserJira("https://jira.example.test","unused")
            for method, path in [("POST","/issue"),("GET","//elsewhere.test"),("GET","/../../admin")]:
                with self.assertRaises(ConnectorError):
                    jira._api(method, path)
            read.assert_not_called()
