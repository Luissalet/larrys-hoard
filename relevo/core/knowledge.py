"""Team reference documents. The shared event log transports notes and links, never remote pages."""
from __future__ import annotations

import re
import uuid
from urllib.parse import urlsplit

from ..connectors.jira_csv import folded
from .service import Conflict, NotFound


DEFAULTS = {"title": "", "body": "", "url": "", "category": "", "tags": [], "repo": "", "card": "", "archived": False, "engine_context": False}
LIMITS = {"title": 180, "body": 16000, "url": 2000, "category": 60, "repo": 160, "card": 160}


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError(f"Se esperaba texto de hasta {limit} caracteres.")
    return value.strip()


# Only user-entered prose is eligible. Omit link destinations even when pasted into that prose.
_LINK = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.\-]*://|(?<!:)//|\bwww\.|\b(?:mailto|file|data):)[^\s<>]+")


def _plain_excerpt(text, limit):
    text = re.sub(r"\[([^]\n]+)\]\([^)]*\)", r"\1", text)
    clean = " ".join(_LINK.sub("", text).split())
    return clean if len(clean) <= limit else clean[:limit - 1].rstrip() + "…"


def _clean(data):
    clean = {key: _text(data[key], limit) for key, limit in LIMITS.items()}
    if not clean["title"] or not (clean["body"] or clean["url"]):
        raise ValueError("Escribe un título y añade una nota o un enlace.")
    if clean["url"]:
        value = clean["url"]
        parsed = urlsplit(value)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or re.search(r"[\s\\\x00-\x1f]", value)):
            raise ValueError("Introduce una URL HTTP o HTTPS sin credenciales.")
        _ = parsed.port
    if not isinstance(data["tags"], list) or len(data["tags"]) > 16:
        raise ValueError("Usa hasta 16 etiquetas.")
    tags = {}
    for tag in data["tags"]:
        tag = _text(tag, 48)
        if tag:
            tags.setdefault(folded(tag), tag)
    if not isinstance(data["archived"], bool):
        raise ValueError("El estado de archivo debe ser verdadero o falso.")
    enabled = data.get("engine_context", False)
    if type(enabled) is not bool:
        raise ValueError("El permiso de incluir extractos debe ser verdadero o falso.")
    if enabled and not ((clean["repo"] or clean["card"]) and _plain_excerpt(clean["body"], 400)):
        raise ValueError("Para incluir un extracto, añade texto y vincula un repositorio o una ficha.")
    return {**clean, "tags": list(tags.values()), "archived": data["archived"], "engine_context": enabled}


def _excerpt(body, words):
    line = " ".join(body.split())
    hits = [folded(line).find(word) for word in words]
    at = max(0, min((n for n in hits if n >= 0), default=0) - 40)
    return ("…" if at else "") + line[at:at + 200] + ("…" if at + 200 < len(line) else "")


