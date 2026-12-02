"""Búsqueda local de historias, reglas y documentación del equipo."""
from __future__ import annotations

from ..connectors.jira_csv import folded
from . import guide, rules
from .knowledge import Knowledge


def search(service, query):
    query = str(query or "").strip()
    if not query:
        return {"items": [], "total": 0}
    if len(query) > 200:
        raise ValueError("Acorta la búsqueda a 200 caracteres.")
    terms = folded(query).split()
    hits = []

    def add(kind, key, title, detail, extra="", matched=False):
        label = folded(title)
        body = folded(" ".join((title, detail, extra)))
        if matched or all(term in body for term in terms):
            rank = (0 if folded(query) in label else 1, -sum(t in label for t in terms), label, key)
            hits.append((rank, dict(kind=kind, id=key, title=title, detail=detail[:240])))

    for card in service._cards().values():
        r = card["record"]
        title = " · ".join(filter(None, (r.get("ticket"), r["title"])))
        add("story", card["id"], title, " · ".join(filter(None, (r.get("repo"), r.get("owner")))),
            r.get("details", ""))
    for item in Knowledge(service).list({"q": query})["items"]:
        add("document", item["id"], item["title"], item["excerpt"] or item["url"], matched=True)
    for scope in rules.view(service)["scopes"]:
        values = scope["values"]
        text = values.get("instructions") or ""
        title = "Reglas · " + scope["label"]
        fields = {"max_fix": "intentos de corrección", "approvals": "aprobaciones",
                  "pause_push": "pausa antes de publicar push", "pause_merge": "pausa antes de fusionar merge",
                  "review": "revisión del código"}
        add("rule", scope["id"], title, text or "Ver las reglas que se aplican a este ámbito.",
            " ".join(v for k, v in fields.items() if k in values))
    for item in guide.settings(service):
        before = len(hits)
        add("setting", item["id"], item["title"], item["detail"], item["words"])
        if len(hits) > before:
            hits[-1][1]["open"] = item["open"]
    for part in guide.sections():
        before = len(hits)
        add("doc", part["id"], f"{part['doc']} · {part['title']}", guide.excerpt(part["markdown"], terms), part["markdown"])
        if len(hits) > before:   # documentation never pushes a story or a setting down
            hits[-1] = ((hits[-1][0][0] + 2, *hits[-1][0][1:]), hits[-1][1])
    hits.sort(key=lambda result: result[0])
    return {"items": [item for _, item in hits[:35]], "total": len(hits)}
