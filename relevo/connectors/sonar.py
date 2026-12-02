"""Open issues of a project on a SonarQube server, as normalized findings. Read only."""
from __future__ import annotations

import base64
from urllib.parse import quote

from ..core import findings as F
from ._http import ConnectorError, call

SEVERITY = {"BLOCKER": "critical", "CRITICAL": "high", "MAJOR": "medium", "MINOR": "low", "INFO": "info",
            "HIGH": "high", "MEDIUM": "medium", "LOW": "low"}


class Sonar:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        # a user token goes as the user name of basic auth, with an empty password
        self.headers = {"Authorization": "Basic " + base64.b64encode(f"{token}:".encode()).decode()} if token else {}

    def valid(self) -> bool:
        return bool(call("GET", f"{self.url}/api/authentication/validate", None, self.headers).get("valid"))

    def issues(self, project: str, branch: str = "", limit: int = 2000) -> list[dict]:
        out, page = [], 1
        while len(out) < limit:
            q = f"componentKeys={quote(project)}&resolved=false&ps=500&p={page}" + (f"&branch={quote(branch)}" if branch else "")
            data = call("GET", f"{self.url}/api/issues/search?{q}", None, self.headers)
            batch = data.get("issues") or []
            for i in batch:
                comp = i.get("component") or ""        # "<project key>:<path>", and the key may itself contain colons
                file = comp[len(project) + 1:] if comp.startswith(project + ":") else comp.rsplit(":", 1)[-1]
                sev = i.get("severity") or next((x.get("severity") for x in i.get("impacts") or []), "")
                out.append(F.make("sonar", i.get("rule", ""), SEVERITY.get(str(sev).upper(), "medium"), (i.get("message") or "")[:300],
                                  file, i.get("line") or 0, anchor=i.get("key", "")))
            total = (data.get("paging") or {}).get("total", data.get("total", 0))
            if not batch or len(out) >= total:
                break
            page += 1
        return out


__all__ = ["Sonar", "ConnectorError"]
