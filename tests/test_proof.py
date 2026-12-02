"""A check that fails once and passes when repeated does not cost a repair round, and the pull request says what backs it."""
import json, shutil, sys, tempfile, threading, unittest
from pathlib import Path

from relevo import demo
from relevo.connectors.github import GitHub
from relevo.core import metrics
from relevo.core.service import Service
from relevo.forge import fake

FLAKY = """import pathlib, sys
mark = pathlib.Path(sys.argv[1])
if mark.exists():
    sys.exit(0)
mark.write_text("seen")
print("intermittent failure: connection reset")
sys.exit(1)
"""


class ProofTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.forge = fake.make_server(self.tmp / "forja")
        threading.Thread(target=self.forge.serve_forever, daemon=True).start()
        self.info = demo.build(self.tmp, self.forge)
        script = self.tmp / "inestable.py"
        script.write_text(FLAKY, encoding="utf-8")
        self.cmd = f'"{sys.executable}" "{script}" "{self.tmp / "marca"}"'
        profile = Path(self.info["team"]) / "perfil.json"
        data = json.loads(profile.read_text(encoding="utf-8"))
        data["chain"]["checks"] = {"*": [self.cmd] + list((data["chain"].get("checks") or {}).get("*") or [])}
        profile.write_text(json.dumps(data), encoding="utf-8")
        self.ana = Service(self.info["ana"], self.info["team"], "Ana")

    def tearDown(self):
        self.forge.shutdown(); self.forge.server_close()
        shutil.rmtree(self.tmp, onerror=demo._writable_then_retry)

    def test_flaky_check_is_noted_and_the_pull_request_carries_its_proof(self):
        ana = self.ana
        cid = ana.create({"title": "Limitar los campos del parser de utilidades", "owner": "Ana",
                          "ticket": "DEMO-17", "repo": "demo-utils", "component": "Librería"})["id"]
        ana.chain.start(cid, "pr", "")
        ana.chain.wait(cid, 240)
        v = ana.card(cid)
        self.assertEqual(v["effective"]["pr"], "#1 · demo-utils", v["chain"]["steps"][-1])
        flaky = [e for e in ana.log.all() if e["type"] == "check.flaky"]
        self.assertEqual([(e["data"]["repo"], e["data"]["cmd"]) for e in flaky], [("demo-utils", self.cmd)])
        self.assertIn("connection reset", flaky[0]["data"]["tail"])
        self.assertEqual(metrics.summary(ana, 30)["flaky"], [(f"demo-utils: {self.cmd}", 1)])
        body = GitHub(self.forge.url, "equipo/demo-utils", "Ana")._api("GET", "/pulls/1")["body"]
        self.assertIn("## Prueba de trabajo", body)
        self.assertIn("Comprobaciones locales superadas en `", body)
        self.assertIn("commit(s) sobre la base", body)
        self.assertIn("Motor de demostración", body)


if __name__ == "__main__":
    unittest.main()
