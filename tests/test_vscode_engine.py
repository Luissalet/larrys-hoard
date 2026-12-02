import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from relevo.agents import engines
from relevo.copilot import worker
from relevo.core import gitobs

ROOT=Path(__file__).resolve().parents[1]

class VscodeEngine(unittest.TestCase):
    def test_editor_to_worktree(self):
        if not shutil.which("node"):
            self.skipTest("Se necesita Node para la prueba del host")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            home=Path(tmp)
            source=home/"source"
            source.mkdir()
            subprocess.run(["git","init","-q","-b","develop",str(source)],check=True)
            (source/"totals.py").write_text("def total(items):\n    return sum(items[:-1])\n",encoding="utf-8")
            worker.git(source,"add","totals.py")
            worker.git(source,"-c","user.name=Demo","-c","user.email=demo@example.test","-c","commit.gpgsign=false","commit","-qm","First receipt")
            tree=Path(gitobs.prepare_task_tree(home,"card1",str(source),"feature/DEMO-1","develop"))
            budget_file, meter = home/"budget", home/"calls"
            env={**os.environ,"HOME":str(home),"USERPROFILE":str(home),
                 "RELEVO_TEST_BUDGET":str(budget_file),"RELEVO_TEST_METER":str(meter)}
            proc=subprocess.Popen(["node",str(ROOT/"tests"/"vscode_host.js"),str(source)],env=env,stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                self.assertEqual(proc.stdout.readline().strip(),"CONNECTED")
                self.assertTrue(worker.connected(home/".relevo"/"copilot"))
                cfg=engines.catalog({})["copilot-vscode"]
                refused=engines.run(cfg,"Ticket: DEMO-1\nStation: trabajo\nFix total.",str(tree),model="absent",env=env,timeout=20)
                self.assertFalse(refused["ok"])
                receipt=engines.run(cfg,"Ticket: DEMO-1\nStation: trabajo\nInclude every total.",str(tree),model="test-only",env=env,timeout=20)
                self.assertTrue(receipt["ok"],receipt["output"])
                self.assertIn("tokens de entrada",receipt["output"])
                self.assertIn("COMMIT: Include",receipt["output"])
                self.assertEqual((tree/"totals.py").read_text(),"def total(items):\n    return sum(items)\n")
                self.assertIn("items[:-1]",(source/"totals.py").read_text())
                review=engines.run(cfg,"Ticket: DEMO-1\nStation: revisar\nReview total.",str(tree),model="test-only",env=env,timeout=20)
                self.assertTrue(review["ok"],review["output"])
                self.assertIn("VERDICT: APPROVE",review["output"])
                calls = [int(n) for n in meter.read_text().splitlines()]
                # Both individual requests fit, but together they exceed the editor setting.
                budget_file.write_text(str(sum(calls[-2:])-1))
                stopped = engines.run(cfg,"Ticket: DEMO-1\nStation: revisar\nReview total.",str(tree),model="test-only",env=env,timeout=20)
                self.assertFalse(stopped["ok"])
                self.assertIn("Presupuesto del turno",stopped["output"])
                self.assertIn(f"{calls[-2]} tokens de entrada contados por el editor",stopped["output"])
                self.assertEqual(len(meter.read_text().splitlines()), len(calls)+1)
                # A crowded inventory shrinks before any request is sent to the model.
                for i in range(90):
                    (tree/f"irrelevant_{i:03}_fixture.py").write_text("x = 1\n")
                worker.git(tree,"add","*.py")
                budget_file.write_text("2000")
                narrowed=engines.run(cfg,"Ticket: DEMO-1\nStation: revisar\nReview totals.py.",str(tree),model="test-only",env=env,timeout=20)
                self.assertTrue(narrowed["ok"],narrowed["output"])
                self.assertRegex(narrowed["output"],r"Inventario · [1-8]?\d de 91 rutas")
            finally:
                proc.communicate("stop\n",timeout=10)
            self.assertFalse(worker.connected(home/".relevo"/"copilot"))

    def test_edit_rejected_if_any_before_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            (root/"a.py").write_text("value=0\n")
            (root/"b.py").write_text("value=1\n")
            with self.assertRaises(ValueError):
                worker.apply_edits(root,{"a.py":"value=0\n","b.py":"value=0\n"},
                                   [{"path":p,"before":"0","after":"2"} for p in ("a.py","b.py")])
            self.assertEqual((root/"a.py").read_text(),"value=0\n")
            self.assertFalse(worker.allowed("../outside.py"))
            self.assertFalse(worker.allowed(".github/workflows/test.yml"))

    def test_packaged_extension_matches_source(self):
        base=ROOT/"relevo"/"copilot"
        with ZipFile(base/"relevo-copilot.vsix") as z:
            self.assertIsNone(z.testzip())
            for name in ("package.json","extension.js","bridge.js"):
                self.assertEqual(z.read("extension/"+name),(base/"extension"/name).read_bytes())

