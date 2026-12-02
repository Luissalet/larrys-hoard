"""Per-card review receipts. Git stores the two immutable sides of a proposal."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from . import gitobs


class Changed(ValueError):
    """The viewed proposal changed before this decision arrived."""


def _git(repo, *args, data=None, index=None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1", LC_ALL="C")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    result = subprocess.run(["git", "-C", str(repo), *args], input=data,
                            capture_output=True, env=env, timeout=90)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace")[-400:] or "Git rechazó la operación de revisión.")
    return result.stdout


def _oid(repo, rev):
    return _git(repo, "rev-parse", "--verify", rev).strip().decode("ascii")


@contextlib.contextmanager
def _index(repo, tree):
    with tempfile.TemporaryDirectory(prefix="relevo-review-") as tmp:
        path = Path(tmp) / "index"
        _git(repo, "read-tree", tree, index=path)
        yield path


def _snapshot(repo):
    with _index(repo, "HEAD") as index:
        _git(repo, "add", "-A", "--", ".", index=index)
        return _git(repo, "write-tree", index=index).strip().decode("ascii")


@contextlib.contextmanager
def _revision_checkout(repo, head, tree):
    """A private index, refs and working directory. Only the original objects are shared for reading."""
    objects = _git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
    fmt = _git(repo, "rev-parse", "--show-object-format").decode().strip()
    with tempfile.TemporaryDirectory(prefix="relevo-correccion-") as folder:
        scratch = Path(folder)
        _git(scratch, "init", "--quiet", "--template=", "--object-format=" + fmt)
        (scratch / ".git/objects/info/alternates").write_bytes((Path(objects).as_posix() + "\n").encode("utf-8"))
        _git(scratch, "update-ref", "--no-deref", "HEAD", head)
        _git(scratch, "read-tree", "--reset", "-u", tree)
        yield scratch


def initial(repo):
    head = _oid(repo, "HEAD")
    tree = _oid(repo, "HEAD^{tree}")
    if _snapshot(repo) != tree or _git(repo, "write-tree").strip().decode() != tree:
        raise Changed("El worktree ya tenía ediciones antes del turno. Revísalas antes de generar otra propuesta.")
    return head


def _id(data):
    return hashlib.sha256(data).hexdigest()


def _patches(repo, state):
    head, tree = state["head"], state["tree"]
    names = _git(repo, "diff-tree", "-r", "--no-commit-id", "--name-only", "--no-renames", "-z", head, tree).split(b"\0")
    names = [n.decode("utf-8") for n in names if n]
    if len(names) > 200:
        raise ValueError("La propuesta supera los 200 archivos de la revisión interactiva.")
    result = []
    total = 0
    for name in names:
        patch = _git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
                     "--binary", "--full-index", "--unified=3", head, tree, "--", name)
        total += len(patch)
        if total > 10_000_000:
            raise ValueError("La propuesta supera los 10 MB de la revisión interactiva.")
        file_id = _id(name.encode())
        parts = re.split(br"(?=^@@ )", patch, flags=re.M)
        header = parts[0]
        kind = ("new" if b"\nnew file mode" in header else "deleted" if b"\ndeleted file mode" in header else "modified")
        binary = b"GIT binary patch" in header or b"Binary files " in header
        special = binary or kind != "modified" or len(parts) == 1 or b"\nold mode" in header or b"\nnew mode" in header
        blocks = [patch] if special else parts[1:]
        hunks = []
        for i, raw in enumerate(blocks):
            visible = raw if not special else b"".join(parts[1:])
            body = visible.decode("utf-8", "replace")
            hid = _id(file_id.encode() + str(i).encode() + raw)
            hunks.append(dict(id=hid, patch=raw, text=body[:80000], truncated=len(body)>80000))
        result.append(dict(id=file_id, path=name, kind=kind, binary=binary, whole=special,
                           header=b"" if special else header, hunks=hunks))
    return result


class Reviews:
    def __init__(self, service):
        self.s = service
        self.db = self.s.data / "revisiones.sqlite"

    def _scope(self, cid):
        src = self.s.chain._repo_of(cid)
        repo = gitobs.existing_task_tree(self.s.data,cid,src)
        if not repo:
            raise ValueError("Esta ficha aún no tiene un worktree local.")
        return repo

    @contextlib.contextmanager
    def _edit(self, cid):
        self.s._card(cid)
        con = sqlite3.connect(self.db,timeout=20)
        try:
            con.execute("CREATE TABLE IF NOT EXISTS review(cid TEXT PRIMARY KEY, state TEXT NOT NULL)")
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT state FROM review WHERE cid=?",(cid,)).fetchone()
            state = json.loads(row[0]) if row else {}
            yield state
            con.execute("INSERT OR REPLACE INTO review VALUES(?,?)",(cid,json.dumps(state)))
            con.commit()
        finally:
            con.close()

    def enable(self, cid):
        with self._edit(cid) as state:
            state["enabled"] = True

    def reset_discarded(self,cid):
        if self.state(cid).get("status")=="discarded":
            with self._edit(cid) as state:
                if state.get("status")=="discarded":
                    revision=state["revision"]+1
                    state.clear()
                    state.update(enabled=True,revision=revision)

    def state(self, cid):
        if not self.db.is_file():
            return {}
        with self._edit(cid) as state:
            return dict(state)

    def attention_states(self):
        """Read per-card status in one query without touching worktrees or creating a database."""
        if not self.db.is_file():
            return {}
        with contextlib.closing(sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review'").fetchone():
                return {}
            return dict(con.execute("SELECT cid, json_extract(state,'$.status') FROM review WHERE json_extract(state,'$.status') IS NOT NULL"))

    def capture(self,cid,repo,head):
        if _oid(repo,"HEAD") != head:
            raise Changed("La revisión Git cambió mientras el motor preparaba la propuesta.")
        if _git(repo,"write-tree").strip().decode() != _oid(repo,"HEAD^{tree}"):
            raise Changed("El motor cambió el índice Git del worktree; se requiere revisión manual.")
        tree = _snapshot(repo)
        if tree == _oid(repo,"HEAD^{tree}"):
            return
        with self._edit(cid) as state:
            state.update(enabled=True, head=head, tree=tree, choices={}, status="pending", revision=state.get("revision",0)+1)
            state.pop("approved",None)
            _patches(repo,state)  # Enforce the same limits at capture and at review.
        self.s.note(cid,"Propuesta del motor disponible para revisar antes del commit.","pending")

    def _display(self,repo,state):
        if not state.get("tree"):
            return {"status":"empty","files":[]}
        status = state["status"]
        if status=="pending" and (_oid(repo,"HEAD")!=state["head"] or _snapshot(repo)!=state["tree"]):
            status="stale"
        files=[]
        for item in _patches(repo,state):
            f={k:item[k] for k in ("id","path","kind","binary","whole")}
            f["hunks"]=[dict(id=h["id"],text=h["text"],truncated=h["truncated"],choice=state["choices"].get(h["id"],"")) for h in item["hunks"]]
            files.append(f)
        return {"status":status,"files":files,"head":state["head"],"revision":state["revision"]}

    def _settle_correction(self, repo, state):
        # If the process stopped after git apply, the prepared receipt identifies the exact result.
        upcoming = state.get("next_correction")
        if upcoming and _oid(repo, "HEAD") == state["head"] and _snapshot(repo) == upcoming["tree"]:
            state.update(upcoming)
            state.pop("next_correction")

    def view(self,cid,source="proposal"):
        if source=="branch":
            card=self.s.card(cid)
            local=self.s.chain._repo_of(cid)
            if not local or not gitobs.is_repo(local):
                raise ValueError("Enlaza el repositorio en este puesto para leer su diff.")
            record=card["effective"]
            branch=record.get("branch") or self.s.profile.branch_hint(record)
            if not branch or not gitobs.branch_exists(local,branch):
                raise ValueError("La rama de la ficha todavía no existe en este checkout.")
            base=card["flow"].get("target") or self.s.profile["branch"]["base"]
            ref=gitobs.resolve_base(local,base)
            if not ref:
                raise ValueError("El checkout no contiene la referencia base de la PR.")
            tip=_oid(local,"refs/heads/"+branch)
            ancestor=_git(local,"merge-base",ref,tip).decode().strip()
            return self._display(local,dict(head=ancestor,tree=tip,status="branch",revision=0,choices={}))
        state = self.state(cid)
        if not state.get("tree"):
            return {"status":"empty","files":[]}
        repo = self._scope(cid)
        self._settle_correction(repo, state)
        result=self._display(repo,state)
        result["running"]=self.s.chain.running(cid)
        return result

    def decide(self,cid,body):
        repo=self._scope(cid)
        if self.s.chain.running(cid):
            raise Changed("Espera a que termine el turno del motor.")
        with self.s.chain.repo_locks[repo], self._edit(cid) as state:
            self._settle_correction(repo, state)
            if not state.get("tree") or state.get("status")!="pending" or body.get("revision")!=state.get("revision"):
                raise Changed("La revisión cambió. Actualiza el diff antes de decidir.")
            if _oid(repo,"HEAD")!=state["head"] or _snapshot(repo)!=state["tree"]:
                raise Changed("El archivo o la rama cambió después de generar la propuesta. Se han conservado las ediciones.")
            if _git(repo,"write-tree").strip().decode()!=_oid(repo,"HEAD^{tree}"):
                raise Changed("El índice cambió mientras revisabas.")
            files=_patches(repo,state)
            state.pop("next_correction", None)
            action=body.get("action")
            if action in ("keep","discard"):
                target=body.get("target")
                hunks=[h for f in files for h in f["hunks"] if target in ("all",f["id"],h["id"])]
                if not hunks:
                    raise ValueError("El fragmento ya no pertenece a esta revisión.")
                state["choices"].update({h["id"]:action for h in hunks})
            elif action=="apply":
                self._apply(repo,state,files)
            else:
                raise ValueError("Decisión desconocida.")
            state["revision"]+=1
            result=self._display(repo,state)
        if action=="apply":
            kept=sum(h["choice"]=="keep" for f in result["files"] for h in f["hunks"])
            self.s.note(cid,f"Revisó los cambios sobre {result['head'][:8]}. Fragmentos conservados: {kept}.",result["status"])
        return result

    def request_changes(self, cid, body):
        """Called with the workstation's cross-process card lease held."""
        from .chain import Fail, Wait
        from ..agents.engines import EngineError
        repo = self._scope(cid)
        comment = body.get("comment")
        if not isinstance(comment, str) or not 1 <= len(comment.strip()) <= 1500:
            raise ValueError("Describe la corrección en un máximo de 1500 caracteres.")
        if self.s.chain.running(cid):
            raise Changed("Espera a que termine el turno del motor.")
        if not self.s.engine():
            raise ValueError("Conecta un motor en este puesto para pedir una corrección.")
        with self.s.chain.repo_locks[repo]:
            before = self.state(cid)
            self._settle_correction(repo, before)
            if (before.get("status") != "pending" or before.get("revision") != body.get("revision")
                    or before.get("head") != body.get("head")):
                raise Changed("El comentario corresponde a otra revisión. Actualiza el diff.")
            head, tree = before["head"], before["tree"]
            branch = gitobs.current_branch(repo)
            record = self.s.card(cid)["effective"]
            if branch != (record.get("branch") or self.s.profile.branch_hint(record)):
                raise Changed("El worktree está en otra rama. Vuelve a la rama de la ficha antes de pedir cambios.")

            def original_matches():
                return (gitobs.current_branch(repo) == branch and _oid(repo, "HEAD") == head
                        and _git(repo, "write-tree").strip().decode() == _oid(repo, "HEAD^{tree}")
                        and _snapshot(repo) == tree)
            if not original_matches():
                raise Changed("El worktree ha cambiado. Revisa las ediciones locales antes de pedir una corrección.")
            target = body.get("target")
            feedback = {"archivo": "", "fragmento": "", "comentario": comment.strip()}
            if target != "all":
                for f in _patches(repo, before):
                    hunk = next((h for h in f["hunks"] if h["id"] == target), None)
                    if f["id"] == target or hunk:
                        feedback.update(archivo=f["path"], fragmento=hunk["text"][:6000] if hunk else "")
                        break
                if not feedback["archivo"]:
                    raise Changed("El fragmento seleccionado ya no figura en la propuesta.")
            subject = feedback["archivo"] or "la propuesta"
            self.s.log.append(cid, "card.note", {
                "text": f"Pidió una corrección en {subject} (revisión {before['revision']}, {head[:8]}). {comment.strip()}",
                "review_feedback": {"target": target, "path": feedback["archivo"], "revision": before["revision"],
                                    "head": head, "tree": tree, "comment": comment.strip()}})
            try:
                with _revision_checkout(repo, head, tree) as scratch:
                    self.s.chain.correct_proposal(cid, scratch, repo, json.dumps(feedback, ensure_ascii=False))
                    if _oid(scratch, "HEAD") != head or _git(scratch, "write-tree").strip().decode() != tree:
                        raise Changed("El motor alteró la rama o el índice de la copia temporal. La propuesta sigue en revisión.")
                    candidate = _snapshot(scratch)
                    if candidate == tree:
                        raise ValueError("El motor no produjo cambios para esta petición. La propuesta sigue en revisión.")
                    files = _patches(scratch, {"head": head, "tree": candidate})
                    patch = _git(scratch, "diff", "--binary", "--full-index", "--no-renames", "--no-ext-diff", "--no-textconv", tree, candidate)
                if not original_matches():
                    raise Changed("El worktree cambió durante la corrección. Se han conservado tus archivos.")
                choices = {h["id"]: before["choices"][h["id"]] for f in files for h in f["hunks"]
                           if h["id"] in before["choices"]}
                upcoming = {"tree": candidate, "choices": choices, "revision": before["revision"] + 1,
                            "status": "pending" if files else "discarded"}
                with self._edit(cid) as state:
                    self._settle_correction(repo, state)
                    if state.get("revision") != before["revision"] or state.get("status") != "pending":
                        raise Changed("Otra persona actualizó la revisión. Su selección se ha conservado.")
                    state["next_correction"] = upcoming
                _git(repo, "apply", "--binary", "--whitespace=nowarn", "--check", "-", data=patch)
                _git(repo, "apply", "--binary", "--whitespace=nowarn", "-", data=patch)
                with self._edit(cid) as state:
                    self._settle_correction(repo, state)
                    if state.get("tree") != candidate:
                        raise Changed("Los archivos cambiaron al aplicar la corrección. Revisa el worktree.")
            except (EngineError, Fail, Wait, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                self.s.note(cid, f"Corrección detenida para {subject} (revisión {before['revision']}).")
                if isinstance(error, (EngineError, Fail, Wait)):
                    raise ValueError(str(error)) from error
                raise
            self.s.note(cid, f"Corrección disponible para {subject}. Revisión {upcoming['revision']}; decisiones conservadas: {len(choices)}.")
            return self.view(cid)

    def _apply(self,repo,state,files):
        chunks=[]
        for f in files:
            if any(h["id"] not in state["choices"] for h in f["hunks"]):
                raise ValueError("Decide sobre todos los fragmentos antes de aplicar la revisión.")
            parts=[h["patch"] for h in f["hunks"] if state["choices"][h["id"]]=="discard"]
            if parts:
                chunks.extend([f["header"],*parts])
        patch=b"".join(chunks)
        accepted=state["tree"]
        if patch:
            cmd=["apply","--reverse","--binary","--whitespace=nowarn"]
            with _index(repo,state["tree"]) as index:
                _git(repo,*cmd,"--cached","-",data=patch,index=index)
                accepted=_git(repo,"write-tree",index=index).strip().decode()
            _git(repo,*cmd,"--check","-",data=patch)
            _git(repo,*cmd,"-",data=patch)
        if _snapshot(repo)!=accepted:
            raise Changed("El contenido final cambió durante la revisión. La cadena sigue detenida.")
        state["approved"]=accepted
        state["status"]="discarded" if accepted==_oid(repo,"HEAD^{tree}") else "approved"

    def confirm_committed(self, cid, sha, parent, tree):
        """Finish a local review receipt after Git committed but the process lost its response."""
        with self._edit(cid) as state:
            if state.get("status") == "committed" and state.get("approved") == tree and state.get("head") == parent:
                return
            if state.get("status") and (state.get("status") != "approved" or
                                        state.get("approved") != tree or state.get("head") != parent):
                raise Changed("El recibo de revisión local contradice el commit recuperado.")
            state.update(status="committed", enabled=True, approved=tree, head=parent, commit=sha,
                         revision=state.get("revision", 0) + 1)

    def commit(self,cid,repo,message):
        """Stage only immutable approved blobs (including file mode), never git add -A."""
        with self._edit(cid) as state:
            if state.get("status")!="approved":
                raise Changed("Revisa la propuesta con «Revisar cambios» antes del commit.")
            if _oid(repo,"HEAD")!=state["head"] or _snapshot(repo)!=state["approved"]:
                raise Changed("El worktree cambió después de aprobar el diff. No se ha creado el commit.")
            current_index=_git(repo,"write-tree").strip().decode()
            if current_index not in (_oid(repo,"HEAD^{tree}"),state["approved"]):
                raise Changed("El índice contiene cambios ajenos a la propuesta aprobada.")
            _git(repo,"read-tree",state["approved"])
            _git(repo,"commit","-q","-m",message)
            matches=(_oid(repo,"HEAD^{tree}")==state["approved"] and _oid(repo,"HEAD^")==state["head"])
            state["status"]="committed" if matches else "diverged"
            state["revision"]+=1
            sha=_oid(repo,"HEAD")[:7]
        if not matches:
            raise Changed("El commit difiere del árbol aprobado. Se ha detenido la cadena antes de subirlo.")
        return sha

