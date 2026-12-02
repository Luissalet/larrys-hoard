import unittest
from relevo.connectors.jira_csv import matches
from relevo.web.guard import check_request


class SharedModulesTest(unittest.TestCase):
    def test_jira_lookup(self):
        rows="Issue key,Summary,Status,Assignee\nDEMO-10,Readable summary,Open,Alex\n"
        self.assertEqual(matches(rows,"DEMO-10","")[0]["status"],"Open")
        self.assertEqual(matches(rows,"","Readable summary")[0]["ticket"],"DEMO-10")
        self.assertEqual(matches(rows,"DEMO-1","Readable summary"),[])

    def test_network_invitation(self):
        hosts={"127.0.0.1:8764"}
        headers={"Host":"127.0.0.1:8764","Origin":"http://127.0.0.1:8764"}
        self.assertEqual(check_request(headers,hosts,shared=True,key="demo")[0],401)
        headers["X-Relevo-Key"]="demo"
        self.assertIsNone(check_request(headers,hosts,shared=True,key="demo"))
        headers["Origin"]="http://elsewhere.invalid"
        self.assertEqual(check_request(headers,hosts)[0],403)
        self.assertEqual(check_request({"Host":"elsewhere.invalid"},hosts)[0],403)
