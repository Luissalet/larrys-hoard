"""Decisions observed in the team journal and the current workstation's review index."""

def decisions(views, cards, review_states, repos, author):
    items = []
    for card in views:
        raw = cards[card["id"]]
        item = _decision(card, raw, review_states.get(card["id"], ""), repos, author)
        if item:
            items.append(item)
    return items


def _decision(card, raw, review, repos, author):
    cid, rec, chain = card["id"], card["effective"], card["chain"]
    custody = chain["recovery"]
    state = custody["state"]
    last = (chain["steps"] or [{}])[-1]
    owner = custody.get("actor") or rec["owner"]
    mine = custody.get("mine", False) if raw.get("workstation") else (
        owner.casefold() == author.casefold() if last else card["assigned_here"])

    def item(kind, reason, action, *, target=cid, here=mine, who=owner):
        return {"id": cid, "ticket": rec["ticket"], "title": rec["title"], "repo": rec["repo"], "who": who,
                "kind": kind, "reason": reason, "action": action, "target": target, "mine": bool(here)}

    if chain.get("closed") or chain["running"] or state == "running":
        return None
    if state == "offered":
        return item("Traslado", "Está pendiente la recepción del trabajo en el puesto de " + custody["to"] + ".", "transfer" if mine else "card",
                    who=custody["to"])
    if state in ("interrupted", "takeover"):
        can_resume = (mine or state == "takeover") and bool(repos.get(rec["repo"]))
        return item("Recuperación", "La ejecución se interrumpió. Larry's Hoard comprobará el último paso.",
                    "recovery" if can_resume else "card", here=can_resume and (mine or card["assigned_here"]))

    if state == "other" and raw.get("workstation", {}).get("active"):
        return None
    if mine and review == "pending":
        return item("Diff pendiente", "Hay una propuesta guardada en este puesto para revisar.", "diff")
    if mine and review == "diverged":
        return item("Revisión manual", "El commit difiere de la selección aprobada.", "diff")
    shared_review = raw.get("review") or {}
    if shared_review.get("station") != (raw.get("workstation") or {}).get("station"):
        shared_review = {}
    if not mine and shared_review.get("status") == "pending":
        return item("Diff pendiente", "La propuesta está pendiente de revisión en el puesto de " + owner + ".", "card")
    if card["flow"]["status"] == "Bloqueada":
        return item("Bloqueo", rec.get("blocker") or card["flow"]["action"],
                    "analysis" if card["observed"].get("scan", {}).get("blocking") else "card")
    wait_type = last.get("attention")
    if not wait_type and last.get("station") == "commit" and last.get("detail") == "Revisa la propuesta con «Revisar cambios» antes del commit.":
        wait_type = "diff"
    if not wait_type and last.get("station") == "fusionar" and (last.get("detail") or "").startswith("Falta la aprobación de "):
        wait_type = "approval"
    if last.get("state") == "waiting" and wait_type == "approval":
        return item("Aprobación de PR", "La última comprobación de la forja pedía revisión de otra persona.",
                    "merges", here=False, who="Revisor de la PR")
    if last.get("state") == "waiting" and wait_type == "freeze":
        return item("Congelación de fusiones", last["detail"], "card")
    if last.get("state") == "failed" or (last.get("state") == "waiting" and last.get("resume") != "auto"):
        if wait_type == "diff" and (review if mine else shared_review.get("status")) in ("approved", "committed", "discarded"):
            return None
        return item("Diff pendiente" if wait_type == "diff" else "Paso detenido", last.get("detail") or "Revisa el último paso.",
                    "card")

    if card.get("delivery_child") and not raw.get("delivery_binding"):
        return item("Ticket de la entrega", "Crea o vincula el ticket de este repositorio en la entrega coordinada.",
                    "delivery", target=card["delivery_child"]["parent"])
    if card.get("dependency_plan"):
        next_step = next((s for s in card["flow"]["steps"] if not s["done"]), {})
        if next_step.get("id") in ("parent_ticket", "children", "release"):
            return item("Entrega coordinada", next_step["hint"] + ".", "delivery")
    return None
