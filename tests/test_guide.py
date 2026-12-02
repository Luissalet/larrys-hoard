import shutil, tempfile, unittest
from pathlib import Path

from relevo.core import guide
from relevo.core.search import search
from relevo.core.service import Service
from tests import helpers as H


class GuideTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.s = Service(self.tmp / "puesto", self.tmp / "equipo", "Ana", str(H.PROFILE))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def kinds(self, q):
        return [(h["kind"], h["id"]) for h in search(self.s, q)["items"]]

    def test_a_setting_is_found_by_the_words_people_use_and_says_where_it_opens(self):
        hits = {h["id"]: h for h in search(self.s, "token jira")["items"]}
        self.assertEqual(hits["station:tk_jira"]["open"], {"where": "station", "field": "tk_jira"})
        self.assertEqual(hits["connect:jira"]["open"], {"where": "connect", "section": "jira"})
        self.assertIn(("setting", "connect:browser"), self.kinds("playwright"))
        self.assertIn(("setting", "profile:chain.engines_allowed"), self.kinds("solo copilot"))
        self.assertIn(("setting", "profile:jira.create_fields"), self.kinds("campos obligatorios"))
        gates = next(h for h in search(self.s, "paradas")["items"] if h["id"] == "profile:chain.gates")
        self.assertEqual(gates["open"], {"where": "rules"}); self.assertIn("Ahora: fusionar", gates["detail"])
        self.assertIn(("setting", "connect:diag"), self.kinds("no funciona"))

    def test_profile_value_is_shown_with_the_file_where_it_changes(self):
        v = guide.profile_value(self.s, "branch.pattern")
        self.assertEqual(v["value"], self.s.profile["branch"]["pattern"])
        with self.assertRaises(ValueError):
            guide.profile_value(self.s, "no.existe")

    def test_documentation_is_searchable_by_section_and_readable(self):
        ids = [i for k, i in self.kinds("carpeta compartida") if k == "doc"]
        self.assertTrue(any(i.startswith("README.md#") for i in ids), ids)
        part = guide.section(next(i for i in ids if i.startswith("README.md#")))
        self.assertIn("carpeta", part["markdown"].lower())
        self.assertGreater(len(part["siblings"]), 3)
        files = {s["file"] for s in guide.sections()}
        self.assertLessEqual({"README.md", "PRIMEROS-PASOS.md", "CONTRATO.md"}, files)
        self.assertEqual(len({s["id"] for s in guide.sections()}), len(guide.sections()))   # ids are unique
        with self.assertRaises(ValueError):
            guide.section("../../secreto#x")

    def test_a_story_still_comes_before_documentation(self):
        self.s.create({"title": "Revisar la carpeta compartida del equipo", "owner": "Ana", "ticket": "DEMO-5", "repo": "demo-utils", "component": "Librería"})
        self.assertEqual(self.kinds("carpeta compartida")[0][0], "story")


if __name__ == "__main__":
    unittest.main()