class Knowledge:
    def __init__(self, service):
        self.s = service

    def _all(self):
        # Cards and knowledge use distinct event types and identifiers.
        docs = {}
        for event in self.s.log.all():
            if event.get("type") not in ("knowledge.created", "knowledge.updated"):
                continue
            key = event.get("ficha", "")
            data = event.get("data") or {}
            if event["type"] == "knowledge.created":
                if key in docs:
                    continue
                try:
                    fields = _clean({**DEFAULTS, **data["fields"]})
                except (TypeError, ValueError, KeyError):
                    continue
                docs[key] = {**fields, "id": key, "rev": 0, "conflicts": [], "creator": event["author"]}
            elif key in docs:
                doc = docs[key]
                changes = data.get("changes", {})
                before = data.get("before", {})
                resolution = data.get("resolve", "")
                if resolution:
                    doc["conflicts"] = [c for c in doc["conflicts"] if c["id"] != resolution]
                accepted, clashes = {}, {}
                for field, value in changes.items():
                    if field not in DEFAULTS or doc[field] == value:
                        continue
                    if field in before and before[field] == doc[field]:
                        accepted[field] = value
                    else:
                        clashes[field] = value
                try:
                    doc.update(_clean({**doc, **accepted}))
                except (TypeError, ValueError, KeyError):
                    clashes.update(accepted)
                if clashes:
                    doc["conflicts"].append({"id": event["id"], "author": event["author"], "proposed": clashes})
            else:
                continue
            doc = docs[key]
            doc["rev"] += 1
            doc["updated"] = event["ts"]
            doc["author"] = event["author"]
        return docs

    def get(self, key):
        doc = self._all().get(key)
        if doc is None:
            raise NotFound("El documento no está disponible.")
        return doc

    def _fields(self, data):
        result = _clean(data)
        card = result["card"]
        if card and card not in self.s._cards():
            match = next((c["id"] for c in self.s._cards().values() if c["record"].get("ticket", "").casefold() == card.casefold()), "")
            if not match:
                raise ValueError("Selecciona una ficha existente.")
            result["card"] = match
        return result

    def create(self, data):
        if not isinstance(data, dict) or set(data) - DEFAULTS.keys():
            raise ValueError("Campos de documento desconocidos.")
        fields = self._fields({**DEFAULTS, **data})
        key = "doc-" + uuid.uuid4().hex
        with self.s._lock:
            self.s.log.append(key, "knowledge.created", {"fields": fields})
            return self.get(key)

    def update(self, key, data):
        if not isinstance(data, dict) or set(data) - (DEFAULTS.keys() | {"rev", "resolve"}):
            raise ValueError("Campos de documento desconocidos.")
        with self.s._lock:
            doc = self.get(key)
            if type(data.get("rev")) is not int or doc["rev"] != data["rev"]:
                raise Conflict("Otra persona ha actualizado el documento. Revisa la versión del equipo antes de guardar.", [], doc)
            clean = self._fields({**doc, **data})
            changes = {k: v for k, v in clean.items() if doc[k] != v}
            resolve = data.get("resolve", "")
            if resolve and resolve not in {c["id"] for c in doc["conflicts"]}:
                raise ValueError("La propuesta ya se revisó.")
            if changes or resolve:
                self.s.log.append(key, "knowledge.updated", {"changes": changes, "before": {k: doc[k] for k in changes},
                                                           "resolve": resolve})
            return self.get(key)

    def list(self, query=None):
        query = query or {}
        words = folded(str(query.get("q", ""))).split()
        docs = list(self._all().values())
        state = str(query.get("archived", "")).lower()
        visible = [d for d in docs if state == "all" or d["archived"] == (state in ("true", "1"))]
        category = folded(str(query.get("category", "")))
        tag = folded(str(query.get("tag", "")))
        repo = folded(str(query.get("repo", "")))
        card = str(query.get("card", ""))
        cards = self.s._cards()
        def matches(d):
            if (category and folded(d["category"]) != category) or (repo and folded(d["repo"]) != repo):
                return False
            if (card and d["card"] != card) or (tag and tag not in {folded(t) for t in d["tags"]}):
                return False
            related = cards.get(d["card"], {}).get("record", {})
            haystack = folded(" ".join([d["title"], d["body"], d["url"], d["category"], d["repo"], d["card"],
                                       related.get("ticket", ""), related.get("title", ""), *d["tags"]]))
            return all(word in haystack for word in words)
        items = [{**d, "excerpt": _excerpt(d["body"], words)} for d in visible if matches(d)]
        items.sort(key=lambda d: (not all(w in folded(d["title"]) for w in words), -d["updated"], d["id"]))
        return {"items": items, "categories": sorted({d["category"] for d in visible if d["category"]}, key=folded),
                "tags": sorted({t for d in visible for t in d["tags"]}, key=folded)}

    def context(self, repo="", card=""):
        docs = [d for d in self._all().values() if not d["archived"] and
                ((card and d["card"] == card) or (not d["card"] and repo and folded(repo) == folded(d["repo"])))]
        docs.sort(key=lambda d: (d["card"] != card, -d["updated"], d["id"]))
        return [{k: d[k] for k in ("id", "title", "url", "category", "repo", "card")} |
                {"excerpt": _excerpt(d["body"], [])} for d in docs[:8]]

    def engine_context(self, repo="", card=""):
        """Up to three opted-in excerpts, specific to this card before general repo guidance."""
        matches = []
        for doc in self._all().values():
            if not doc.get("engine_context") or doc["archived"] or doc["conflicts"]:
                continue
            if doc["card"] and doc["card"] != card:
                continue
            if doc["repo"] and (not repo or folded(doc["repo"]) != folded(repo)):
                continue
            if not (doc["card"] or doc["repo"]):
                continue
            matches.append(doc)
        matches.sort(key=lambda doc: (not bool(doc["card"]), -doc["updated"], doc["id"]))
        return [{"id": doc["id"], "rev": doc["rev"], "title": _plain_excerpt(doc["title"], 100) or "Documento",
                 "excerpt": _plain_excerpt(doc["body"], 400)} for doc in matches[:3]]
