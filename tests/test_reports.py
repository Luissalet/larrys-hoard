import json, unittest
from relevo.core import findings as F
from relevo.core import reports
from tests import helpers as H


class ReportsTest(unittest.TestCase):
    def test_inspect_sarif(self):
        doc = json.loads(H.sarif(("PY900", "error", "Deserialización insegura", "app.py", 3)))
        self.assertEqual(reports.inspect_sarif(doc), [
            {"rule": "PY900", "level": "high", "path": "app.py", "message": "Deserialización insegura", "line": 3}])
        self.assertEqual(reports.inspect_sarif({"runs": [{}]}), [])

    def test_same_problem_on_another_line_is_not_new(self):
        base = reports.parse(json.loads(H.sarif(("R1", "error", "x = eval(y)", "a.py", 10))))
        head = reports.parse(json.loads(H.sarif(("R1", "error", "x = eval(y)", "a.py", 42), ("R2", "error", "os.system(z)", "a.py", 50))))
        cmp = F.compare(head, base)
        self.assertEqual([f["rule"] for f in cmp["new"]], ["R2"])
        self.assertTrue(F.gate(cmp["new"], ["high"])["blocked"])

    def test_dependency_reports(self):
        npm = {"auditReportVersion": 2, "vulnerabilities": {"parser-demo": {"severity": "high", "range": "<1.5.0",
               "via": [{"source": 14, "title": "Lectura fuera de límites"}], "fixAvailable": {"name": "parser-demo", "version": "1.5.0"}}}}
        f = reports.parse(npm)[0]
        self.assertEqual((f["severity"], f["package"], f["fix"]), ("high", "parser-demo <1.5.0", "Actualizar a parser-demo@1.5.0"))
        pip = {"dependencies": [{"name": "parser-demo", "version": "1.4", "vulns": [{"id": "DEMO-2026-1", "fix_versions": ["1.5"], "description": "x"}]}]}
        self.assertEqual(reports.parse(pip)[0]["fix"], "Actualizar a 1.5")

    def test_placeholders_are_not_secrets(self):
        lines = [("a.py", 1, "password = 'changeme-please'"), ("a.py", 2, "api_key = \"A9f3kLm2Qx7Zp0Tt\""), ("a.py", 3, "key = AKIAABCDEFGHIJKLMNOP")]
        self.assertEqual([f["line"] for f in F.scan_added_lines(lines)], [2, 3])


if __name__ == "__main__":
    unittest.main()
