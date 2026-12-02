import json, shutil, tempfile, threading, unittest, urllib.error, urllib.request
from pathlib import Path

from relevo import demo
from relevo.core.service import Service
from relevo.sync.peer import sync_once
from relevo.web.server import make_server
from tests import helpers as H


def call(srv, path, body=None, key=""):
    req = urllib.request.Request(srv.url.rstrip("/") + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "X-Relevo-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.shutdown(); s.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, service, share=False):
        srv = make_server(service, "127.0.0.1", 0, share)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        return srv

    def test_api_conflict_keeps_the_fresh_card(self):
        srv = self.start(Service(self.tmp / "a", self.tmp / "team", "Ana", str(H.PROFILE)))
        code, card = call(srv, "/api/cards", {"record": {"title": "Historia", "owner": "Ana", "ticket": "DEMO-1"}})
        self.assertEqual(code, 201)
        cid = card["id"]
        self.assertEqual(call(srv, f"/api/cards/{cid}", {"rev": 1, "changes": {"owner": "Bea"}})[0], 200)
        code, out = call(srv, f"/api/cards/{cid}", {"rev": 1, "changes": {"owner": "Carlos"}})
        self.assertEqual((code, out["fields"], out["card"]["record"]["owner"]), (409, ["owner"], "Bea"))
        code, out = call(srv, f"/api/cards/{cid}", {"rev": 1, "changes": {"blocker": "Sin acceso"}})
        self.assertEqual((code, out["rev"], out["flow"]["status"]), (200, 3, "Bloqueada"))
        code, v = call(srv, f"/api/cards/{cid}/plan", {})
        code, st = call(srv, "/api/state")
        self.assertEqual(call(srv, "/api/state?stamp=" + urllib.request.quote(st["stamp"]))[1], {"unchanged": True, "stamp": st["stamp"]})
        self.assertEqual(call(srv, "/api/cards", {"record": {"title": "", "owner": ""}})[0], 400)
        self.assertEqual(call(srv, "/api/cards/nope")[0], 404)
        with urllib.request.urlopen(srv.url) as r:
            self.assertIn(b"Larry's Hoard", r.read())

    def test_demo_team_over_http(self):
        info, forge = H.demo_team(self.tmp / "demo")
        self.servers.append(forge)
        srv = self.start(Service(info["ana"], info["team"], "Ana"))
        code, out = call(srv, "/api/say", {"text": "mira lo que me han encargado"})
        self.assertEqual((code, out["intent"], out["started"], len(out["stories"])), (200, "turno", 0, 3))
        self.assertFalse(any(c["record"]["ticket"] == "DEMO-17" for c in call(srv, "/api/state")[1]["cards"]))
        _, card = call(srv, "/api/cards", {"record": {"owner": "Ana", "title": "Limitar los campos del parser de utilidades",
                                                     "ticket": "DEMO-17", "repo": "demo-utils", "component": "Librería"}})
        code, v = call(srv, f"/api/cards/{card['id']}/plan", {})
        step = next(s for s in v["steps"] if s["mode"] == "live")
        code, v = call(srv, "/api/steps/" + urllib.request.quote(step["id"], safe="") + "/discard", {})
        self.assertEqual((code, next(s for s in v["steps"] if s["id"] == step["id"])["state"]), (200, "discarded"))
        code, m = call(srv, "/api/merges")
        self.assertEqual([(p["repo"], p["number"], p["author"], p["waits"]) for p in m["prs"]], [("demo-procesador", 1, "Bea", "falta 1 aprobación")])
        code, m = call(srv, "/api/merges/review", {"repo": "demo-procesador", "number": 1, "event": "APPROVE"})
        self.assertEqual(m["prs"][0]["waits"], "lista para fusionar")
        code, e = call(srv, "/api/engines")
        self.assertEqual(e["current"], "demo")
        code, c = call(srv, f"/api/cards/{card['id']}/chain", {"action": "start", "until": "paso"})
        self.assertEqual(code, 200)
        srv.service.chain.wait(card["id"], 60)
        self.assertEqual(call(srv, f"/api/cards/{card['id']}/chain")[1]["card"]["effective"]["branch"], "feature/DEMO-17")
        self.assertNotIn("tokens", call(srv, "/api/me")[1])

    def test_two_teams_folders_meet_over_http(self):
        ana = Service(self.tmp / "a", self.tmp / "team-a", "Ana", str(H.PROFILE))
        bea = Service(self.tmp / "b", self.tmp / "team-b", "Bea", str(H.PROFILE))
        host = self.start(ana, share=True)
        self.assertEqual(call(host, "/api/state")[0], 401)                    # no invitation, no data
        card = ana.create({"title": "Historia compartida", "owner": "Ana", "ticket": "DEMO-2"})
        bea.create({"title": "Otra", "owner": "Bea", "ticket": "DEMO-3"})
        res = sync_once(bea, host.url, host.sync_key)
        self.assertEqual((res["pulled"], res["pushed"]), (1, 1))
        self.assertEqual({c["record"]["ticket"] for c in call(host, "/api/state", key=host.key)[1]["cards"]}, {"DEMO-2", "DEMO-3"})
        bea.save(card["id"], 1, changes={"blocker": "Falta revisor"})
        sync_once(bea, host.url, host.sync_key)
        self.assertEqual(ana.card(card["id"])["record"]["blocker"], "Falta revisor")
        self.assertEqual(sync_once(bea, host.url, host.sync_key), {"pulled": 0, "pushed": 0})


if __name__ == "__main__":
    unittest.main()
