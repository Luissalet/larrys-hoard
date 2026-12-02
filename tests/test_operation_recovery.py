"""Lost acknowledgements are reproduced against a real Git bare and an HTTP forge on loopback."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from relevo.connectors.github import GitHub
from relevo.connectors.jira import Jira
from relevo.core import gitobs
from relevo.core.chain import Run
from relevo.core.service import Service
from relevo.forge.fake import make_server
from tests.helpers import git, make_repo


class LostAcknowledgement(BaseException):
    pass


class OperationRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.f = make_server(self.root / "forge", ci_command=[sys.executable, "-c", "pass"])
        threading.Thread(target=self.f.serve_forever, daemon=True).start()
        self.addCleanup(self.f.server_close)
        self.addCleanup(self.f.shutdown)
        self.source = make_repo(self.root / "code")
        git(self.source, "config", "user.name", "Ana")
        git(self.source, "config", "user.email", "ana@example.test")
        self.origin = self.f.forge.remotes / "code.git"
        subprocess.run(["git", "clone", "--bare", "-q", str(self.source), str(self.origin)], check=True)
        git(self.source, "remote", "add", "origin", str(self.origin))
        self.s = Service(self.root / "puesto", author="Ana")
        self.s.set_me({"repos": {"code": str(self.source)}, "tokens": {"forge": "Ana"}})
        self.s.profile.data.update(forge={"api": self.f.url, "repos": {"code": "org/code"}})
        self.s.profile.data["components"]["Librería"].update(release_files=[], version_file="")
        self.s.profile.data["chain"].update(approvals=0, review=False)
        (self.s.team / "perfil.json").write_text(json.dumps(self.s.profile.data), encoding="utf-8")
        self.cid = self.s.create({"title": "Corregir resultado", "owner": "Ana", "ticket": "EQ-8",
                                  "repo": "code", "component": "Librería"})["id"]
        self.chain = self.s.chain
        self.once()
        self.tree = Path(self.context()["worker"])
        (self.tree / "one.txt").write_text("cambio", encoding="utf-8")

    def context(self):
        return self.chain.context(self.cid)

    def restart(self):
        self.s = Service(self.s.data, self.s.team, self.s.author)
        self.chain = self.s.chain

    def once(self):
        self.chain._loop(self.cid, Run(), "paso", "fusionar")
        return self.s._card(self.cid)["chain"]

    def lose(self, expected):
        original = self.chain._record
        def record(cid, station, state, *a, **kw):
            if state == "ok" and station == expected:
                raise LostAcknowledgement()
            return original(cid, station, state, *a, **kw)
        with patch.object(self.chain, "_record", side_effect=record), self.assertRaises(LostAcknowledgement):
            self.once()
        pending = self.s._card(self.cid)["chain"]["pending_operation"]
        self.assertEqual(pending["station"], expected)
        return pending

    def test_lost_commit_push_pr_and_merge_receipts_with_no_duplicate_writes(self):
        self.lose("commit")
        self.restart()
        with patch.object(gitobs, "commit_all", side_effect=AssertionError("duplicate commit")):
            commit = self.once()["last_operation"]
        self.assertEqual(commit["sha"], gitobs.tip(str(self.tree)))
        self.assertEqual(commit["tree"], gitobs.tip(str(self.tree), "HEAD^{tree}"))
        self.once()  # checks
        self.lose("subir")
        self.restart()
        with patch.object(gitobs, "push_revision", side_effect=AssertionError("duplicate push")):
            self.assertEqual(self.once()["last_operation"]["sha"], commit["sha"])
        self.lose("pr")
        self.restart()
        with patch.object(GitHub, "open", side_effect=AssertionError("duplicate PR")):
            recorded = self.once()
        self.assertEqual(recorded["prs"]["0"]["number"], 1)
        self.assertEqual(len(self.f.forge.state["prs"]["org/code"]), 1)
        self.once()  # revisión
        self.once()  # CI
        self.lose("fusionar")
        self.restart()
        with patch.object(GitHub, "merge", side_effect=AssertionError("duplicate merge")):
            merged = self.once()
        self.assertEqual(merged["hop"], 1)
        self.assertEqual(merged["last_operation"]["merge_sha"], git(self.origin, "rev-parse", "refs/heads/develop").strip())
        self.assertIsNone(merged["pending_operation"])

    def test_foreign_commit_or_changed_remote_cannot_be_acknowledged(self):
        self.lose("commit")
        git(self.tree, "commit", "--amend", "-qm", "Otro mensaje")
        original = gitobs.tip(str(self.tree))
        ch = self.once()
        self.assertEqual(ch["steps"][-1]["state"], "waiting")
        self.assertEqual(ch["pending_operation"]["station"], "commit")
        self.assertEqual(gitobs.tip(str(self.tree)), original)
        self.assertFalse(gitobs.remote_tip(str(self.tree), "feature/EQ-8"))

    def test_frozen_first_pr_is_created_and_resumes_one_merge_after_release(self):
        from tests.test_rules import scope, update
        before = git(self.origin,"rev-parse","refs/heads/develop").strip()
        update(self.s, scope(self.s), merge_freeze={"start":"2020-01-01T00:00Z","end":"2100-01-01T00:00Z"})
        self.chain._loop(self.cid,Run(),"pr","")
        self.assertEqual(self.s._card(self.cid)["chain"]["prs"]["0"]["number"],1)
        self.chain._loop(self.cid,Run(),"final","fusionar")
        stopped = self.s._card(self.cid)["chain"]
        self.assertEqual(stopped["steps"][-1]["resume"],"freeze")
        self.assertFalse(stopped.get("pending_operation"))
        self.assertEqual(git(self.origin,"rev-parse","refs/heads/develop").strip(),before)
        self.restart()
        update(self.s,scope(self.s),merge_freeze=None)
        resumed = self.once()
        self.assertEqual(resumed["hop"],1)
        self.assertEqual(resumed["last_operation"]["merge_sha"],git(self.origin,"rev-parse","refs/heads/develop").strip())

    def test_unacknowledged_pr_with_same_names_but_no_marker_is_not_adopted(self):
        self.once(); self.once(); self.once()
        self.lose("pr")
        self.f.forge.state["prs"]["org/code"]["1"]["body"] = "Contenido de otra solicitud."
        with patch.object(GitHub, "open", side_effect=AssertionError("duplicate PR")):
            ch = self.once()
        self.assertEqual(ch["steps"][-1]["state"], "waiting")
        self.assertFalse(ch["prs"])
        self.assertEqual(ch["pending_operation"]["station"], "pr")

    def test_interrupted_model_requires_review_of_dirty_worktree(self):
        c = self.context()
        turn = {"repo": "code", "branch": c["branch"], "head": gitobs.tip(str(self.tree)),
                "clean": True, "station": "trabajo"}
        self.chain._record(self.cid, "trabajo", "running", set_={"model_operation": turn})
        with patch("relevo.core.chain.engines.run", side_effect=AssertionError("duplicate model turn")):
            self.once()
            ch = self.once()
        self.assertEqual(self.chain.reviews.state(self.cid)["status"], "pending")
        self.assertEqual(ch["steps"][-1]["station"], "commit")
        self.assertEqual(ch["steps"][-1]["state"], "waiting")
        self.assertEqual(gitobs.tip(str(self.tree)), turn["head"])

    def test_missing_remote_push_never_repeats_and_resumes_after_verified_manual_push(self):
        self.once()
        self.once()
        with patch.object(gitobs, "push_revision", side_effect=LostAcknowledgement()), self.assertRaises(LostAcknowledgement):
            self.once()
        with patch.object(gitobs, "push_revision", side_effect=AssertionError("duplicate push")):
            waiting = self.once()
            sha = waiting["pending_operation"]["sha"]
            self.assertIn(sha, waiting["steps"][-1]["detail"])
            git(self.tree, "push", "origin", sha + ":refs/heads/feature/EQ-8")
            self.assertIsNone(self.once()["pending_operation"])

    def test_jira_timeout_requires_id_and_does_not_create_or_guess_a_second_issue(self):
        self.s.set_me({"tokens": {"jira": "Ana"}})
        self.s.profile.data["jira"].update(url=self.f.url, project="EQ")
        self.cid = self.s.create({"title": "Encargo nuevo", "owner": "Ana", "repo": "code", "component": "Librería"})["id"]
        create = Jira.create
        def lose_response(jira, *args, **kw):
            create(jira, *args, **kw)
            raise LostAcknowledgement()
        with patch.object(Jira, "create", lose_response), self.assertRaises(LostAcknowledgement):
            self.once()
        with patch.object(Jira, "create", side_effect=AssertionError("duplicate Jira issue")):
            state = self.once()
            self.assertEqual(state["steps"][-1]["state"], "waiting")
            self.assertIn("EQ-101", state["steps"][-1]["detail"])
            self.assertEqual(list(self.f.forge.state["issues"]), ["EQ-101"])
            self.s.save(self.cid, self.s.card(self.cid)["rev"], changes={"ticket": "EQ-101"})
            self.assertIsNone(self.once()["pending_operation"])

    def test_other_checkout_accepts_only_exact_published_sha_and_origin(self):
        self.once()
        self.once()
        receipt = self.lose("subir")
        sha, branch = receipt["sha"], receipt["branch"]
        self.s.recovery.record(self.cid, {"station": self.s.recovery.station, "realm": self.s.recovery.realm,
                                          "until": "paso", "review": True, "active": True})
        peer = Service(self.root / "puesto-bea", self.s.team, "Bea")
        clone = self.root / "checkout-bea"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(clone)], check=True)
        peer.set_me({"repos": {"code": str(clone)}, "tokens": {"forge": "Bea"}})
        mirror = self.root / "otro.git"
        subprocess.run(["git", "clone", "--bare", "-q", str(self.origin), str(mirror)], check=True)
        git(clone, "remote", "set-url", "origin", str(mirror))
        self.assertEqual(gitobs.remote_tip(str(clone), branch), sha)
        with self.assertRaisesRegex(ValueError, "recibo publicado"):
            peer.recovery.resume(self.cid, take=True)
        self.assertEqual(peer._card(self.cid)["workstation"]["station"], self.s.recovery.station)
        self.assertFalse(gitobs.existing_task_tree(peer.data, self.cid, str(clone)))
        git(clone, "remote", "set-url", "origin", str(self.origin))
        old = git(self.origin, "rev-parse", "refs/heads/develop").strip()
        git(self.origin, "update-ref", "refs/heads/" + branch, old, sha)
        with self.assertRaisesRegex(ValueError, "Origin"):
            peer.recovery.resume(self.cid, take=True)
        self.assertFalse(gitobs.existing_task_tree(peer.data, self.cid, str(clone)))
        git(self.origin, "update-ref", "refs/heads/" + branch, sha, old)
        with patch.object(gitobs, "push_revision", side_effect=AssertionError("duplicate push")):
            peer.recovery.resume(self.cid, take=True)
            end = time.monotonic() + 20
            while peer._card(self.cid)["chain"].get("pending_operation") and time.monotonic() < end:
                time.sleep(.1)
            peer.chain.wait(self.cid)
        self.assertIsNone(peer._card(self.cid)["chain"]["pending_operation"])
        self.assertEqual(peer._card(self.cid)["workstation"]["station"], peer.recovery.station)
        work = gitobs.existing_task_tree(peer.data, self.cid, str(clone))
        self.assertEqual(gitobs.tip(work), sha)
        self.assertEqual((Path(work) / "one.txt").read_text(encoding="utf-8"), "cambio")

