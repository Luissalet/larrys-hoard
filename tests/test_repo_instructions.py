import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from relevo import demo
from relevo.core import gitobs, rules
from relevo.core.chain import Run
from relevo.core.service import Service
from tests.helpers import git, make_repo


class RepoInstructionTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="relevo reglas git "))
        self.addCleanup(shutil.rmtree, root, onerror=demo._writable_then_retry)
        self.source = make_repo(root / "source")
        self.agents = self.source / "AGENTS.md"
        self.copilot = self.source / ".github/copilot-instructions.md"
        self.copilot.parent.mkdir()
        self.agents.write_text("Use the maintained batch parser.", encoding="utf-8")
        self.copilot.write_text("Prueba también el lote vacío.", encoding="utf-8")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-qm", "Versioned conventions")
        self.base = git(self.source, "rev-parse", "HEAD").strip()
        self.s = Service(root / "desk", root / "team", "Ana")
        self.s.set_me({"repos": {"lib": str(self.source)}, "engine": "demo"})
        self.cid = self.s.create({"ticket":"DEMO-2", "title":"Actualizar parser", "owner":"Ana",
                                  "component":"Librería", "repo":"lib"})["id"]
        self.work = Path(gitobs.prepare_task_tree(self.s.data,self.cid,str(self.source),"feature/DEMO-2","develop"))

    def test_work_and_feedback_use_task_base_even_if_worktree_proposes_other_rules(self):
        self.agents.write_text("Newer develop not merged into this task.", encoding="utf-8")
        git(self.source, "commit", "-qam", "Next base")
        (self.work/"AGENTS.md").write_text("Proposed branch instructions.", encoding="utf-8")
        git(self.work, "commit", "-qam", "Proposed rules")
        correction = self.s.data / "scratch"
        correction.mkdir()
        (correction/"AGENTS.md").write_text("Scratch-only instructions.", encoding="utf-8")
        ctx = {"cid":self.cid,"ticket":"DEMO-2","rec":{"repo":"lib"},"repo":str(self.work),"cfg":{},
               "base":"develop","working_instructions":"Keep team conventions."}
        report = {"ok":True, "seconds":0.1, "output":"done"}
        with patch("relevo.core.chain.engines.run",return_value=report) as engine:
            self.s.chain._engine(ctx, Run(), "trabajo", "Original task")
            self.s.chain.correct_proposal(self.cid, correction, self.work, "Please revise")
        for call in engine.call_args_list:
            prompt = call.args[1]
            self.assertIn("maintained batch parser",prompt)
            self.assertIn("lote vacío",prompt)
            self.assertNotIn("Newer develop",prompt)
            self.assertNotIn("Proposed branch instructions",prompt)
            self.assertNotIn("Scratch-only instructions",prompt)
        turns = self.s.card(self.cid)["measurement"]["turns"]
        self.assertEqual([turn["station"] for turn in turns],["trabajo","corregir_revision"])
        for turn in turns:
            proof = turn["repo_instructions"]
            self.assertEqual(proof["commit"],self.base)
            self.assertEqual({f["path"] for f in proof["files"] if f["status"]=="incluido"},set(rules.REPO_FILES))
        evidence = json.dumps(self.s.log.all(),ensure_ascii=False)
        self.assertNotIn("maintained batch parser",evidence)
        self.assertNotIn("lote vacío",evidence)

    def test_skip_symlink_oversize_binary_and_local_rule_with_secret(self):
        target = subprocess.check_output(["git","-C",str(self.source),"hash-object","-w","--stdin"],input=b"secret-config").decode().strip()
        git(self.source, "update-index", "--cacheinfo", "120000,"+target+",AGENTS.md")
        self.copilot.write_bytes(b"A" * (rules.REPO_FILE_LIMIT + 1))
        git(self.source, "add", ".github/copilot-instructions.md")
        git(self.source, "commit", "-qm", "Non-instruction objects")
        receipt, text = rules.repository_instructions(self.source,"develop")
        self.assertFalse(text)
        self.assertEqual({f["status"] for f in receipt["files"]},{"tipo no admitido","supera 4 KiB"})
        git(self.source,"update-index","--force-remove","AGENTS.md")
        self.agents.write_bytes(b"\x00\xff\xfa")
        self.copilot.write_text("token = 'entirely-simulated-value'\n",encoding="utf-8")
        git(self.source,"add","-A")
        git(self.source,"commit","-qm","Sensitive instructions")
        receipt, text = rules.repository_instructions(self.source,"develop")
        self.assertFalse(text)
        self.assertEqual({f["status"] for f in receipt["files"]},{"sin texto UTF-8 legible","posible credencial"})
        self.assertNotIn("entirely-simulated",str(receipt))

    def test_origin_checkout_requires_available_tracking_ref(self):
        git(self.source,"remote","add","origin",str(self.s.data/"absent-bare"))
        receipt, text = rules.repository_instructions(self.work,"develop")
        self.assertFalse(text)
        self.assertEqual(receipt["status"],"base no disponible")
        git(self.source,"update-ref","refs/remotes/origin/develop",self.base)
        receipt, text = rules.repository_instructions(self.work,"develop")
        self.assertEqual(len(text),2)
        self.assertEqual((receipt["base"],receipt["commit"]),("origin/develop",self.base))
