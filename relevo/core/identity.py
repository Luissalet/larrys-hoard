"""Identidades de asignación del puesto. No intervienen en permisos ni revisiones."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass


def normalized(value) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


def aliases(value) -> list[str]:
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, list) or len(value) > 20:
        raise ValueError("Escribe hasta 20 alias por fuente, uno por línea.")
    result, seen = [], set()
    for item in value:
        if not isinstance(item, str) or len(item) > 160 or any(ord(c) < 32 for c in item):
            raise ValueError("Cada alias debe ser un nombre o identificador en una sola línea.")
        key = normalized(item)
        if key and key not in seen:
            result.append(item.strip())
            seen.add(key)
    return result


@dataclass(frozen=True)
class JiraOwner:
    names: tuple[str, ...]
    account: dict
    pinned: str = ""

    def matches(self, issue: dict) -> bool:
        observed = issue.get("assignee") or {}
        # On live Jira, stable account identifiers disambiguate equal display names.
        if self.account and isinstance(observed, dict):
            for key in ("accountId", "key", "name"):
                if observed.get(key) and self.account.get(key):
                    return observed[key] == self.account[key]
        if self.pinned:
            ids = [observed.get(k) for k in ("accountId", "key", "name")] if isinstance(observed, dict) else []
            supplied = [v for v in ids if v] or [issue.get("owner")]
            return any(v == self.pinned for v in supplied)
        allowed = {normalized(s) for s in (*self.names, *self.account.values()) if normalized(s)}
        values = [issue.get("owner")]
        if isinstance(observed, dict):
            values += [observed.get(k) for k in ("accountId", "key", "name", "displayName")]
        return any(normalized(v) in allowed for v in values if normalized(v))


class Assignments:
    def __init__(self, author, settings):
        self.author = author
        self.planning = (author, *aliases(settings.get("planning_aliases", [])))
        self.jira_names = (author, *aliases(settings.get("jira_aliases", [])))
        self.jira_id = (settings.get("jira_id") or "").strip()

    def in_planning(self, owner) -> bool:
        key = normalized(owner)
        return bool(key) and any(key == normalized(name) for name in self.planning)

    def is_card_owner(self, name, planning=None):
        if normalized(name) == normalized(self.author):
            return True
        # Older cards kept the exact planning owner. This exception follows their provenance.
        source = (planning or {}).get("owner")
        return bool(source) and normalized(name) == normalized(source) and self.in_planning(source)

    def same_planning_owner(self, owner, card):
        name = card["record"]["owner"]
        return bool(normalized(owner)) and (normalized(owner) == normalized(name) or
               (self.is_card_owner(name, card.get("planning")) and self.in_planning(owner)))

    def jira(self, current=None) -> JiraOwner:
        account = {}
        if isinstance(current, dict):
            known = {normalized(name) for name in self.jira_names}
            ids = {k: current[k] for k in ("accountId", "key", "name", "displayName")
                   if isinstance(current.get(k), str) and current[k].strip()}
            verified = (self.jira_id in [ids.get(k) for k in ("accountId", "key", "name")]
                        if self.jira_id else any(normalized(v) in known for v in ids.values()))
            if verified:
                account = ids
        return JiraOwner((self.jira_id,) if self.jira_id else self.jira_names, account, self.jira_id)
