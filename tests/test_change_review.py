import concurrent.futures
import subprocess
import tempfile
import threading
import unittest
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

from relevo.core import gitobs
from relevo.core.change_review import Changed, Reviews, initial


class ReviewTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        source=root/"source"
        source.mkdir()
        self.source=source
        self.data=root/"desk"
        self.data.mkdir()
        def git(*args):
            subprocess.run(["git","-C",str(source),*args],check=True,capture_output=True)
        git("init","-q","-b","develop")
        git("config","user.name","Review")
        git("config","user.email","test@example.test")
        git("config","commit.gpgsign","false")
        git("config","core.autocrlf","false")
        self.before="".join(f"line {i}\n" for i in range(34))
        (source/"code.txt").write_text(self.before,encoding="utf-8",newline="\n")
        (source/"remove.txt").write_text("original\n",encoding="utf-8")
        (source/"picture.bin").write_bytes(b"\0old-byte\xff")
        git("add","-A");git("commit","-qm","start")
        self.cid="demo-1"
        self.repo=Path(gitobs.prepare_task_tree(self.data,self.cid,str(source),"feature/DEMO-1","develop"))
        chain=SimpleNamespace(_repo_of=lambda cid:str(source), running=lambda cid:False,
                              repo_locks=defaultdict(threading.Lock))
        service=SimpleNamespace(data=self.data,chain=chain,_card=lambda cid:True,note=lambda *args:None)
        self.reviews=Reviews(service)
        self.reviews.enable(self.cid)
        self.start=initial(self.repo)

    def propose(self):
        self.after=self.before.replace("line 2\n","changed first\n").replace("line 28\n","changed second\n")
        (self.repo/"code.txt").write_text(self.after,encoding="utf-8",newline="\n")
        (self.repo/"remove.txt").unlink()
        (self.repo/"new.txt").write_text("written by model\n",encoding="utf-8")
        (self.repo/"picture.bin").write_bytes(b"\0new-byte\xff")
        self.reviews.capture(self.cid,str(self.repo),self.start)
        return self.reviews.view(self.cid)

    def choose(self,v,action,target=None):
        return self.reviews.decide(self.cid,dict(action=action,target=target,revision=v["revision"]))

    def test_partial_keep_and_immutable_commit(self):
        v=self.propose()
        files={f["path"]:f for f in v["files"]}
        self.assertTrue(files["picture.bin"]["binary"])
        self.assertEqual(files["new.txt"]["kind"],"new")
        self.assertEqual(files["remove.txt"]["kind"],"deleted")
        self.assertEqual(len(files["code.txt"]["hunks"]),2)
        with self.assertRaisesRegex(ValueError,"todos"):
            self.choose(v,"apply")
        v=self.choose(v,"keep","all")
        v=self.choose(v,"discard",files["code.txt"]["hunks"][0]["id"])
        v=self.choose(v,"discard",files["picture.bin"]["id"])
        v=self.choose(v,"discard",files["remove.txt"]["id"])
        v=self.choose(v,"apply")
        self.assertEqual(v["status"],"approved")
        self.assertEqual((self.repo/"code.txt").read_text(),self.before.replace("line 28\n","changed second\n"))
        self.assertEqual((self.repo/"picture.bin").read_bytes(),b"\0old-byte\xff")
        self.assertTrue((self.repo/"remove.txt").exists())
        self.assertTrue((self.repo/"new.txt").exists())
        sha=self.reviews.commit(self.cid,str(self.repo),"keep selected hunks")
        self.assertEqual(len(sha),7)
        self.assertFalse(gitobs.dirty(str(self.repo)))
        self.assertEqual((self.source/"code.txt").read_text(),self.before)
        self.assertFalse((self.source/"new.txt").exists())

    def test_stale_worktree_cannot_be_overwritten(self):
        v=self.propose()
        (self.repo/"code.txt").write_text("independent edit\n")
        self.assertEqual(self.reviews.view(self.cid)["status"],"stale")
        with self.assertRaises(Changed):
            self.choose(v,"discard","all")
        self.assertEqual((self.repo/"code.txt").read_text(),"independent edit\n")

    def test_race_then_discard_whole_batch(self):
        v=self.propose()
        with concurrent.futures.ThreadPoolExecutor() as pool:
            futures=[pool.submit(self.choose,v,"discard","all") for i in range(2)]
            success=[f.result() for f in futures if f.exception() is None]
        self.assertEqual(len(success),1)
        result=self.choose(success[0],"apply")
        self.assertEqual(result["status"],"discarded")
        self.assertFalse(gitobs.dirty(str(self.repo)))
        self.assertFalse((self.repo/"new.txt").exists())

    def test_late_edit_never_enters_approved_commit(self):
        v=self.propose()
        v=self.choose(v,"keep","all")
        self.choose(v,"apply")
        (self.repo/"unreviewed.txt").write_text("other change")
        with self.assertRaises(Changed):
            self.reviews.commit(self.cid,str(self.repo),"bad")
        self.assertEqual(gitobs.tip(str(self.repo)),self.start)

    def test_hook_that_rewrites_commit_is_not_cleared_for_push(self):
        v=self.propose()
        self.choose(self.choose(v,"keep","all"),"apply")
        hooks=self.data/"hooks"
        hooks.mkdir()
        hook=hooks/"pre-commit"
        hook.write_text("#!/bin/sh\nprintf 'changed by a hook' > hook-file.txt\ngit add -- hook-file.txt\n",encoding="utf-8",newline="\n")
        hook.chmod(0o755)
        subprocess.run(["git","-C",str(self.repo),"config","core.hooksPath",str(hooks)],check=True)
        with self.assertRaisesRegex(Changed,"detenido"):
            self.reviews.commit(self.cid,str(self.repo),"approved files")
        self.assertEqual(self.reviews.state(self.cid)["status"],"diverged")

