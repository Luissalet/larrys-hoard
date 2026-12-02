"""Supervised delivery of one library and its dependent consumer."""
from __future__ import annotations

import hashlib
import re

from . import cards
from . import operation_recovery as operations
from .chain import Wait
from .operation_recovery import matches_pr


ROLES = ("library", "consumer")


def child_id(parent, role):
    if role not in ROLES:
        raise ValueError("Elige la librería o el consumidor del plan.")
    return "delivery-" + hashlib.sha256(parent.encode()).hexdigest()[:24] + "-" + role


def _plan(s, cid):
    parent = s._card(cid)
    plan = parent.get("dependency_plan") or {}
    steps = plan.get("steps") or []
    if (len(steps) != 2 or [step.get("order") for step in steps] != [1, 2]
            or not steps[0].get("repo") or steps[0]["repo"] == steps[1].get("repo")
            or steps[1].get("depends_on") != steps[0]["repo"]):
        raise ValueError("El encargo necesita un plan de librería y consumidor con dos repositorios distintos.")
    ticket = parent["record"]["ticket"]
    if plan.get("parent_ticket") and plan["parent_ticket"] != ticket:
        raise ValueError("El ticket padre cambió. Vuelve a confirmar el plan de esta ficha.")
    return parent, steps, ticket


def _link(cid, role, step, ticket):
    return {"parent": cid, "parent_ticket": ticket, "role": role, "repo": step["repo"],
            "component": step["component"], "integration": step.get("integration", ""), "base": step["first_pr_base"]}


def _validate_link(s, child, parent, role, step, ticket):
    link = _link(parent["id"], role, step, ticket)
    rec = cards.effective(child)
    if (child.get("delivery_child") != link or any(link[k] != rec[k] for k in ("repo", "component", "integration"))
            or s.profile.target(rec) != link["base"]):
        raise ValueError("La ruta de la ficha ha cambiado. Contrasta el plan y el perfil antes de continuar.")


def _bound(child, parent_ticket):
    binding = child.get("delivery_binding") or {}
    key = child["record"]["ticket"]
    if not key or key == parent_ticket or binding.get("ticket") != key:
        raise ValueError("Vincula un ticket de trabajo propio y verificado en Jira desde la ficha padre.")
    return key


def _confirmed_merge(s, library, base):
    pr = library["chain"]["prs"].get("0") or {}
    rec = cards.effective(library)
    key = _bound(library, library["delivery_child"]["parent_ticket"])
    forge = s.forge(rec["repo"])
    if not pr.get("number") or not forge:
        raise ValueError("Hace falta la primera PR de la librería y conexión a su forja para comprobar la fusión.")
    live = forge.get(pr["number"])
    operation = library["chain"].get("last_operation") or {}
    sha = operation.get("sha") if operation.get("station") == "pr" and operation.get("number") == pr["number"] else None
    if (live.get("state") != "merged" or live.get("number") != pr["number"] or not live.get("merge_sha")
            or pr.get("base") != base or not s.profile.ticket_in_branch(key, pr.get("head", ""))
            or not matches_pr(forge, live, pr["head"], base, sha)
            or not s.profile.ticket_in_branch(key, live.get("title", ""))):
        raise ValueError("La forja aún no confirma la fusión de la primera PR del ticket en la base prevista.")
    return {"repo": rec["repo"], "forge_repo": forge.repo, "forge_url": forge.api, "pr": pr["number"],
            "ticket": key, "base": base, "head": live["head"], "merge_sha": live["merge_sha"]}


def _consumer_release(s, parent, steps):
    release = parent.get("delivery_release")
    if not release:
        raise ValueError("El consumidor espera la fusión de la librería y el registro de su versión publicada.")
    library = s._card(child_id(parent["id"], "library"))
    _validate_link(s, library, parent, "library", steps[0], parent["record"]["ticket"])
    proof = _confirmed_merge(s, library, steps[0]["first_pr_base"])
    if any(release.get(k) != v for k, v in proof.items()):
        raise ValueError("La PR comprobada difiere de la publicación registrada. Revisa la evidencia.")
    return release


