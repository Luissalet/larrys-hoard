import hashlib
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from relevo import demo
from relevo.forge import fake


class ForgePageTest(unittest.TestCase):
    def test_merge_exact_approved_green_commit_and_download_source(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            root = Path(directory)
            server = fake.make_server(root / "forge")
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            bare = demo.make_remote(server.forge.remotes, "demo-utils", {})
            checkout = demo.clone(bare, root / "work", "Bea")
            fake._git(checkout, "checkout", "-b", "feature/DEMO-101")
            key = f"{demo.COORD_TICKET} · demo-utils · {demo.COORD_TITLE}"
            demo.commit(checkout, "Local release", demo.PLAN_UTILS[key]["trabajo"][0]["files"])
            fake._git(checkout, "push", "origin", "HEAD")
            api = server.url + "repos/equipo/demo-utils/pulls"

            def post(url, data, user):
                return urlopen(Request(url, json.dumps(data).encode(), headers={"Authorization": "Bearer " + user})).read()

            pr = json.loads(post(api, {"title":"Versión 1.6.0", "head":"feature/DEMO-101", "base":"develop"}, "Bea"))
            page = pr["html_url"]
            sha = pr["head"]["sha"]

            def merge(head):
                return urlopen(Request(page, urlencode({"sha":head}).encode(), headers={"Origin":server.url.rstrip("/")})).read()

            self.assertIn("Pendiente", urlopen(page).read().decode())
            with self.assertRaises(HTTPError):
                merge(sha)
            post(api + "/1/reviews", {"event":"APPROVE"}, "Ana")
            end = time.monotonic() + 15
            while time.monotonic() < end and server.forge.status("equipo/demo-utils", sha)["state"] == "pending":
                time.sleep(.05)
            self.assertEqual(server.forge.status("equipo/demo-utils", sha)["state"], "success")
            with self.assertRaises(HTTPError):
                merge("0" * 40)
            html = merge(sha).decode()
            self.assertIn("Fusionada", html)
            data = urlopen(page + "/artefacto").read()
            self.assertIn(hashlib.sha256(data).hexdigest(), html)
            self.assertEqual(data.decode().splitlines(), demo.COORD_MODULE.splitlines())
