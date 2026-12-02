"""What git says about a work branch. Read-only except ``create_branch``."""
from __future__ import annotations

import os
import hashlib
import re
import subprocess
from pathlib import Path


class GitError(Exception):
    pass


def _git(repo: str, *args: str, check: bool = True) -> str:
    try:
        p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GitError(str(e))
    if check and p.returncode != 0:
        raise GitError((p.stderr or p.stdout).strip())
    return p.stdout.strip() if p.returncode == 0 else ""


def is_repo(repo: str) -> bool:
    return bool(repo) and Path(repo).is_dir() and _git(repo, "rev-parse", "--git-dir", check=False) != ""


def branch_exists(repo: str, branch: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False) != ""


def resolve_base(repo: str, base: str) -> str:
    for ref in (f"refs/heads/{base}", f"refs/remotes/origin/{base}"):
        if _git(repo, "rev-parse", "--verify", "--quiet", ref, check=False):
            return ref
    return ""


def current_branch(repo: str) -> str:
    return _git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False)


def create_branch(repo: str, branch: str, base: str) -> dict:
    if branch_exists(repo, branch):
        return {"created": False, "branch": branch}
    ref = resolve_base(repo, base)
    if not ref:
        raise GitError(f"No existe la rama base «{base}» en el repositorio.")
    if _git(repo, "status", "--porcelain", check=False):
        _git(repo, "branch", branch, ref)  # do not move a dirty working tree
        return {"created": True, "branch": branch, "checked_out": False}
    _git(repo, "checkout", "-q", "-b", branch, ref)
    return {"created": True, "branch": branch, "checked_out": True}


def observe(repo: str, branch: str, base: str) -> dict:
    """Facts about the branch. Never raises: absent things are reported as absent."""
    facts: dict = {"repo": bool(repo) and is_repo(repo), "branch": branch, "exists": False}
    if not facts["repo"]:
        return facts
    facts["exists"] = branch_exists(repo, branch)
    facts["current"] = current_branch(repo)
    if not facts["exists"]:
        return facts
    facts["tip"] = _git(repo, "rev-parse", "--short=7", f"refs/heads/{branch}", check=False)
    ref = resolve_base(repo, base)
    facts["base_found"] = bool(ref)
    rng = f"{ref}..refs/heads/{branch}" if ref else f"refs/heads/{branch}"
    log = _git(repo, "log", "--format=%H%x1f%ct%x1f%an%x1f%s", "-n", "200", rng, check=False)
    commits = []
    for line in log.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4:
            commits.append({"sha": parts[0][:10], "ts": int(parts[1]), "author": parts[2], "subject": parts[3]})
    facts["commits"] = commits[:30]
    facts["ahead"] = len(commits)
    facts["last_commit_ts"] = commits[0]["ts"] if commits else 0
    facts["behind"] = int(_git(repo, "rev-list", "--count", f"refs/heads/{branch}..{ref}", check=False) or 0) if ref else 0
    facts["dirty"] = bool(_git(repo, "status", "--porcelain", check=False)) if facts["current"] == branch else False
    up = _git(repo, "rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}", check=False)
    facts["upstream"] = up
    facts["unpushed"] = int(_git(repo, "rev-list", "--count", f"{up}..refs/heads/{branch}", check=False) or 0) if up else facts["ahead"]
    merged = bool(ref and commits) and subprocess.run(
        ["git", "-C", repo, "merge-base", "--is-ancestor", f"refs/heads/{branch}", ref],
        capture_output=True).returncode == 0
    facts["merged_into_base"] = merged
    return facts


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")


