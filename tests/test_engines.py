import shutil, sys, tempfile, unittest
from pathlib import Path

from relevo.agents import engines

HERE = Path(__file__).resolve().parent


class EnginesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_acp_agent_edits_and_is_denied_the_push(self):
        cfg = {"kind": "acp", "argv": [sys.executable, str(HERE / "fake_acp_agent.py")]}
        lines = []
        out = engines.run(cfg, "Ticket: DEMO-1\nDo the thing.", str(self.tmp), on_line=lines.append, timeout=30)
        self.assertTrue(out["ok"])
        self.assertIn("COMMIT: Write the result", out["output"])
        self.assertEqual((self.tmp / "result.txt").read_text(), "brief had 28 chars; push=no")     # edit allowed, push refused
        self.assertTrue(any("denegado" in l for l in lines))

    def test_cli_engine_gets_the_brief_as_a_file(self):
        script = self.tmp / "agent.py"
        script.write_text("import sys,pathlib\nb=pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
                          "pathlib.Path('seen.txt').write_text(b, encoding='utf-8')\nprint('done')\nsys.exit(0 if 'señal' in b else 3)\n", encoding="utf-8")
        cfg = {"kind": "cli", "argv": [sys.executable, str(script), "{brief}"]}
        work = self.tmp / "repo"; work.mkdir()
        out = engines.run(cfg, "línea con «comillas» y\nseñal", str(work))
        self.assertEqual((out["ok"], out["output"]), (True, "done"))
        self.assertIn("«comillas»", (work / "seen.txt").read_text(encoding="utf-8"))
        self.assertFalse(engines.run(cfg, "nada", str(work))["ok"])

    def test_catalog_knows_copilot_and_reports_what_is_installed(self):
        cat = engines.catalog({"copilot": {"argv": ["copilot-que-no-existe", "-p", "{prompt}"]}, "propio": {"kind": "cli", "argv": [sys.executable, "-V"]}})
        self.assertEqual(cat["copilot-acp"]["argv"][:3], ["copilot", "--acp", "--stdio"])
        self.assertIn("--available-tools=view,glob,grep,edit,create,apply_patch",cat["copilot-acp"]["argv"])
        self.assertFalse(engines.available(cat["copilot"]))
        self.assertTrue(engines.available(cat["propio"]))
        with self.assertRaises(engines.EngineError):
            engines.run(cat["copilot"], "x", str(self.tmp))


if __name__ == "__main__":
    unittest.main()
