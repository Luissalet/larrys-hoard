import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from relevo.core.service import Service
from relevo.web.server import make_server
from relevo.sync.peer import pairing, sync_once


def request(server, path, body=None, *, read="", sync=""):
    headers = {"Content-Type":"application/json", "X-Relevo-Key":read, "X-Relevo-Sync-Key":sync}
    req = Request(server.url.rstrip("/") + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urlopen(req) as res:
            data = res.read()
            return res.status, json.loads(data) if res.headers.get_content_type() == "application/json" else data.decode()
    except HTTPError as exc:
        return exc.code, json.load(exc)


class SharedRolesTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        previous_backend = os.environ.get("RELEVO_SECRETS")
        os.environ["RELEVO_SECRETS"] = "file"
        if previous_backend is None:
            self.addCleanup(os.environ.pop, "RELEVO_SECRETS", None)
        else:
            self.addCleanup(os.environ.__setitem__, "RELEVO_SECRETS", previous_backend)
        self.ana = Service(self.root/"ana",author="Ana")
        self.bea = Service(self.root/"bea",author="Bea")
        self.cid=self.ana.create({"title":"Informe compartido","owner":"Ana","repo":"demo","ticket":"DEMO-17"})["id"]
        self.public = self.start(self.ana, True)
        self.admin = self.start(self.ana)
        self.admin.public_listener=self.public

    def start(self, service, share=False, **kwargs):
        server=make_server(service,"127.0.0.1",0,share,**kwargs)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_browser_read_projection_keys_and_actions(self):
        public=self.public
        self.assertNotEqual(public.key,public.sync_key)
        self.assertEqual(request(public,"/api/state")[0],401)
        self.ana.set_me({"peer":"local-private-value","repos":{"demo":"C:/private-example"}})
        before=self.ana.log.stamp()
        with patch.object(self.ana.chain,"start") as engine, patch.object(self.ana,"pr_review") as approve:
            status, board=request(public,"/api/state",read=public.key)
            self.assertEqual((status,board["role"],board["cards"][0]["record"]["ticket"]),(200,"reader","DEMO-17"))
            for omitted in [public.sync_key, "local-private-value","C:/private-example",str(self.root)]:
                self.assertNotIn(omitted,json.dumps(board))
            for path in ("/api/say","/api/jornada","/api/me","/api/rules","/api/merges/review",
                         f"/api/cards/{self.cid}/chain","/api/sharing/sync-invite","/api/setup/save","/api/sync/events"):
                with self.subTest(path=path):
                    self.assertEqual(request(public,path,{},read=public.key)[0],403)
            for path in ("/api/me","/api/profile","/api/sharing","/api/sync/authors","/evidence/a/b.png","/setup.html"):
                self.assertEqual(request(public,path,read=public.key)[0],403)
            engine.assert_not_called();approve.assert_not_called()
        self.assertEqual(self.ana.log.stamp(),before)
        self.assertEqual(request(public,"/api/state?stamp="+board["stamp"],read=public.key)[1]["unchanged"],True)
        self.assertEqual(request(public,"/api/state",sync=public.sync_key)[0],403)
        self.assertEqual(request(public,"/api/sync/authors",sync=public.key)[0],401)
        self.assertEqual(request(public,"/api/state",read=public.sync_key)[0],401)
        self.assertIn("Sólo lectura",request(public,"/")[1])
        self.assertNotIn(public.sync_key,request(public,"/")[1])

    def test_workstation_pairing_and_sync_after_peer_restart(self):
        self.bea.create({"title":"Documento","owner":"Bea","ticket":"DEMO-18"})
        local_bea=self.start(self.bea)
        status, meta=request(self.admin,"/api/sharing")
        self.assertEqual(meta["read_url"],self.public.invite)
        self.assertNotIn(self.public.sync_key,str(meta))
        self.assertEqual(request(local_bea,"/api/sharing/connect",{"invitation":self.public.invite})[0],400)
        status, secret=request(self.admin,"/api/sharing/sync-invite",{})
        self.assertEqual((status,secret["invitation"]),(200,self.public.sync_invite))
        status, linked=request(local_bea,"/api/sharing/connect",{"invitation":secret["invitation"]})
        self.assertEqual(status,200,linked)
        self.addCleanup(local_bea.disconnect_peer)
        end=time.monotonic()+5
        while time.monotonic()<end and not self.bea.peer_status.get("ok"):
            time.sleep(.05)
        self.assertEqual({c["record"]["ticket"] for c in self.ana._cards().values()},{"DEMO-17","DEMO-18"})
        self.assertEqual({c["record"]["ticket"] for c in self.bea._cards().values()},{"DEMO-17","DEMO-18"})
        self.assertNotIn(self.public.sync_key,str(request(local_bea,"/api/sharing")[1]))
        self.assertEqual(self.bea.secrets.get("peer_pairing"),self.public.sync_invite)
        self.assertEqual(request(local_bea,"/api/sharing/disconnect",{})[0],200)
        self.assertEqual(self.bea.secrets.get("peer_pairing"),"")
        self.assertEqual(request(self.public,"/api/merges/review",{},sync=self.public.sync_key)[0],403)

    def test_persistent_host_credentials_and_pair_format(self):
        one=self.start(self.ana,True,persist_invites=True)
        two=self.start(self.ana,True,persist_invites=True)
        self.assertEqual((one.key,one.sync_key),(two.key,two.sync_key))
        self.assertNotEqual(one.key,one.sync_key)
        self.assertEqual(pairing(one.sync_invite),(one.url.rstrip("/"),one.sync_key))
        with self.assertRaises(ValueError):
            pairing(one.invite)
        with self.assertRaises(HTTPError):
            sync_once(self.bea,one.url,one.key)