def guard_start(s, cid, until):
    child = s._card(cid)
    link = child.get("delivery_child")
    if not link:
        if child.get("dependency_plan"):
            raise ValueError("Inicia cada repositorio desde el plan multirrepo de la ficha padre.")
        return
    if until != "pr" or child["chain"]["prs"].get("0"):
        raise ValueError("La ejecución coordinada termina en la primera PR. Revisa esa PR en su forja.")
    parent, steps, ticket = _plan(s, link["parent"])
    role = link["role"]
    _validate_link(s, child, parent, role, steps[ROLES.index(role)], ticket)
    key = _bound(child, ticket)
    if s._ticket_taken(key, cid):
        raise ValueError("Otra ficha está vinculada al mismo ticket de trabajo.")
    if not s.assignments().is_card_owner(child["record"]["owner"], child["planning"]):
        raise ValueError("El responsable de la ficha debe iniciar este paso desde su puesto.")
    if role == "consumer":
        _consumer_release(s, parent, steps)
    jira = s.jira()
    if not jira or child["delivery_binding"].get("jira") != s.profile["jira"]["url"]:
        raise ValueError("Comprueba el vínculo con el Jira donde se verificó el ticket de trabajo.")
    issue = jira.get(key)
    if (issue.get("ticket") != key or not s.jira_owner(jira).matches(issue)
            or issue["status"].casefold() in {t.casefold() for t in s.profile["tickets"]["done"]}):
        raise ValueError("Jira debe confirmar el ticket abierto y su responsable antes de iniciar este paso.")


def scope_note(s, cid):
    link = s._card(cid).get("delivery_child") or {}
    if link.get("role") != "consumer":
        return ""
    release = s._card(link["parent"]).get("delivery_release") or {}
    if not release:
        raise ValueError("Falta la versión publicada de la librería.")
    return f"Use the published version {release['version']} of {release['repo']} for this task. Verify the consumer against that exact version."


def view(s, cid):
    parent, steps, ticket = _plan(s, cid)
    release = parent.get("delivery_release")
    result = []
    for role, step in zip(ROLES, steps):
        child = s._cards().get(child_id(cid, role))
        row = {"role": role, "repo": step["repo"], "base": step["first_pr_base"], "id": "", "ticket": "",
               "pr": None, "reason": "", "ready": False, "running": False, "bound": False}
        if child:
            row.update(id=child["id"], ticket=child["record"]["ticket"], pr=child["chain"]["prs"].get("0"),
                       running=s.chain.running(child["id"]))
            try:
                _validate_link(s, child, parent, role, step, ticket)
                _bound(child, ticket)
                row["bound"] = True
                if role == "consumer" and not release:
                    raise ValueError("Pendiente de la fusión y la versión publicada de la librería.")
                row["ready"] = not row["pr"] and not row["running"]
            except ValueError as exc:
                row["reason"] = str(exc)
        result.append(row)
    return {"parent": cid, "ticket": ticket, "steps": result, "prepared": all(step["id"] for step in result),
            "release": release}


def _prepare(s, parent, steps, ticket):
    if not ticket:
        raise ValueError("Registra el ticket del encargo en la ficha padre antes de crear sus dos fichas.")
    for role, step in zip(ROLES, steps):
        cid = child_id(parent["id"], role)
        if cid in s._cards():
            _validate_link(s, s._card(cid), parent, role, step, ticket)
            continue
        rec = parent["record"]
        title = f"{ticket} · {step['repo']} · {rec['title']}"[:320]
        details = f"{step.get('check', '')}\n\n{rec['details'] or rec['title']}"[:1800]
        s.create({"title": title, "owner": rec["owner"], "kind": rec["kind"], "details": details, "repo": step["repo"],
                  "component": step["component"], "integration": step.get("integration", "")},
                 delivery_child=_link(parent["id"], role, step, ticket), summary=f"Creó la ficha enlazada al encargo {ticket}")


