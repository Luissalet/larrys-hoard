"""Delivery figures of the team, computed from the shared event log. Nothing is sampled or sent anywhere.

What is measured is what the log holds: when a story was opened, when its chain opened the first pull
request, when it was merged and closed, how many repair rounds it took, how long the engine worked and
how many outside writes were done by a button instead of by hand.
"""
from __future__ import annotations

import time
from datetime import datetime
from statistics import median

DAY = 86400.0


def _story(events: list[dict]) -> dict:
    s = {"opened": None, "owner": "", "ticket": "", "title": "", "repo": "", "started": None, "pr": None, "merged": None,
         "closed": None, "fixes": 0, "engine_seconds": 0.0, "applied": 0, "by_hand": 0, "failed": {}, "human_minutes": 0.0,
         "last_wait": None}
    seen_keys = set()
    for ev in events:
        t, d, ts = ev["type"], ev.get("data") or {}, ev["ts"]
        if t == "card.opened":
            rec = d.get("record") or {}
            s.update(opened=ts, owner=rec.get("owner", ""), ticket=rec.get("ticket", ""), title=rec.get("title", ""), repo=rec.get("repo", ""))
        elif t in ("card.updated", "card.handoff"):
            for k in ("owner", "ticket", "title", "repo"):
                if k in (d.get("changes") or {}):
                    s[k] = d["changes"][k]
        elif t == "chain.reset":
            s.update(started=None, pr=None, merged=None, closed=None)
        elif t == "chain.step":
            station, state, hop = d.get("station"), d.get("state"), d.get("hop") or 0
            if s["started"] is None:
                s["started"] = ts
            if station in ("trabajo", "arreglar", "revision", "comprobar", "ci") and state in ("ok", "failed"):
                s["engine_seconds"] += float(d.get("seconds") or 0) if station in ("trabajo", "arreglar", "revision") else 0.0
            if (d.get("set") or {}).get("fix"):
                s["fixes"] += 1
            if state == "failed":
                s["failed"][station] = s["failed"].get(station, 0) + 1
            if state == "ok" and hop == 0 and station == "pr" and s["pr"] is None:
                s["pr"] = ts
            if state == "ok" and hop == 0 and station == "fusionar" and s["merged"] is None:
                s["merged"] = ts
            if state == "ok" and station == "cierre":
                s["closed"] = ts
            s["last_wait"] = (station, ts, d.get("detail") or "") if state == "waiting" else None
        elif t == "step.result":
            if d.get("state") == "applied":
                s["applied"] += 1
            elif d.get("state") == "manual":
                s["by_hand"] += 1
        elif t == "card.intervention" and d.get("key"):
            if d["key"] not in seen_keys:
                seen_keys.add(d["key"])
                s["human_minutes"] += float(d.get("minutes") or 0)
    return s


def _hours(a, b):
    return None if a is None or b is None or b < a else (b - a) / 3600.0


def _mid(values):
    values = [v for v in values if v is not None]
    return round(median(values), 1) if values else None


def summary(service, days: int = 30, now: float | None = None) -> dict:
    now = now or time.time()
    days = max(1, min(int(days or 30), 365))
    since = now - days * DAY
    by_card: dict[str, list] = {}
    for ev in service.log.all():
        by_card.setdefault(ev["ficha"], []).append(ev)
    stories = [dict(_story(evs), id=cid) for cid, evs in by_card.items() if any(e["type"] == "card.opened" for e in evs)]
    active = [s for s in stories if (s["closed"] or s["opened"] or 0) >= since or (s["closed"] is None and s["started"])]
    done = [s for s in stories if s["closed"] and s["closed"] >= since]
    with_pr = [s for s in active if s["pr"]]
    applied, by_hand = sum(s["applied"] for s in active), sum(s["by_hand"] for s in active)

    def row(group):
        fin = [s for s in group if s["closed"] and s["closed"] >= since]
        return {"stories": len(group), "done": len(fin), "lead_hours": _mid(_hours(s["opened"], s["closed"]) for s in fin),
                "to_pr_hours": _mid(_hours(s["started"], s["pr"]) for s in group),
                "review_hours": _mid(_hours(s["pr"], s["merged"]) for s in group),
                "fixes": round(sum(s["fixes"] for s in group) / len(group), 1) if group else None}

    people = {}
    for s in active:
        people.setdefault(s["owner"] or "Sin responsable", []).append(s)
    weeks = []
    for i in range(7, -1, -1):
        start, end = now - (i + 1) * 7 * DAY, now - i * 7 * DAY
        weeks.append({"label": datetime.fromtimestamp(start).strftime("%d/%m"),
                      "opened": sum(1 for s in stories if s["opened"] and start <= s["opened"] < end),
                      "done": sum(1 for s in stories if s["closed"] and start <= s["closed"] < end)})
    flaky: dict[str, int] = {}
    for ev in service.log.all():
        if ev["type"] == "check.flaky" and ev["ts"] >= since:
            key = f"{(ev.get('data') or {}).get('repo', '')}: {(ev.get('data') or {}).get('cmd', '')}"
            flaky[key] = flaky.get(key, 0) + 1
    failed: dict[str, int] = {}
    for s in active:
        for station, n in s["failed"].items():
            failed[station] = failed.get(station, 0) + n
    waiting = sorted(({"id": s["id"], "ticket": s["ticket"], "title": s["title"], "owner": s["owner"], "station": s["last_wait"][0],
                       "hours": round((now - s["last_wait"][1]) / 3600.0, 1), "detail": s["last_wait"][2][:160]}
                      for s in stories if s["last_wait"] and not s["closed"]), key=lambda w: -w["hours"])[:6]
    first_pass = [s for s in with_pr if s["fixes"] == 0]
    return {
        "days": days, "team": row(active),
        "first_pass": round(100 * len(first_pass) / len(with_pr)) if with_pr else None,
        "automation": round(100 * applied / (applied + by_hand)) if applied + by_hand else None,
        "outside_writes": {"applied": applied, "by_hand": by_hand},
        "engine_minutes": round(sum(s["engine_seconds"] for s in active) / 60.0, 1),
        "human_minutes": round(sum(s["human_minutes"] for s in active), 1),
        "people": [{"name": name, **row(group)} for name, group in sorted(people.items())],
        "flaky": sorted(flaky.items(), key=lambda kv: -kv[1])[:8],
        "weeks": weeks, "failed": sorted(failed.items(), key=lambda kv: -kv[1])[:6], "waiting": waiting,
        "note": "Calculado del registro del equipo en este puesto. Las horas son de reloj, no de trabajo.",
    }
