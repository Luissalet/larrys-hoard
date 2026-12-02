import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from relevo.core import local_templates as templates
from relevo.core.service import Service


class LocalTemplateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.s = Service(self.root / "station", self.root / "team", "Demo")
        self.form = {"label": "Ejemplo", "base": "trunk", "prefix": "task/", "integrations": ["qa"],
                     "components": [{"name": "Worker", "promotion": ["@integration", "trunk"], "merge_first": "@integration"}],
                     "planning": {"sheet": "Tareas", "header_row": 2, "columns": {"title": "col:A", "owner": "Persona", "ticket": "ID"}}}

    def test_select_edit_restore_and_keep_library_private(self):
        old = self.s.state()["profileStamp"]
        saved = templates.change(self.s, {"action": "save", "template": self.form})
        key = saved["id"]
        self.assertEqual(self.s.state()["profileStamp"], old)
        templates.change(self.s, {"action": "activate", "id": key, "rev": 1})
        self.assertNotEqual(self.s.state()["profileStamp"], old)
        self.assertEqual(self.s.profile.branch_hint({"ticket": "EX-1"}), "task/EX-1")
        self.assertEqual(self.s.profile.target({"component": "Worker", "integration": "qa"}), "qa")
        restarted = Service(self.s.data, self.s.team, "Demo")
        self.assertEqual(restarted.profile["planning"]["columns"]["title"], "col:A")
        self.assertEqual(templates.listing(restarted)["active"], key)
        self.assertEqual(templates.listing(Service(self.root / "other", self.s.team, "Demo"))["items"], [])
        self.assertEqual(templates.listing(Service(self.s.data, self.root / "second-team", "Demo"))["active"], "")
        self.assertFalse((self.s.team / templates.FILENAME).exists())
        self.assertFalse((self.s.team / "perfil.json").exists())
        newer = {**self.form, "prefix": "issue/"}
        change = {"action": "save", "template": newer, "id": key, "rev": 1}
        def edit(s):
            try:
                templates.change(s, change)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(edit, (self.s, restarted))), [False, True])
        self.s.reload_profile()
        self.assertEqual(self.s.profile.branch_hint({"ticket": "EX-2"}), "issue/EX-2")
        (self.s.team / "perfil.json").write_text(json.dumps({"team":"Nuevo", "branch":{"base":"release"}}))
        self.s.reload_profile()
        self.assertEqual(self.s.profile["team"], "Nuevo")
        self.assertEqual(self.s.profile["branch"]["base"], "trunk")
        templates.change(self.s, {"action":"activate", "id":""})
        self.assertEqual(self.s.profile["branch"]["base"], "release")
        self.assertEqual(len(templates.listing(self.s)["items"]), 1)

    def test_invalid_templates_are_never_saved(self):
        for updates in ({"base":"--other"}, {"components":[]}, {"integrations":[]},
                        {"planning":{"columns":{"title":"Same","owner":"Same","ticket":"ID"}}},
                        {"planning":{"columns":{"title":"Título","owner":"Persona"}}}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                templates.change(self.s, {"action":"save", "template":{**self.form, **updates}})
        self.assertEqual(templates.listing(self.s)["items"], [])
