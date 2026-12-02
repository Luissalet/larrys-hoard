"""Pull requests on Bitbucket Server / Data Center over REST 1.0. Same surface as the GitHub connector.

``api`` is the REST root, ``https://HOST[/context]/rest/api/1.0``; ``repo`` is ``PROJECT/slug``.
Checks are the build statuses the CI server publishes for a commit (``/rest/build-status/1.0``).
An HTTP access token alone goes as Bearer; with the user name, as basic auth.
"""
from __future__ import annotations

import re
import urllib.error
import urllib.request
from urllib.parse import quote

from ._http import ConnectorError, auth_header, call


class Bitbucket:
    kind = "bitbucket"

    def __init__(self, api: str, repo: str, token: str = "", user: str = ""):
        self.api = api.rstrip("/")
        self.root = re.sub(r"/rest/api/[\d.]+$", "", self.api)
        self.repo = repo.strip("/")
        self.project, _, self.slug = self.repo.partition("/")
        # with a user name it is basic auth, which this server takes for a password and for an access token alike
        self.headers = auth_header(token, user)

    # -- plumbing ---------------------------------------------------------------
    def _api(self, method: str, path: str, body=None):
        return call(method, f"{self.api}/projects/{quote(self.project)}/repos/{quote(self.slug)}{path}", body, self.headers)

    def _pages(self, path: str, limit: int = 200) -> list[dict]:
        out, start = [], 0
        while len(out) < limit:
            page = self._api("GET", f"{path}{'&' if '?' in path else '?'}limit=50&start={start}")
            out.extend(page.get("values") or [])
            if page.get("isLastPage", True) or page.get("nextPageStart") is None:
                break
            start = page["nextPageStart"]
        return out

    def whoami(self) -> str:
        """The server names the authenticated user in a response header of any call."""
        req = urllib.request.Request(f"{self.api}/application-properties", headers={"Accept": "application/json", **self.headers})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.headers.get("X-AUSERNAME", "") or ""
        except urllib.error.HTTPError as e:
            raise ConnectorError(f"{e.code}: {e.reason}", e.code)
        except (urllib.error.URLError, OSError) as e:
            raise ConnectorError(f"Sin respuesta de {self.api.split('/')[2]}: {e}")

    @staticmethod
    def _ref(branch: str) -> str:
        return branch if branch.startswith("refs/") else "refs/heads/" + branch

    @staticmethod
    def _full(ref: dict) -> str:
        repo = ref.get("repository") or {}
        return f"{(repo.get('project') or {}).get('key', '')}/{repo.get('slug', '')}"

    def _mergeable(self, pr: dict) -> str:
        if pr.get("state") != "OPEN":
            return "unknown"
        try:
            m = self._api("GET", f"/pull-requests/{pr['id']}/merge")
        except ConnectorError:
            return "unknown"
        if m.get("conflicted"):
            return "dirty"
        try:   # commits the base has and the branch lacks: the branch is behind
            behind = self._api("GET", "/compare/commits?from=" + quote(pr["toRef"]["id"], safe="") + "&to=" + quote(pr["fromRef"]["id"], safe="") + "&limit=1")
            if behind.get("values"):
                return "behind"
        except ConnectorError:
            pass
        return "clean" if m.get("canMerge") else "blocked"

    def _flat(self, pr: dict, with_state: bool = True) -> dict:
        state = {"OPEN": "open", "MERGED": "merged", "DECLINED": "closed"}.get(pr.get("state", ""), "")
        links = ((pr.get("links") or {}).get("self") or [{}])
        merge_sha = ((pr.get("properties") or {}).get("mergeCommit") or {}).get("id", "")
        if state == "merged" and not merge_sha:
            merge_sha = self._merge_commit(pr["id"])
        return {"number": pr["id"], "url": links[0].get("href", ""), "title": pr.get("title", ""),
                "relevo_operations": re.findall(r"<!-- relevo:([a-f0-9]{32}) -->", pr.get("description") or ""),
                "merge_sha": merge_sha, "head_repo": self._full(pr["fromRef"]), "base_repo": self._full(pr["toRef"]),
                "state": state, "branch": pr["fromRef"].get("displayId", ""), "head": pr["fromRef"].get("latestCommit", ""),
                "base": pr["toRef"].get("displayId", ""), "author": ((pr.get("author") or {}).get("user") or {}).get("name", ""),
                "mergeable_state": self._mergeable(pr) if with_state else "unknown", "version": pr.get("version", 0)}

    def _merge_commit(self, number: int) -> str:
        try:
            for act in self._pages(f"/pull-requests/{number}/activities", 100):
                if act.get("action") == "MERGED":
                    return (act.get("commit") or {}).get("id", "")
        except ConnectorError:
            pass
        return ""

    # -- pull requests ----------------------------------------------------------
    def find(self, branch: str, base: str = "") -> dict | None:
        prs = self._pages("/pull-requests?state=ALL&direction=OUTGOING&order=NEWEST&at=" + quote(self._ref(branch), safe=""))
        prs = [p for p in prs if p["fromRef"].get("displayId") == branch and (not base or p["toRef"].get("displayId") == base)]
        return self._flat(prs[0]) if prs else None

    def open(self, branch: str, base: str, title: str, body: str) -> dict:
        repo = {"slug": self.slug, "project": {"key": self.project}}
        pr = self._api("POST", "/pull-requests", {"title": title, "description": body,
                                                  "fromRef": {"id": self._ref(branch), "repository": repo},
                                                  "toRef": {"id": self._ref(base), "repository": repo}})
        return self._flat(pr)

    def get(self, number: int) -> dict:
        return self._flat(self._api("GET", f"/pull-requests/{number}"))

    def list_open(self) -> list[dict]:
        return [self._flat(p) for p in self._pages("/pull-requests?state=OPEN", 50)]

    def checks(self, sha: str) -> dict:
        builds, start = [], 0
        while True:
            page = call("GET", f"{self.root}/rest/build-status/1.0/commits/{sha}?limit=50&start={start}", None, self.headers)
            builds.extend(page.get("values") or [])
            if page.get("isLastPage", True) or page.get("nextPageStart") is None:
                break
            start = page["nextPageStart"]
        latest: dict[str, dict] = {}
        for b in sorted(builds, key=lambda b: b.get("dateAdded", 0)):   # the last report of each job wins
            latest[b.get("key") or b.get("name") or ""] = b
        states = [b.get("state", "") for b in latest.values()]
        final = ("failure" if any(s in ("FAILED", "CANCELLED") for s in states)
                 else "success" if states and all(s == "SUCCESSFUL" for s in states) else "pending")
        return {"state": final,
                "detail": "; ".join(f"{b.get('name') or b.get('key')}: {b.get('description') or b.get('state', '').lower()}" for b in latest.values())[:600],
                "log": "\n".join(b.get("log") or "" for b in latest.values())[-4000:],
                "url": next((b["url"] for b in latest.values() if b.get("url")), "")}

    def reviews(self, number: int) -> dict:
        pr = self._api("GET", f"/pull-requests/{number}")
        people = (pr.get("reviewers") or []) + (pr.get("participants") or [])
        name = lambda p: (p.get("user") or {}).get("name", "?")
        return {"approved": sorted({name(p) for p in people if p.get("status") == "APPROVED"}),
                "changes": sorted({name(p) for p in people if p.get("status") == "NEEDS_WORK"})}

    def review(self, number: int, event: str, body: str = "") -> None:
        if body:
            self._api("POST", f"/pull-requests/{number}/comments", {"text": body})
        if event == "APPROVE":
            self._api("POST", f"/pull-requests/{number}/approve", {})
        elif event == "REQUEST_CHANGES":
            who = self.whoami()
            self._api("PUT", f"/pull-requests/{number}/participants/{quote(who)}", {"user": {"name": who}, "approved": False, "status": "NEEDS_WORK"})

    def merge(self, number: int, method: str = "merge", *, sha: str) -> dict:
        pr = self._api("GET", f"/pull-requests/{number}")
        if pr["fromRef"].get("latestCommit") != sha:
            raise ConnectorError("409: la revisión de la PR ha cambiado.", 409)
        strategy = {"merge": "no-ff", "squash": "squash", "rebase": "rebase-no-ff"}.get(method, "")
        done = self._api("POST", f"/pull-requests/{number}/merge?version={pr.get('version', 0)}", {"strategyId": strategy} if strategy and method != "merge" else {})
        merged = done.get("state") == "MERGED"
        return {"merged": merged, "sha": ((done.get("properties") or {}).get("mergeCommit") or {}).get("id", "") or (self._merge_commit(number) if merged else "")}


__all__ = ["Bitbucket", "ConnectorError"]
