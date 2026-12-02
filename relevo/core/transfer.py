"""Explicit transport of a task worktree and its review across team stations."""
from __future__ import annotations

import hashlib
import os
import re
import uuid

from . import cards, gitobs
from .change_review import _git, _oid, _snapshot

LIMIT = 64 * 1024 * 1024


def _checksum(path):
    with path.open("rb") as stream:
        sha = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
        return sha.hexdigest()


def prepare(service, card):
    cid, ch = card["id"], card["chain"]
    if ch.get("pending_operation") or ch.get("model_operation"):
        raise ValueError("Retoma primero la operación interrumpida para comprobar su resultado.")
    src = service.chain._repo_of(cid)
    repo = gitobs.existing_task_tree(service.data, cid, src)
    if not repo:
        if not service.recovery._early(card):
            raise ValueError("Falta el worktree original con los cambios de esta historia.")
        return {}
    r = cards.effective(card)
    branch = r["branch"] or service.profile.branch_hint(r)
    if gitobs.current_branch(repo) != branch or gitobs.merge_in_progress(repo):
        raise ValueError("Termina la integración y verifica la rama del worktree antes del traslado.")
    head = _oid(repo, "HEAD")
    clean = _oid(repo, "HEAD^{tree}")
    if _git(repo, "write-tree").strip().decode() != clean:
        raise ValueError("Hay cambios en el índice. Completa la revisión antes de entregar la ficha.")
    work = _snapshot(repo)
    review = service.chain.reviews.state(cid)
    status = review.get("status")
    if status in ("discarded", "diverged"):
        raise ValueError("Resuelve el estado del diff en el puesto original antes del traslado.")
    if status in ("pending", "approved"):
        expected = review.get("approved") if status == "approved" else review.get("tree")
        if head != review.get("head") or work != expected:
            raise ValueError("El worktree cambió desde la revisión. Comprueba el diff antes de entregarlo.")
    elif work != clean:
        raise ValueError("Hay cambios sin una propuesta revisable. Retoma el trabajo en este puesto.")
    base = gitobs.upstream_base(repo, service.profile["branch"]["base"])
    if not base:
        raise ValueError("Falta la rama base para preparar el paquete incremental.")
    ancestor = _git(repo, "merge-base", head, base).decode().strip()
    # The temporary reference points at a synthetic snapshot; the work branch remains untouched.
    snap = _git(repo, "-c", "user.name=Larry's Hoard", "-c", "user.email=workstation@localhost",
                "commit-tree", work, "-p", head, "-m", "Traslado de una ficha").decode().strip()
    ident = uuid.uuid4().hex
    ref = "refs/relevo-transfer/" + ident
    folder = service.team / "traslados"
    folder.mkdir(exist_ok=True)
    partial = folder / (ident + ".part")
    _git(repo, "update-ref", ref, snap)
    try:
        _git(repo, "bundle", "create", str(partial.resolve()), ref, "^" + ancestor)
        if partial.stat().st_size > LIMIT:
            raise ValueError("El traslado supera 64 MiB. Publica el trabajo revisado antes de entregarlo.")
        checksum = _checksum(partial)
        os.replace(partial, folder / (checksum + ".bundle"))
    finally:
        partial.unlink(missing_ok=True)
        _git(repo, "update-ref", "-d", ref, snap)
    return {"file": checksum, "snapshot": snap, "head": head, "tree": work, "base": ancestor,
            "ref": ref, "repo": r["repo"], "branch": branch,
            "choices": review.get("choices", {}) if status == "pending" else {}}


def receive(service, card, parcel):
    cid = card["id"]
    src = service.chain._repo_of(cid)
    if not src or not gitobs.is_repo(src):
        raise ValueError("Enlaza el repositorio de esta historia en el puesto receptor.")
    if not parcel:
        return
    checksum = parcel.get("file", "")
    ref = parcel.get("ref", "")
    if not re.fullmatch("[0-9a-f]{64}", checksum) or not re.fullmatch("refs/relevo-transfer/[0-9a-f]{32}", ref):
        raise ValueError("El paquete de traslado no es válido.")
    path = service.team / "traslados" / (checksum + ".bundle")
    if not path.is_file() or path.stat().st_size > LIMIT or _checksum(path) != checksum:
        raise ValueError("Espera a que se sincronice el paquete de traslado íntegro en la carpeta del equipo.")
    r = cards.effective(card)
    branch = r["branch"] or service.profile.branch_hint(r)
    if not r["ticket"] or parcel["repo"] != r["repo"] or parcel["branch"] != branch:
        raise ValueError("El paquete ya no coincide con el ticket, el repositorio o la rama.")
    _git(src, "check-ref-format", "--branch", branch)
    head, tree = parcel["head"], parcel["tree"]
    for sha in (head, tree, parcel["snapshot"], parcel["base"]):
        if not re.fullmatch("(?:[0-9a-f]{40}|[0-9a-f]{64})", sha):
            raise ValueError("El paquete contiene referencias Git no válidas.")
    _git(src, "bundle", "verify", str(path.resolve()))
    _git(src, "fetch", "--no-tags", "--no-write-fetch-head", str(path.resolve()), ref)
    snap = parcel["snapshot"]
    if _oid(src, snap + "^") != head or _oid(src, snap + "^{tree}") != tree:
        raise ValueError("El paquete no contiene la versión de rama y los archivos anunciados.")
    if gitobs.branch_exists(src, branch):
        if _oid(src, "refs/heads/" + branch) != head:
            raise ValueError("La rama del puesto receptor tiene otro commit. Conserva ese trabajo antes de recibir.")
    else:
        _git(src, "branch", "--no-track", branch, head)
    repo = gitobs.prepare_task_tree(service.data, cid, src, branch, head)
    clean = _oid(repo, "HEAD^{tree}")
    if _oid(repo, "HEAD") != head or _git(repo, "write-tree").decode().strip() != clean:
        raise ValueError("El worktree receptor ya tiene cambios en su rama o índice.")
    current = _snapshot(repo)
    if current != tree:
        if current != clean:
            raise ValueError("Hay ediciones locales en el worktree receptor. Se han conservado.")
        patch = _git(repo, "diff", "--binary", "--full-index", "--no-ext-diff", "--no-textconv", head, tree)
        _git(repo, "apply", "--check", "--binary", "-", data=patch)
        _git(repo, "apply", "--binary", "--whitespace=nowarn", "-", data=patch)
    if _snapshot(repo) != tree:
        raise ValueError("El worktree recibido no coincide con la propuesta.")
    reviews = service.chain.reviews
    if tree != clean:
        reviews.capture(cid, repo, head)
        with reviews._edit(cid) as state:
            state["choices"] = {k: v for k, v in parcel.get("choices", {}).items() if v in ("keep", "discard")}
    else:
        with reviews._edit(cid) as state:
            rev = state.get("revision", 0)
            state.clear()
            state.update(enabled=True, revision=rev + 1)
