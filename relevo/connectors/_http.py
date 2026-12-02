"""Small JSON-over-HTTP helper for the connectors. Standard library only."""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request


class ConnectorError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def auth_header(token: str, user: str = "") -> dict:
    """A personal access token alone goes as Bearer; with a user it is basic auth (cloud API tokens)."""
    if not token:
        return {}
    if user:
        return {"Authorization": "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()}
    return {"Authorization": "Bearer " + token}


def call(method: str, url: str, body=None, headers: dict | None = None, timeout: float = 20):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Accept": "application/json", "Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw.decode("utf-8")) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8"))
            per_field = "; ".join(f"{k}: {v}" for k, v in detail["errors"].items()) if isinstance(detail.get("errors"), dict) else ""
            text = "; ".join(x for x in (detail.get("message") or "; ".join(detail.get("errorMessages") or []), per_field) if x) or str(detail)[:200]
        except Exception:
            text = e.reason
        raise ConnectorError(f"{e.code}: {text}", e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ConnectorError(f"Sin respuesta de {url.split('/')[2]}: {e}")
