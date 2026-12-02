import json, shutil, sys, tempfile, unittest, uuid
from pathlib import Path

from relevo.core import connect
from relevo.core.secrets import Secrets
from relevo.core.service import Service
from tests import helpers as H


class HardeningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_tokens_never_sit_in_the_settings_file(self):
        s = Service(self.tmp / "puesto", self.tmp / "equipo", "Ana", str(H.PROFILE))
        s.set_me({"planning": "x.xlsx", "tokens": {"jira": "secreto-jira", "forge": "secreto-forja", "otra": "no"}})
        settings = (self.tmp / "puesto" / "me.json").read_text(encoding="utf-8")
        self.assertNotIn("secreto", settings)
        self.assertEqual(s._tokens()["jira"], "secreto-jira")
        self.assertEqual(s.me()["has_tokens"], {"jira": True, "forge": True})
        self.assertNotIn("secreto", json.dumps(s.me()) + json.dumps(connect.overview(s)))
        s.set_me({"forget_tokens": ["jira"]})
        self.assertEqual(s.me()["has_tokens"], {"forge": True})

    def test_tokens_left_by_an_older_version_move_out_of_the_settings_file(self):
        data = self.tmp / "puesto"; data.mkdir()
        (data / "me.json").write_text(json.dumps({"name": "Ana", "planning": "p.xlsx", "tokens": {"forge": "viejo-token"}}), encoding="utf-8")
        s = Service(data, self.tmp / "equipo", "Ana", str(H.PROFILE))
        self.assertEqual(s._tokens()["forge"], "viejo-token")
        after = json.loads((data / "me.json").read_text(encoding="utf-8"))
        self.assertNotIn("tokens", after); self.assertEqual(after["planning"], "p.xlsx")

    @unittest.skipUnless(sys.platform == "win32", "the credential vault only exists on Windows")
    def test_windows_vault_round_trip(self):
        vault = Secrets(self.tmp / ("prueba-" + uuid.uuid4().hex), backend="vault")
        try:
            self.assertEqual(vault.get("forge"), "")
            vault.set("forge", "tökén-de-prueba-123")
            self.assertEqual(vault.get("forge"), "tökén-de-prueba-123")
            self.assertEqual(vault.all(("jira", "forge")), {"forge": "tökén-de-prueba-123"})
            self.assertFalse((vault.dir / "credenciales.json").exists())
        finally:
            vault.delete("forge")
        self.assertEqual(vault.get("forge"), "")

    def test_the_team_decides_which_engines_may_run(self):
        profile = json.loads(H.PROFILE.read_text(encoding="utf-8"))
        profile.setdefault("chain", {}).update({"engine": "demo", "engines_allowed": ["demo"]})
        team = self.tmp / "equipo"; team.mkdir()
        (team / "perfil.json").write_text(json.dumps(profile), encoding="utf-8")
        s = Service(self.tmp / "puesto", team, "Ana")
        self.assertEqual([e["name"] for e in s.engine_list()], ["demo"])
        with self.assertRaises(ValueError):
            s.set_me({"engine": "claude"})
        # a choice saved before the team restricted engines does not get through either
        me = json.loads((self.tmp / "puesto" / "me.json").read_text(encoding="utf-8")) if (self.tmp / "puesto" / "me.json").exists() else {}
        (self.tmp / "puesto" / "me.json").write_text(json.dumps({**me, "engine": "claude"}), encoding="utf-8")
        self.assertEqual(s.engine()["name"], "demo")

    def test_a_strict_jira_is_noticed_before_the_first_ticket_and_satisfied_from_the_profile(self):
        info, forge = H.demo_team(self.tmp / "demo")
        try:
            forge.forge.state["required_fields"] = {"customfield_77": "Equipo"}
            s = Service(info["ana"], info["team"], "Ana")
            out = connect.test(s, "jira")
            self.assertFalse(out["ok"]); self.assertIn("Equipo (customfield_77)", out["detail"])
            jira, cfg = s.jira(), s.profile["jira"]
            with self.assertRaises(Exception) as ctx:
                jira.create(cfg["project"], "Historia", "", "Story", "Ana")
            self.assertIn("customfield_77: Equipo is required", str(ctx.exception))
            # the team adds the field to its profile: the check passes and the ticket is created with it
            profile = json.loads((Path(info["team"]) / "perfil.json").read_text(encoding="utf-8"))
            profile["jira"]["create_fields"] = {"customfield_77": "Plataforma"}
            (Path(info["team"]) / "perfil.json").write_text(json.dumps(profile), encoding="utf-8")
            s = Service(info["ana"], info["team"], "Ana")
            self.assertTrue(connect.test(s, "jira")["ok"])
            key = s.jira().create(cfg["project"], "Historia", "", "Story", "Ana", extra=s.profile["jira"]["create_fields"])
            self.assertTrue(key.startswith(cfg["project"] + "-"))
            text = connect.diagnostic(s)["text"]
            self.assertIn("[bien] Jira", text); self.assertNotIn(str(Path.home()), text)
        finally:
            forge.shutdown(); forge.server_close()


if __name__ == "__main__":
    unittest.main()
