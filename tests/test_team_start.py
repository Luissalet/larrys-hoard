import concurrent.futures
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

from relevo.core.jornada import _route
from relevo.core.service import Service
from relevo.core import gitobs, team_start
from relevo.excel.xlsx import write_simple
from tests.helpers import PROFILE, commit, git, make_repo


class TeamStartTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.team = self.root / "compartida"
        self.s = Service(self.root / "privado", self.team, "Ada")
        self.peer = Service(self.root / "otro", self.team, "Leo")
        self.target = self.team / "perfil.json"

    def test_live_shared_profile_branches_routing_planning_and_privacy(self):
        checkout = make_repo(self.root / "checkout-privado", integration="qa")
        book = self.root / "planning-privado.xlsx"
        write_simple(book, "Trabajo", [
            ["Tarea", "Descripción", "Persona", "Ticket", "Asignación"],
            ["Corregir [A+] hoy", "", "Ada", "EQ-5", "2026-11-20"],
        ])
        self.s.set_me({"repos": {"conta": str(checkout)}, "planning": str(book), "tokens": {"jira": "TOKEN-PRIVADO"}})
        self.assertNotIn("folder", team_start.view(self.s))
        self.assertEqual(team_start.view(self.s)["repos"], ["conta"])
        old_stamp = self.peer.state()["stamp"]
        result = team_start.create(self.s, {
            "team": "Plataforma", "template": "servicios", "branch_prefix": "work/",
            "jira": {"url": "https://jira.example.test/app", "project": "EQ"},
            "planning": {"sheet": "Trabajo", "columns": {"title": "Tarea", "details": "Descripción",
                         "owner": "Persona", "ticket": "Ticket", "assigned_on": "Asignación"}},
            "forge": {"api": "https://github.example.test/api/v3"},
            "routes": [{"repo": "conta", "component": "Tarea", "keywords": ["[A+]", "feature.*"],
                        "slug": "org/conta"}],
        })
        self.assertTrue(result["exists"])
        self.assertEqual(self.peer.state(old_stamp)["team"], "Plataforma")
        p = self.peer.profile
        self.assertEqual(p["branch"]["base"], "develop")
        self.assertEqual(p.branch_hint({"ticket": "EQ-5"}), "work/EQ-5")
        self.assertEqual(p.ticket_url("EQ-5"), "https://jira.example.test/app/browse/EQ-5")
        self.assertEqual(p["forge"]["repos"], {"conta": "org/conta"})
        for component in ("Proceso", "Tarea"):
            rec = {"component": component, "integration": "qa"}
            self.assertEqual(p.target(rec), "qa")
            self.assertEqual(p.merge_first(rec), "qa")
            self.assertEqual(p.promotion(rec), ["qa", "develop", "main"])
        self.assertEqual(p.target({"component": "Librería"}), "develop")
        self.assertEqual(p.promotion({"component": "Librería"}), ["develop", "main"])
        item = {**self.s.planning_rows()["rows"][0], "source": "Planning"}
        self.assertEqual(item["assigned_on"], "2026-11-20")
        self.assertEqual(_route(self.s, [item])[0], {"repo": "conta", "component": "Tarea", "integration": "qa"})
        self.assertFalse(_route(self.s, [{**item, "title": "AAA y features"}])[0])
        saved = self.target.read_text(encoding="utf-8")
        for private in ("TOKEN-PRIVADO", "checkout-privado", "planning-privado", "Ada", str(self.root)):
            self.assertNotIn(private, saved)
        self.assertFalse(self.peer.me()["repos"])

    def test_atomic_double_submit_between_workstations_and_generic_template(self):
        ready = threading.Barrier(2)
        def submit(s):
            ready.wait(timeout=5)
            try:
                team_start.create(s, {"team": s.author, "template": "generic"})
            except team_start.ProfileExists:
                return None
            return s.author
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            winners = list(pool.map(submit, [self.s, self.peer]))
        self.assertEqual(winners.count(None), 1)
        saved = json.loads(self.target.read_text(encoding="utf-8"))
        self.assertIn(saved["team"], winners)
        self.peer.reload_profile()
        self.assertEqual(self.peer.profile["branch"]["base"], "main")
        self.assertEqual(self.peer.profile.target({"component": "Proyecto"}), "main")
        self.assertEqual(list(self.team.glob(".relevo-perfil-*.tmp")), [])

    def test_existing_invalid_and_explicit_profiles_are_preserved(self):
        raw = b"{bad bytes}"
        self.target.write_bytes(raw)
        with self.assertRaises(team_start.ProfileExists):
            team_start.create(self.s, {"team": "Equis"})
        self.assertEqual(raw, self.target.read_bytes())
        dedicated = self.root / "externo"
        explicit = Service(self.root / "extra", dedicated, "Ana", PROFILE)
        self.assertTrue(team_start.view(explicit)["external"])
        with self.assertRaises(team_start.ProfileExists):
            team_start.create(explicit, {"team": "Equis"})
        self.assertFalse((dedicated / "perfil.json").exists())

    def test_task_tree_merges_advertised_integration_and_rejects_deleted_head(self):
        # All Git transport in this test uses a bare directory on the local filesystem.
        source = make_repo(self.root / "source", "staging")
        origin = self.root / "equipo.git"
        subprocess.run(["git", "clone", "--bare", "-q", str(source), str(origin)], check=True)
        git(source, "remote", "add", "origin", str(origin))
        peer_repo = self.root / "colega"
        subprocess.run(["git", "clone", "-q", str(origin), str(peer_repo)], check=True)
        git(peer_repo, "checkout", "-q", "staging")
        commit(peer_repo, "Integración actual", {"integration.txt": "actual"})
        git(peer_repo, "push", "-q", "origin", "staging")
        team_start.create(self.s, {"team": "Integración", "template": "servicios"})
        self.s.set_me({"repos": {"api": str(source)}})
        def run(key):
            card = self.s.create({"title": "Cambio " + key, "owner": "Ada", "ticket": key, "repo": "api",
                                  "component": "Tarea", "integration": "staging"})
            self.s.chain._rama(self.s.chain.context(card["id"]), "test", False)
            return gitobs.existing_task_tree(self.s.data, card["id"], str(source))
        tree = run("EQ-12")
        self.assertEqual((Path(tree) / "integration.txt").read_text(), "actual")
        self.assertFalse((source / "integration.txt").exists())
        git(origin, "update-ref", "-d", "refs/heads/staging")
        self.assertTrue(gitobs.branch_exists(str(source), "staging"))
        with self.assertRaisesRegex(gitobs.GitError, "origin"):
            run("EQ-13")
        self.assertFalse(gitobs.branch_exists(str(source), "feature/EQ-13"))

    def test_invalid_input_and_checkout_paths_do_not_publish(self):
        self.s.set_me({"repos": {"conta": str(self.root)}})
        bad = [
            {"team": "X", "routes": [{"repo": str(self.root), "component": "Tarea"}]},
            {"team": "X", "routes": [{"repo": "conta", "component": "Librería", "integration": "staging"}]},
            {"team": "X", "routes": [{"repo": "conta", "component": "Servicio"}]},
            {"team": "X", "jira": {"url": "https://person:password@example.test", "project": "EQ"}},
            {"team": "X", "forge": {"api": "https://api.example.test/?token=private"}},
            {"team": "X", "planning": {"columns": {"ticket": "col:XFE"}}},
            {"team": "X", "planning": {"columns": {"ticket": "Título"}}},
            {"team": "X", "planning": {"header_row": 0}},
            {"team": "X", "template": "unknown"}, {"team": "X", "branch_prefix": "-bad/"},
            {"team": "X", "tokens": {"jira": "private"}},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValueError):
                team_start.create(self.s, data)
            self.assertFalse(self.target.exists())

