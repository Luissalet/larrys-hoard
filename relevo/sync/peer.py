"""Second transport for the same event files: a teammate's Larry's Hoard over HTTP.

Used when the team has no shared folder. One person runs with ``--share`` and
the rest point at that address; events flow both ways.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit, quote


def pairing(invitation):
    parsed = urlsplit(invitation.strip())
    if (parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.path not in ("","/") or parsed.query
            or not re.fullmatch(r"sync=[A-Za-z0-9_-]{24,200}", parsed.fragment)):
        raise ValueError("Pega la invitación de sincronización del anfitrión, que contiene #sync=.")
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", "")), parsed.fragment[5:]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _call(url: str, key: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "X-Relevo-Sync-Key": key})
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=8) as r:
        return json.load(r)


def verify_pair(url, key):
    try:
        state = _call(f"{url}/api/sync/authors", key)
        if not isinstance(state, dict) or not isinstance(state.get("authors"),list):
            raise ValueError("La dirección no identifica un puesto de Larry's Hoard.")
    except urllib.error.HTTPError as exc:
        raise ValueError("El anfitrión rechazó la invitación de sincronización.") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ValueError("No se pudo conectar con el anfitrión.") from exc


def sync_once(service, url: str, key: str = "") -> dict:
    url = url.rstrip("/")
    log = service.log
    remote = {a["slug"]: a["last"] for a in _call(f"{url}/api/sync/authors", key)["authors"]}
    pulled = pushed = 0
    for author, last in remote.items():
        if author == log.slug:
            continue
        have = log.by_author(author)
        mine_last = have[-1]["seq"] if have else 0
        if last > mine_last:
            got = _call(f"{url}/api/sync/events?author={quote(author, safe='')}&after={mine_last}", key)["events"]
            pulled += log.ingest(author, got)
    for author in log.authors():                      # relay everything this side has and the peer lacks
        evs = [e for e in log.by_author(author) if e["seq"] > remote.get(author, 0)]
        chunk, size = [], 0
        for event in evs:
            event_size = len(json.dumps(event).encode())
            if chunk and (size + event_size > 4000000 or len(chunk) == 1000):
                pushed += _call(f"{url}/api/sync/events", key, {"author": author, "events": chunk}).get("stored", 0)
                chunk, size = [], 0
            chunk.append(event)
            size += event_size
        if chunk:
            pushed += _call(f"{url}/api/sync/events", key, {"author": author, "events": chunk}).get("stored", 0)
    return {"pulled": pulled, "pushed": pushed}


class Peer(threading.Thread):
    def __init__(self, service, url: str, key: str = "", interval: float = 4.0):
        super().__init__(daemon=True)
        self.service, self.url, self.key, self.interval = service, url, key, interval
        self._stopped = threading.Event()

    def stop(self):
        self._stopped.set()

    def run(self):
        while not self._stopped.is_set():
            try:
                res = sync_once(self.service, self.url, self.key)
                self.service.peer_status.update({"url": self.url, "ok": True, "at": time.time(), **res, "error": ""})
            except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
                self.service.peer_status.update({"url": self.url, "ok": False, "at": time.time(), "error": str(e)[:160]})
            self._stopped.wait(self.interval)
