import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from relevo import setup
from relevo.core.service import Service
from relevo.excel import xlsx
from relevo.setup_package import build_zip


class SetupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="puesto con espacios ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.service = Service(self.base / "puesto")

    def test_local_diagnostic_and_save(self):
        s = self.service
        data = setup.initial(s)["settings"]
        data.update(name="Nombre en el planning", team=str(self.base / "Compartido"))
        Path(data["team"]).mkdir()
        csv = self.base / "Jira de prueba.csv"
        csv.write_text("Issue key,Summary\nTEST-11,Ejemplo\n", encoding="utf-8-sig")
        data["jira_export"] = str(csv)
        s.me_path.write_text('{"tokens":{"jira":"synthetic"},"extra":7}', encoding="utf-8")
        before = s.me_path.read_bytes()
        with patch("socket.socket.connect", side_effect=AssertionError("diagnosis opened a socket")):
            result = setup.diagnose(s, data)
        self.assertEqual(s.me_path.read_bytes(), before)
        self.assertTrue(any(c["label"] == "CSV de Jira" and c["state"] == "ok" for c in result["checks"]))
        self.assertTrue(setup.save(s, data)["restart"])
        settings = json.loads(s.me_path.read_text(encoding="utf-8"))
        self.assertEqual(settings["extra"], 7)
        self.assertEqual(settings["tokens"], {"jira": "synthetic"})
        self.assertTrue(settings["setup_complete"])
        self.assertEqual(Service(s.data).author, data["name"])
        self.assertEqual(Service(s.data).team, Path(data["team"]))
        self.assertNotIn("synthetic", str(setup.initial(s)))

    def test_setup_hides_identity_and_path_before_and_after_save(self):
        service = self.service
        initial = setup.initial(service)
        self.assertEqual((initial["settings"]["name"], initial["settings"]["team"]), ("", ""))
        self.assertNotIn(str(service.data), str(initial))
        folder = self.base / "carpeta elegida"
        folder.mkdir()
        setup.save(service, {**initial["settings"], "name": "Alias de prueba", "team": str(folder)})
        reopened = setup.initial(service)
        self.assertTrue(reopened["name_configured"])
        self.assertNotIn("Alias de prueba", str(reopened))
        self.assertNotIn(str(folder), str(reopened))
        setup.save(service, reopened["settings"])
        stored = service._read_me()
        self.assertEqual((stored["name"], stored["team"]), ("Alias de prueba", str(folder)))

    def test_archive_repeatable_and_excludes_workstation_data(self):
        import zipfile
        first = build_zip(self.base / "a.zip")
        second = build_zip(self.base / "b.zip")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with zipfile.ZipFile(first) as bundle:
            self.assertIn("larrys-hoard/Configurar este puesto.cmd", bundle.namelist())
            self.assertFalse(any(Path(n).name in {"me.json", "perfil.json", ".env"} for n in bundle.namelist()))

    @unittest.skipUnless(shutil.which("git"), "Git no disponible")
    def test_real_checkout_and_planning(self):
        repo = self.base / "checkout de prueba"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        book = self.base / "Planning de prueba.xlsx"
        xlsx.write_simple(book, "Historias", [["Título", "Responsable", "ID JIRA"], ["Prueba", "Eva", "TEST-12"]])
        before = book.read_bytes()
        payload = setup.initial(self.service)["settings"]
        payload.update(name="Eva", planning=str(book), repos={"checkout": str(repo)})
        result = {row["label"]: row["state"] for row in setup.diagnose(self.service, payload)["checks"]}
        self.assertEqual(result["Planning"], "ok")
        self.assertEqual(result["checkout"], "ok")
        self.assertEqual(book.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
