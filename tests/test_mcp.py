import json, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

from tests import helpers as H

ROOT = Path(__file__).resolve().parent.parent


class McpTest(unittest.TestCase):
    def test_stdio_session(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            info, forge = H.demo_team(tmp / "demo")
            msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "relevo_ficha", "arguments": {"ticket": "demo-48"}}},
                    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "relevo_textos", "arguments": {"ticket": "DEMO-48", "tipo": "commit"}}},
                    {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "relevo_ficha", "arguments": {"ticket": "NOPE-1"}}}]
            p = subprocess.run([sys.executable, "-m", "relevo.mcp.server", "--data", info["ana"], "--team", info["team"], "--as", "Ana"],
                               input="\n".join(json.dumps(m) for m in msgs).encode(), capture_output=True, cwd=ROOT, timeout=60)
            out = [json.loads(l) for l in p.stdout.decode("utf-8").splitlines()]
            self.assertEqual([o["id"] for o in out], [1, 2, 3, 4, 5])
            self.assertEqual({tool["name"] for tool in out[1]["result"]["tools"]},
                             {"relevo_ficha", "relevo_mis_historias", "relevo_textos", "relevo_daily",
                              "relevo_poner_al_dia", "relevo_buscar", "relevo_documento"})
            card = out[2]["result"]["content"][0]["text"]
            self.assertIn("DEMO-48", card); self.assertIn("Incorporar staging", card)
            self.assertLess(len(card), 900)                      # short on purpose
            self.assertEqual(out[3]["result"]["content"][0]["text"], "DEMO-48 <qué cambia>")
            self.assertTrue(out[4]["result"]["isError"])
        finally:
            forge.shutdown(); forge.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