def added_lines(repo: str, branch: str, base: str) -> list[tuple[str, int, str]]:
    ref = resolve_base(repo, base)
    if not ref or not branch_exists(repo, branch):
        return []
    diff = _git(repo, "diff", "--unified=0", "--no-color", f"{ref}...refs/heads/{branch}", check=False)
    out, file, n = [], "", 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            file = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("@@"):
            m = _HUNK.match(line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and not line.startswith("+++"):
            if file:
                out.append((file, n, line[1:]))
            n += 1
    return out


def diff_stat(repo: str, branch: str, base: str) -> dict:
    ref = resolve_base(repo, base)
    if not ref or not branch_exists(repo, branch):
        return {"files": [], "added": 0, "removed": 0}
    raw = _git(repo, "diff", "--numstat", f"{ref}...refs/heads/{branch}", check=False)
    files, a, r = [], 0, 0
    for line in raw.splitlines():
        p = line.split("\t")
        if len(p) == 3:
            add = int(p[0]) if p[0].isdigit() else 0
            rem = int(p[1]) if p[1].isdigit() else 0
            files.append({"file": p[2], "added": add, "removed": rem})
            a += add
            r += rem
    return {"files": files, "added": a, "removed": r}


def contains(repo: str, branch: str, other: str) -> bool:
    """True when ``other`` (a branch name) is already merged into ``branch``."""
    ref = upstream_base(repo, other)
    return bool(ref) and contains_revision(repo, branch, ref)


def contains_revision(repo: str, branch: str, revision: str) -> bool:
    return _run(repo, "merge-base", "--is-ancestor", revision, f"refs/heads/{branch}")[0] == 0


# -- operations the chain performs (the harness does these, never the model) ----
def _run(repo: str, *args: str) -> tuple[int, str]:
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=180, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    return p.returncode, (p.stdout + p.stderr).strip()


def has_remote(repo: str) -> bool:
    return bool(_git(repo, "remote", check=False))


def fetch(repo: str) -> None:
    if has_remote(repo):
        code, detail = _run(repo, "fetch", "-q", "origin")
        if code:
            raise GitError("No se pudo actualizar origin: " + detail[-300:])


def task_bases(repo: str, base: str, integration: str) -> dict[str, str]:
    """Resolve the exact commits for the task; a stale local name cannot replace a missing origin branch."""
    names = list(dict.fromkeys([base] + ([integration] if integration else [])))
    for name in names:
        if not name or _run(repo, "check-ref-format", "refs/heads/" + name)[0]:
            raise GitError("La rama base o de integración no es válida.")
    remote = has_remote(repo)
    if remote:
        # The wildcard refreshes work branches too. Named requests make fetch fail if a required head vanished.
        refspecs = ["+refs/heads/*:refs/remotes/origin/*"]
        refspecs += [f"+refs/heads/{name}:refs/remotes/origin/{name}" for name in names]
        code, _ = _run(repo, "fetch", "--atomic", "-q", "origin", *refspecs)
        if code:
            raise GitError("No se pudieron verificar en origin las ramas " + ", ".join(names) + ".")
    prefix = "refs/remotes/origin/" if remote else "refs/heads/"
    commits = {}
    for name in names:
        commit = _git(repo, "rev-parse", "--verify", "--quiet", prefix + name + "^{commit}", check=False)
        if not commit:
            raise GitError(f"No existe la rama «{name}».")
        commits[name] = commit
    return commits


def task_tree(data, cid: str, source: str) -> Path:
    identity = str(Path(source).resolve()) + "\n" + cid
    return Path(data).resolve() / "worktrees" / hashlib.sha256(identity.encode()).hexdigest()[:20]


def existing_task_tree(data, cid: str, source: str) -> str:
    if not source:
        return ""
    dest = task_tree(data, cid, source)
    if not (dest / ".git").is_file():
        return ""
    a = _git(source, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    b = _git(str(dest), "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    if not a or not b or Path(a).resolve() != Path(b).resolve():
        raise GitError("El directorio de trabajo registrado pertenece a otro repositorio.")
    return str(dest)


def prepare_task_tree(data, cid: str, source: str, branch: str, base: str, *, pinned: bool = False) -> str:
    existing = existing_task_tree(data, cid, source)
    if existing:
        if current_branch(existing) != branch:
            raise GitError("El worktree de la ficha ha cambiado de rama. Revisa su estado.")
        return existing
    if not branch or branch.startswith("-") or _run(source, "check-ref-format", "--branch", branch)[0]:
        raise GitError("Nombre de rama no válido.")
    target = task_tree(data, cid, source)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise GitError("La ruta de la ficha está ocupada por un directorio ajeno.")
    remote_work = f"refs/remotes/origin/{branch}"
    if branch_exists(source, branch):
        command = ["worktree","add","--",str(target),branch]
    else:
        start = remote_work if not pinned and _git(source,"rev-parse","--verify","--quiet",remote_work,check=False) else base
        command = ["worktree","add","--no-track","-b",branch,"--",str(target),start]
    code, detail = _run(source,*command)
    if code:
        raise GitError("No se pudo reservar el worktree de la ficha: " + detail[-400:])
    return str(target)


def upstream_base(repo: str, base: str) -> str:
    """The freshest ref for a base branch: the remote one when there is a remote."""
    for ref in (f"refs/remotes/origin/{base}", f"refs/heads/{base}"):
        if _git(repo, "rev-parse", "--verify", "--quiet", ref, check=False):
            return ref
    return ""


def dirty(repo: str) -> bool:
    return bool(_git(repo, "status", "--porcelain", check=False))


def checkout(repo: str, branch: str, start: str = "") -> None:
    if current_branch(repo) == branch:
        return
    if dirty(repo):
        raise GitError("Hay cambios sin commitear en otra rama de este checkout. Guárdalos antes de seguir.")
    args = ["checkout", "-q", branch] if branch_exists(repo, branch) else ["checkout", "-q", "-b", branch, start]
    code, out = _run(repo, *args)
    if code:
        raise GitError(out)


def commit_all(repo: str, message: str) -> str:
    """Stages everything and commits. Returns the short sha, or "" when there was nothing to commit."""
    _run(repo, "add", "-A")
    if not _git(repo, "diff", "--cached", "--name-only", check=False):
        return ""
    code, out = _run(repo, "commit", "-q", "-m", message)
    if code:
        raise GitError(out)
    return _git(repo, "rev-parse", "--short=7", "HEAD")


def push(repo: str, branch: str) -> None:
    code, out = _run(repo, "push", "-q", "-u", "origin", f"{branch}:{branch}")
    if code:
        raise GitError("No se pudo subir la rama: " + out[-300:])


def remote_tip(repo: str, branch: str) -> str:
    ref = f"refs/heads/{branch}"
    if _run(repo, "check-ref-format", ref)[0]:
        raise GitError("Nombre de rama no válido.")
    code, out = _run(repo, "ls-remote", "--refs", "origin", ref)
    if code:
        raise GitError("No se pudo comprobar el SHA de la rama en origin.")
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", parts[0]):
            return parts[0]
    return ""


def push_revision(repo: str, branch: str, revision: str) -> None:
    code, _ = _run(repo, "push", "-q", "origin", f"{revision}:refs/heads/{branch}")
    if code:
        raise GitError("No se pudo confirmar la publicación de la revisión en origin.")


def track_published(repo: str, branch: str, revision: str) -> None:
    ref = f"refs/remotes/origin/{branch}"
    if tip(repo, ref) != revision:
        code, _ = _run(repo, "fetch", "-q", "origin", f"refs/heads/{branch}:{ref}")
        if code or tip(repo, ref) != revision:
            raise GitError("La referencia remota cambió durante la comprobación. Revisa origin.")
    _git(repo, "branch", "--set-upstream-to=" + ref, branch)


def merge(repo: str, ref: str) -> list[str]:
    """Merges ``ref`` into the current branch. Returns the files in conflict (empty when it merged clean)."""
    code, out = _run(repo, "merge", "--no-edit", ref)
    if code == 0:
        return []
    files = _git(repo, "diff", "--name-only", "--diff-filter=U", check=False).splitlines()
    if not files:
        raise GitError(out[-300:])
    return files


def conflict_markers(repo: str, files: list[str]) -> list[str]:
    bad = []
    for f in files:
        try:
            text = (Path(repo) / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(r"^(<{7}|={7}|>{7})( |$)", text, re.M):
            bad.append(f)
    return bad


def merge_in_progress(repo: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", "MERGE_HEAD", check=False) != ""


def abort_merge(repo: str) -> None:
    _run(repo, "merge", "--abort")


def diff_text(repo: str, base_ref: str, branch: str, limit: int = 30000) -> str:
    text = _git(repo, "diff", "--no-color", f"{base_ref}...refs/heads/{branch}", check=False)
    return text if len(text) <= limit else text[:limit] + "\n[... diff cut ...]"


def tip(repo: str, ref: str = "HEAD") -> str:
    return _git(repo, "rev-parse", ref, check=False)


def has_task_commits(repo: str, branch: str, base: str, integration: str) -> bool:
    """Whether the existing task branch contains a non-merge commit of its own."""
    inherited = [ref for ref in (base, integration) if ref]
    return bool(_git(repo, "rev-list", "--max-count=1", "--no-merges", branch, "--not", *inherited))