def _bind(s, child, ticket, parent_ticket):
    rec = child["record"]
    key = s.profile.clean({**rec, "ticket": ticket})["ticket"]
    if not key or key == parent_ticket or s._ticket_taken(key, child["id"]):
        raise ValueError("Elige un ticket de trabajo distinto del padre y de las demás fichas.")
    bound = child.get("delivery_binding") or {}
    if bound.get("ticket") == key and rec["ticket"] == key:
        return
    if bound or (rec["ticket"] and rec["ticket"] != key) or any(step["station"] != "ticket" for step in child["chain"]["steps"]):
        raise ValueError("La ficha ya tiene un ticket o una ejecución. Comprueba el vínculo existente.")
    jira = s.jira()
    if not jira:
        raise ValueError("Conecta Jira en este puesto para verificar el ticket de trabajo.")
    issue = jira.get(key)
    current_owner = s.assignments().is_card_owner(rec["owner"], child["planning"])
    if not current_owner or not s.jira_owner(jira).matches(issue):
        raise ValueError("El ticket de Jira debe estar asignado al responsable del paso en este puesto.")
    if issue.get("ticket") != key or issue["status"].casefold() in {t.casefold() for t in s.profile["tickets"]["done"]}:
        raise ValueError("Jira debe confirmar un ticket de trabajo abierto.")
    if child["chain"].get("pending_operation"):
        _issue(s, child, verify_key=key)
        child = s._card(child["id"])
    s.save(child["id"], child["rev"], changes={"ticket": key})
    s.log.append(child["id"], "delivery.bound", {"ticket": key, "title": issue["title"], "jira": s.profile["jira"]["url"]})


def _issue(s, child, verify_key=""):
    """Reuse the ticket station and its write-ahead receipt, without running a branch station."""
    if not s.assignments().is_card_owner(child["record"]["owner"], child["planning"]):
        raise ValueError("Crea el ticket desde el puesto del responsable del paso.")
    context = s.chain.context(child["id"])
    pending = child["chain"].get("pending_operation")
    if pending and pending.get("station") != "ticket":
        raise ValueError("Revisa la operación pendiente de esta ficha.")
    try:
        if pending:
            if verify_key and pending.get("key") and pending["key"] != verify_key:
                raise ValueError("El ID indicado difiere del confirmado por Jira para esta creación.")
            context["ticket"] = verify_key or context["ticket"]
            detail, extra = operations.recover_ticket(s.chain, context, pending)
        else:
            detail, extra = s.chain._ticket(context, None, False)
    except Wait as exc:
        raise ValueError(str(exc)) from exc
    key = extra["receipt"]["key"]
    s.chain._record(child["id"], "ticket", "ok", detail, set_={"pending_operation": None,
                    "last_operation": {**(pending or context["_issued"]), "key": key}})
    return key


def _publish(s, parent, steps, data):
    version, evidence = data.get("version"), data.get("evidence")
    if (not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+\-]{0,95}", version)
            or not re.search(r"\d", version) or version.upper().endswith("SNAPSHOT")):
        raise ValueError("Indica una versión publicada concreta, por ejemplo 1.4.2.")
    if not isinstance(evidence, str) or not 4 <= len(evidence.strip()) <= 460:
        raise ValueError("Añade la referencia de publicación del artefacto, como su entrada en el registro.")
    library = s._card(child_id(parent["id"], "library"))
    _validate_link(s, library, parent, "library", steps[0], parent["record"]["ticket"])
    proof = _confirmed_merge(s, library, steps[0]["first_pr_base"])
    receipt = {**proof, "version": version, "evidence": evidence.strip()}
    previous = parent.get("delivery_release")
    if previous:
        if any(previous.get(k) != v for k, v in receipt.items()):
            raise ValueError("Esta entrega ya fijó una versión y su evidencia para el consumidor.")
        return
    s.log.append(parent["id"], "delivery.published", receipt)


def act(s, cid, data):
    action = data.get("action")
    start = None
    with s._lock, s.log.exclusive("delivery:" + cid):
        parent, steps, ticket = _plan(s, cid)
        if action == "prepare":
            _prepare(s, parent, steps, ticket)
        elif action == "publish":
            _publish(s, parent, steps, data)
        elif action in ("bind", "create_ticket", "start"):
            role = data.get("role")
            child = s._card(child_id(cid, role))
            _validate_link(s, child, parent, role, steps[ROLES.index(role)], ticket)
            if action == "bind":
                _bind(s, child, data.get("ticket"), ticket)
            elif action == "create_ticket":
                if not child.get("delivery_binding"):
                    key = child["record"]["ticket"] or _issue(s, child)
                    _bind(s, s._card(child["id"]), key, ticket)
            elif not child["chain"]["prs"].get("0") and not s.chain.running(child["id"]):
                guard_start(s, child["id"], "pr")
                start = child["id"]
        else:
            raise ValueError("Acción de entrega desconocida.")
    if start:
        s.chain.start(start, until="pr", review_changes=True)
    return view(s, cid)
