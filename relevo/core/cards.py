"""Cards rebuilt from the event log.

Everyone folds the same ordered events and reaches the same cards. Saves are
merged field by field: two people changing different fields both get in; when
they change the same field the earlier event wins and the later author gets a
notice carrying the value that did not get in.
"""
from __future__ import annotations

import copy

GUARDED = {"card.opened", "card.updated", "card.handoff"}


def _label(profile, field: str) -> str:
    return profile["fields"].get(field, field).lower()


def fold(events: list[dict], profile) -> dict[str, dict]:
    cards: dict[str, dict] = {}
    for ev in events:
        t, d, cid = ev["type"], ev.get("data", {}), ev.get("ficha")
        if t == "card.opened":
            if cid in cards:
                continue
            rec = {**profile.blank(), **{k: v for k, v in d.get("record", {}).items() if k in profile["fields"]}}
            cards[cid] = {
                "id": cid, "rev": 1, "record": rec, "sources": {}, "field_rev": {k: 1 for k in rec}, "field_ev": {k: ev["id"] for k in rec},
                "observed": {}, "overlay": {}, "steps": [], "history": [], "notices": [],
                "planning": d.get("planning") or {}, "created": ev["ts"], "updated": ev["ts"], "baseline": None,
                "_snap": {1: dict(rec)},
                "chain": {"hop": 0, "fix": 0, "steps": [], "prs": {}, "until": ""},
            }
            for k, v in rec.items():
                if v and k not in ("component", "kind", "ci", "severity"):
                    cards[cid]["sources"][k] = {"origin": "declarado", "by": ev["author"], "ts": ev["ts"]}
            if d.get("delivery_child"):
                cards[cid]["delivery_child"] = d["delivery_child"]
            _hist(cards[cid], ev, d.get("summary") or "Ficha creada")
            continue
        card = cards.get(cid)
        if card is None:
            continue
        card["updated"] = max(card["updated"], ev["ts"])
        if t in ("card.updated", "card.handoff"):
            changes = dict(d.get("changes", {}))
            base = ev.get("base_rev", card["rev"])
            # A revision number only means something on the replica that counted it, so a write
            # says which earlier write of each field its author was looking at. Without that
            # (older events) the revision is the fallback.
            seen = d.get("seen")
            if isinstance(seen, dict):
                lost = {f: v for f, v in changes.items()
                        if f in seen and card["field_ev"].get(f) != seen[f] and card["record"].get(f) != v}
            else:
                lost = {f: v for f, v in changes.items() if card["field_rev"].get(f, 0) > base and card["record"].get(f) != v}
            accepted = {f: v for f, v in changes.items() if f not in lost and f in card["record"] and card["record"][f] != v}
            for f, v in lost.items():
                card["notices"].append({
                    "for": ev["author"], "field": f, "value": v, "ts": ev["ts"], "event": ev["id"],
                    "text": f"Tu cambio de «{_label(profile, f)}» no entró: otra persona lo cambió antes. Tu valor: {v or '(vacío)'}",
                })
            if not accepted:
                continue
            card["rev"] += 1
            before = {f: card["record"][f] for f in accepted}
            for f, v in accepted.items():
                card["record"][f] = v
                card["field_rev"][f] = card["rev"]
                card["field_ev"][f] = ev["id"]
                card["sources"][f] = {"origin": "declarado", "by": ev["author"], "ts": ev["ts"]}
            card["_snap"][card["rev"]] = dict(card["record"])
            if t == "card.handoff":
                text = f"Relevo: {before.get('owner', '')} → {accepted.get('owner', card['record']['owner'])}"
                card["handoff"] = {"from": before.get("owner", ""), "to": card["record"]["owner"],
                                   "note": d.get("note", ""), "packet": d.get("packet", ""), "ts": ev["ts"], "by": ev["author"]}
            else:
                text = "Actualizó " + ", ".join(_label(profile, f) for f in accepted)
                if "owner" in accepted:
                    text += f" ({before['owner']} → {accepted['owner']})"
            _hist(card, ev, text)
        elif t == "card.observed":
            src = d.get("source", "")
            card["observed"][src] = {**d.get("facts", {}), "by": ev["author"], "ts": ev["ts"]}
            for f in [k for k, s in card["overlay"].items() if s["source"] == src]:
                del card["overlay"][f]
            for f, v in (d.get("fields") or {}).items():
                card["overlay"][f] = {"value": v, "source": src, "by": ev["author"], "ts": ev["ts"]}
            if d.get("summary"):
                _hist(card, ev, d["summary"])
        elif t == "card.baseline":
            card["baseline"] = {"findings": d.get("findings", []), "by": ev["author"], "ts": ev["ts"]}
            _hist(card, ev, f"Fijó la base del análisis ({len(d.get('findings', []))} hallazgos previos)")
        elif t == "step.planned":
            step = copy.deepcopy(d["step"])
            if any(s["key"] == step["key"] and s["state"] not in ("discarded",) for s in card["steps"]):
                continue
            step.update({"id": ev["id"], "state": "manual" if step.get("mode") == "manual" else "pending",
                         "by": ev["author"], "ts": ev["ts"], "detail": ""})
            card["steps"].append(step)
        elif t == "step.result":
            for s in card["steps"]:
                if s["id"] == d.get("id"):
                    s["state"], s["detail"] = d.get("state", s["state"]), d.get("detail", "")
                    if d.get("state") in ("applied", "done"):
                        _hist(card, ev, ("Hecho a mano: " if d["state"] == "done" else "Aplicado: ") + s["title"])
        elif t == "jornada.plan":
            card["dependency_plan"] = d.get("plan")
        elif t == "delivery.bound":
            card["delivery_binding"] = d
            _hist(card, ev, f"Verificó el ticket de trabajo {d['ticket']} en Jira")
        elif t == "delivery.published":
            card["delivery_release"] = {**d, "by": ev["author"], "ts": ev["ts"]}
            _hist(card, ev, f"Registró la publicación de {d['repo']} {d['version']} tras comprobar la PR #{d['pr']}")
        elif t == "chain.workstation":
            card["workstation"] = {**d, "actor": ev["author"], "event": ev["id"], "time": ev["ts"]}
        elif t == "jornada.dispatched":
            card["dispatched"] = True
        elif t == "chain.step":
            ch = card["chain"]
            ch.update(d.get("set") or {})
            for hop, pr in (d.get("prs") or {}).items():
                ch["prs"][str(hop)] = {**ch["prs"].get(str(hop), {}), **pr}
            step = {k: d.get(k) for k in ("station", "state", "detail", "hop", "seconds", "resume")}
            if d.get("attention"):
                step["attention"] = d["attention"]
            step.update(ts=ev["ts"], by=ev["author"])
            if ch["steps"] and ch["steps"][-1]["station"] == step["station"] and ch["steps"][-1]["state"] == "running":
                ch["steps"][-1] = step
            else:
                ch["steps"].append(step)
            del ch["steps"][:-80]
            if step["state"] in ("ok", "failed") and step["station"] not in ("comprobar",):
                _hist(card, ev, f"Cadena · {d.get('label', step['station'])}: {(step['detail'] or step['state'])[:140]}")
        elif t == "chain.reset":
            card["chain"] = {"hop": 0, "fix": 0, "steps": [], "prs": {}, "until": ""}
            card.pop("review", None)
        elif t == "card.capture":
            card.setdefault("captures", []).append({"file": d.get("file", ""), "url": d.get("url", ""), "title": d.get("title", ""),
                                                    "by": ev["author"], "ts": ev["ts"]})
            _hist(card, ev, f"Captura guardada: {d.get('title') or d.get('url', '')}"[:160])
        elif t == "card.intervention":
            interventions = card.setdefault("interventions", {})
            if d.get("key") not in interventions:
                interventions[d["key"]] = {"minutes": d["minutes"], "note": d["note"], "author": ev["author"]}
                _hist(card, ev, f"Registró {d['minutes']} min de intervención: {d['note']}")
        elif t == "card.note":
            if isinstance(d.get("review"), dict):
                card["review"] = d["review"]
            if "usage" in d:
                card.setdefault("motor_turns", []).append(d["usage"])
            _hist(card, ev, d.get("text", ""))
    return cards


def _hist(card: dict, ev: dict, text: str) -> None:
    card["history"].append({"ts": ev["ts"], "author": ev["author"], "text": text, "rev": card["rev"], "event": ev["id"]})


def effective(card: dict) -> dict:
    """The record with observed values laid over declared ones."""
    rec = dict(card["record"])
    for f, o in card["overlay"].items():
        if f in rec and o["value"] not in (None, ""):
            rec[f] = o["value"]
    return rec


def conflicts(card: dict, base_rev: int, changes: dict) -> list[str]:
    return [f for f, v in changes.items() if card["field_rev"].get(f, 0) > base_rev and card["record"].get(f) != v]
