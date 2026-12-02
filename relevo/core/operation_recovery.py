"""Reconcile a shared write-ahead receipt with Git and the forge after a lost response."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import uuid
from urllib.parse import urlsplit
from urllib.request import url2pathname

from . import gitobs
from .change_review import _snapshot


def _wait(text):
    from .chain import Wait
    raise Wait(text)


def origin_identity(repo):
    remote = gitobs._git(repo, "remote", "get-url", "origin", check=False) if repo else ""
    # Store an opaque identity only. The clone URL may carry workstation-specific credentials.
    if remote.startswith("file://"):
        file_url = urlsplit(remote)
        remote = ("//" + file_url.netloc if file_url.netloc else "") + url2pathname(file_url.path)
    if remote and (Path(remote).is_absolute() or not ("://" in remote or re.match(r"^(?:[\w.-]+@)?[\w.-]+:", remote))):
        identity = "file:" + os.path.normcase(str((Path(repo) / remote).resolve()))
    elif "://" in remote:
        url = urlsplit(remote)
        host = (url.hostname or "").casefold()
        if url.port and (url.scheme, url.port) not in (("https", 443), ("ssh", 22), ("http", 80), ("git", 9418)):
            host += ":" + str(url.port)
        identity = host + "/" + url.path.strip("/").removesuffix(".git")
    elif match := re.fullmatch(r"(?:[\w.-]+@)?([\w.-]+):([^\\].*)", remote):
        identity = match[1].casefold() + "/" + match[2].strip("/").removesuffix(".git")
    else:
        identity = remote
    return hashlib.sha256(identity.encode()).hexdigest()


def forge_identity(forge):
    provider = f"{forge.api}/{forge.repo}" if forge else ""
    return hashlib.sha256(provider.encode()).hexdigest()


def _identity(c):
    return {"origin": origin_identity(c.get("repo", "")), "forge": forge_identity(c.get("forge"))}


def begin(chain, c, station, **facts):
    receipt = {"id": uuid.uuid4().hex, "station": station, "hop": c["chain"].get("hop", 0),
               "repo": c["rec"]["repo"], "ticket": c["ticket"], "branch": c["branch"], **facts, **_identity(c)}
    chain._record(c["cid"], station, "running", "Operación registrada antes de ejecutarla.", receipt["hop"],
                  set_={"pending_operation": receipt})
    c["_issued"] = receipt
    return receipt


def marker(receipt):
    return "<!-- relevo:" + receipt["id"] + " -->"


def begin_ticket(chain, c, cfg, key=""):
    return begin(chain, c, "ticket", project=cfg["project"], jira=hashlib.sha256(cfg["url"].encode()).hexdigest(),
                 title=c["rec"]["title"], owner=c["rec"]["owner"], key=key)


def recover_ticket(chain, c, intent):
    jira = chain.s.jira()
    cfg = chain.s.profile["jira"]
    if (not jira or hashlib.sha256(cfg["url"].encode()).hexdigest() != intent["jira"] or
            (cfg["project"], c["rec"]["title"], c["rec"]["owner"]) != (intent["project"], intent["title"], intent["owner"])):
        _wait("Contrasta el proyecto, título y responsable originales en Jira.")
    key = intent.get("key") or c["ticket"]
    if not key:
        found = jira.same_title(cfg["project"], intent["title"])
        candidates = ", ".join(i["ticket"] for i in found[:5])
        _wait("Jira no confirmó el ID de la creación. Verifica la historia en Jira y anota su ID en la ficha. "
              + ("Coincidencias: " + candidates if candidates else "Comprueba también las historias recién creadas."))
    issue = jira.get(key)
    selection = chain.s.jira_owner(jira) if chain.s.assignments().is_card_owner(intent["owner"], c["v"].get("planning")) else None
    owner_ok = selection.matches(issue) if selection else issue["owner"].casefold() == intent["owner"].casefold()
    if (not key.upper().startswith(intent["project"].upper() + "-") or issue.get("ticket") != key or not owner_ok or
            issue["title"].strip().casefold() != intent["title"].strip().casefold()):
        _wait("El ticket indicado no coincide con el proyecto, título o responsable de la creación pendiente.")
    return chain._register_ticket(c, key)


def recover_model(chain, c, turn):
    repo = c["worker"]
    if (not repo or (turn["repo"], turn["branch"], turn["head"]) !=
            (c["rec"]["repo"], gitobs.current_branch(repo), gitobs.tip(repo))):
        _wait("Recupera el worktree original para verificar lo que dejó el turno del motor.")
    if not turn["clean"]:
        _wait("El turno comenzó con cambios previos. Contrasta manualmente el worktree y el historial del motor.")
    if not gitobs.dirty(repo):
        return "El turno interrumpido dejó su revisión inicial limpia."
    state = chain.reviews.state(c["cid"])
    tree = _snapshot(repo)
    if not (state.get("head") == turn["head"] and
            (state.get("status") == "approved" and state.get("approved") == tree or
             state.get("status") == "pending" and state.get("tree") == tree)):
        chain.reviews.capture(c["cid"], repo, turn["head"])
    return "Se recuperó la edición del motor. Revisa sus cambios antes del commit."


def prepare_commit(chain, c, message, review):
    repo = c["repo"]
    if not c.get("worker") or gitobs.current_branch(repo) != c["branch"]:
        _wait("Abre el worktree de esta ficha antes de crear el commit.")
    parent = gitobs.tip(repo)
    tree = _snapshot(repo)
    if review.get("enabled") and (parent != review.get("head") or tree != review.get("approved")):
        _wait("El contenido actual difiere del diff aprobado. Revisa el worktree antes de continuar.")
    merge = gitobs.tip(repo, "MERGE_HEAD")
    return begin(chain, c, "commit", parents=[parent] + ([merge] if merge else []), tree=tree,
                 message=message, reviewed=bool(review.get("enabled")))


def matches_pr(forge, pr, head, base, sha):
    return bool(sha and pr.get("head") == sha and pr.get("branch") == head and pr.get("base") == base
                and all(pr.get(k, "").casefold() == forge.repo.casefold() for k in ("head_repo", "base_repo")))


def confirm_merge(chain, c, live, sha):
    hop = c["chain"].get("hop", 0)
    registered = c["chain"]["prs"][str(hop)]
    if (live["number"] != registered["number"] or live["state"] != "merged"
            or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", live.get("merge_sha", ""))
            or not matches_pr(c["forge"], live, registered["head"], registered["base"], sha)):
        _wait("Comprueba el número, las ramas, el SHA fusionado y el commit de fusión en la forja.")
    merge_sha = live["merge_sha"]
    return (f"Fusión verificada de la PR #{live['number']} en {live['base']} ({merge_sha[:12]}).",
            {"set": {"hop": hop + 1}, "receipt": {"merge_sha": merge_sha},
             "prs": {hop: {"merged": True, "sha": merge_sha}}})


def reconcile(chain, c, intent):
    station, repo = intent["station"], c["repo"]
    if station == "ticket":
        return recover_ticket(chain, c, intent)
    ids = _identity(c)
    if ((c["rec"]["repo"], c["branch"], c["ticket"], c["chain"].get("hop", 0)) !=
            (intent["repo"], intent["branch"], intent["ticket"], intent["hop"]) or intent["origin"] != ids["origin"]):
        _wait("Restablece el repositorio, origin, el ticket y la rama registrados en la operación pendiente.")
    if station == "commit":
        if not c.get("worker") or gitobs.current_branch(repo) != intent["branch"]:
            _wait("Recupera el worktree de la ficha para comprobar su commit.")
        sha = gitobs.tip(repo)
        parents = gitobs._git(repo, "log", "-1", "--format=%P").split()
        message = gitobs._git(repo, "log", "-1", "--format=%B")
        if (parents != intent["parents"] or gitobs.tip(repo, "HEAD^{tree}") != intent["tree"]
                or message != intent["message"].strip() or gitobs.dirty(repo)):
            _wait("Contrasta el historial antes de continuar. El commit pendiente requiere los padres "
                  + ", ".join(s[:12] for s in intent["parents"]) + f", árbol {intent['tree'][:12]} y mensaje «{intent['message']}». "
                  "Si falta, créalo desde los cambios revisados y deja limpio el worktree de la ficha.")
        if intent.get("reviewed"):
            chain.reviews.confirm_committed(c["cid"], sha, intent["parents"][0], intent["tree"])
        return f"Commit verificado {sha[:12]}.", {"set": {"commit_msg": ""}, "receipt": {"sha": sha}}
    if station == "subir":
        sha = intent["sha"]
        remote = gitobs.remote_tip(repo, intent["branch"])
        if remote != sha:
            if remote and remote != intent["before"]:
                _wait(f"Origin cambió a {remote[:12]} mientras se publicaba {sha}. Contrasta ambos commits con el equipo antes de continuar.")
            _wait(f"Comprueba origin/{intent['branch']}. Si falta el push, publica el commit {sha} y pulsa Continuar.")
        if gitobs.tip(repo, "refs/heads/" + intent["branch"]) != sha:
            _wait(f"Origin ya contiene {sha[:12]}. Prepara el checkout local con esa misma revisión para continuar.")
        gitobs.track_published(repo, intent["branch"], sha)
        return f"Origin confirma {intent['branch']} en {sha[:12]}.", {"set": {"stale": False}}
    forge = c["forge"]
    if not forge or ids["forge"] != intent["forge"]:
        _wait("Conecta la misma forja y el repositorio que figuran en la operación pendiente.")
    number = intent["number"]
    live = forge.get(number) if number else forge.find(intent["head"], intent["base"])
    if not live or not matches_pr(forge, live, intent["head"], intent["base"], intent["sha"]):
        _wait(f"Verifica en la forja la PR de {intent['head']} hacia {intent['base']} en {intent['sha'][:12]}. "
              + ("Si falta, ábrela con esta marca en su descripción: " + marker(intent) if station == "pr" else "Comprueba su revisión antes de continuar."))
    if station == "fusionar":
        if live["state"] == "open":
            chain._check_merge_freeze(c)
            _wait(f"La PR #{number} sigue abierta. Comprueba los checks y autorizaciones, confirma su fusión en la forja y pulsa Continuar.")
        return confirm_merge(chain, c, live, intent["sha"])
    if not number and intent["id"] not in live.get("relevo_operations", []):
        _wait(f"La PR #{live['number']} carece de la marca de esta operación. Verifica su identidad y añade {marker(intent)} a la descripción si corresponde.")
    if live["state"] == "merged" and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", live.get("merge_sha", "")):
        _, extra = chain._register_pr(c, live, intent["base"], intent["head"])
        hop = intent["hop"]
        extra["prs"][hop].update(merged=True, sha=live["merge_sha"])
        extra["receipt"]["merge_sha"] = live["merge_sha"]
        extra["set"] = {"hop": hop + 1}
        return f"PR #{live['number']} recuperada y fusión externa confirmada en {intent['base']}.", extra
    if live["state"] != "open":
        _wait(f"La PR #{live['number']} se cerró antes de registrarse. Verifica su historial y recupera la operación manualmente.")
    return chain._register_pr(c, live, intent["base"], intent["head"])

