"""Pull requests on GitHub (github.com and GitHub Enterprise) over the REST API."""
from __future__ import annotations

import re
from urllib.parse import quote

from ._http import ConnectorError, auth_header, call


class GitHub:
    """``api`` is the API root: https://api.github.com, or https://HOST/api/v3 on GitHub Enterprise."""

    def __init__(self, api: str, repo: str, token: str = ""):
        self.api, self.repo = api.rstrip("/"), repo.strip("/")
        self.owner = self.repo.split("/")[0]
        self.headers = {**auth_header(token), "X-GitHub-Api-Version": "2022-11-28"}

    def whoami(self) -> str:
        return call("GET", f"{self.api}/user", None, self.headers).get("login", "")

    def _api(self, method: str, path: str, body=None):
        return call(method, f"{self.api}/repos/{self.repo}{path}", body, self.headers)

    @staticmethod
    def _flat(pr: dict) -> dict:
        return {"number": pr["number"], "url": pr.get("html_url", ""), "title": pr.get("title", ""),
                "relevo_operations": re.findall(r"<!-- relevo:([a-f0-9]{32}) -->", pr.get("body") or ""),
                "merge_sha": pr.get("merge_commit_sha") or "",
                "head_repo": (pr["head"].get("repo") or {}).get("full_name", ""),
                "base_repo": (pr["base"].get("repo") or {}).get("full_name", ""),
                "state": "merged" if pr.get("merged") else pr.get("state", ""), "branch": pr["head"]["ref"],
                "head": pr["head"]["sha"], "base": pr["base"]["ref"], "author": (pr.get("user") or {}).get("login", ""),
                "mergeable_state": pr.get("mergeable_state", "unknown")}

    def find(self, branch: str, base: str = "") -> dict | None:
        q = f"/pulls?state=all&head={quote(self.owner)}:{quote(branch)}" + (f"&base={quote(base)}" if base else "")
        prs = self._api("GET", q)
        prs = [p for p in prs if p["head"]["ref"] == branch and (not base or p["base"]["ref"] == base)]
        return self.get(prs[0]["number"]) if prs else None

    def open(self, branch: str, base: str, title: str, body: str) -> dict:
        return self._flat(self._api("POST", "/pulls", {"title": title, "head": branch, "base": base, "body": body}))

    def get(self, number: int) -> dict:
        return self._flat(self._api("GET", f"/pulls/{number}"))

    def list_open(self) -> list[dict]:
        return [self.get(p["number"]) for p in self._api("GET", "/pulls?state=open&per_page=50")]

    def checks(self, sha: str) -> dict:
        s = self._api("GET", f"/commits/{sha}/status")
        items = s.get("statuses") or []
        states = [s.get("state","pending")] if items else []
        labels = [f"{i.get('context')}: {i.get('description') or i.get('state')}" for i in items]
        url = next((i["target_url"] for i in items if i.get("target_url")), "")
        page = 1
        while True:
            runs = self._api("GET",f"/commits/{sha}/check-runs?filter=latest&per_page=100&page={page}").get("check_runs",[])
            for run in runs:
                conclusion = run.get("conclusion") if run.get("status")=="completed" else None
                state = "pending" if conclusion is None else "success" if conclusion in ("success","neutral","skipped") else "failure"
                states.append(state)
                labels.append(f"{run.get('name')}: {conclusion or 'pending'}")
                url = url or run.get("html_url","")
            if len(runs)<100:
                break
            page += 1
        final = "failure" if any(v in ("error","failure") for v in states) else "success" if states and all(v=="success" for v in states) else "pending"
        return {"state":final,"detail":"; ".join(labels)[:600],"log":"\n".join(i.get("log") or "" for i in items)[-4000:],"url":url}

    def reviews(self, number: int) -> dict:
        last: dict[str, str] = {}
        for r in self._api("GET", f"/pulls/{number}/reviews"):
            if r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                last[(r.get("user") or {}).get("login", "?")] = r["state"]
        return {"approved": sorted(u for u, s in last.items() if s == "APPROVED"),
                "changes": sorted(u for u, s in last.items() if s == "CHANGES_REQUESTED")}

    def review(self, number: int, event: str, body: str = "") -> None:
        self._api("POST", f"/pulls/{number}/reviews", {"event": event, "body": body})

    def update_branch(self, number: int) -> None:
        self._api("PUT", f"/pulls/{number}/update-branch", {})

    def merge(self, number: int, method: str = "merge", *, sha: str) -> dict:
        return self._api("PUT", f"/pulls/{number}/merge", {"merge_method": method, "sha": sha})


__all__ = ["GitHub", "ConnectorError"]
