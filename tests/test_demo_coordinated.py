import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from relevo import demo
from relevo.core.service import Service
from tests.helpers import demo_team


class CoordinatedDemoTest(unittest.TestCase):
    def test_fresh_proposal_and_both_engine_edits(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, onerror=demo._writable_then_retry)
        info, forge = demo_team(root)
        self.addCleanup(forge.server_close)
        self.addCleanup(forge.shutdown)
        bea = Service(info["bea"], info["team"], "Bea")
        cid = info["coordinated_card"]
        card = bea.card(cid)
        self.assertEqual(card["effective"]["ticket"], demo.COORD_TICKET)
        plan = card["dependency_plan"]
        self.assertEqual(plan["parent_card"], cid)
        self.assertEqual([s["repo"] for s in plan["steps"]], ["demo-utils", "demo-procesador"])
        for step, prepared in zip(plan["steps"], [demo.PLAN_UTILS, demo.PLAN_PROC]):
            repo = step["repo"]
            child_title = f"{demo.COORD_TICKET} · {repo} · {demo.COORD_TITLE}"
            self.assertFalse(any(c["effective"]["title"] == child_title for c in bea.state()["cards"]))
            scratch = root / ("check-" + repo)
            for name, content in prepared[child_title]["trabajo"][0]["files"].items():
                target = scratch / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            suite = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                                   cwd=scratch, capture_output=True, text=True)
            self.assertEqual(suite.returncode, 0, suite.stderr)
            self.assertIn("Ran 1 test", suite.stderr)
