"""Jira over its REST API (v2, Data Center and Cloud)."""
from __future__ import annotations

from urllib.parse import quote

from ._http import ConnectorError, auth_header, call
from ..core.identity import JiraOwner


def _literal(value):
    return '"' + value.replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"') + '"'


def _assigned_to(who):
    if not isinstance(who, JiraOwner):
        return "assignee = " + _literal(who)
    if who.account:
        return "assignee = currentUser()"
    names = list(dict.fromkeys(who.names))
    if len(names) == 1:
        return "assignee = " + _literal(names[0])
    return "assignee in (" + ", ".join(_literal(s) for s in names) + ")"


class Jira:
    def __init__(self, url: str, token: str = "", user: str = ""):
        self.url = url.rstrip("/")
        self.headers = auth_header(token, user)

    def _api(self, method: str, path: str, body=None):
        return call(method, f"{self.url}/rest/api/2{path}", body, self.headers)

    def current_account(self) -> dict:
        info = self._api("GET", "/myself")
        return {k: info[k] for k in ("accountId", "key", "name", "displayName") if isinstance(info.get(k), str)}

    def myself(self) -> str:
        me = self.current_account()
        return me.get("displayName") or me.get("name") or ""

    @staticmethod
    def _flat(issue: dict) -> dict:
        f = issue.get("fields") or {}
        who = f.get("assignee") or {}
        return {"ticket": issue.get("key", ""), "title": f.get("summary") or "", "details": f.get("description") or "",
                "status": (f.get("status") or {}).get("name", ""), "type": (f.get("issuetype") or {}).get("name", ""),
                "owner": who.get("displayName") or who.get("name") or "",
                "assignee": {k: who[k] for k in ("accountId", "key", "name", "displayName") if who.get(k)}}

    def mine(self, assignee: str | JiraOwner, project: str = "", jql: str = "") -> list[dict]:
        query = jql or (_assigned_to(assignee) + " AND statusCategory != Done" + (" AND project = " + _literal(project) if project else ""))
        results = []
        start = 0
        while True:
            page = self._api("GET", f"/search?startAt={start}&maxResults=100&fields=summary,description,status,issuetype,assignee&jql=" + quote(query))
            issues = page.get("issues", [])
            results.extend(self._flat(i) for i in issues)
            start += len(issues)
            if start >= page.get("total", start):
                return results
            if not issues or page.get("startAt", start - len(issues)) != start - len(issues):
                raise ConnectorError("Jira devolvió una página incompleta de asignaciones.")

    def assigned_today(self, assignee: str | JiraOwner, project: str = "", daily_jql: str = "") -> list[dict]:
        if daily_jql:
            return self.mine(assignee, project, daily_jql)
        query = _assigned_to(assignee) + " AND statusCategory != Done"
        if project:
            query += " AND project = " + _literal(project)
        if isinstance(assignee, JiraOwner):
            acct = assignee.account
            stable = acct.get("accountId") or acct.get("name") or acct.get("key")
            history = [stable] if stable else assignee.names
        else:
            history = [assignee]
        changes = ["assignee CHANGED TO " + _literal(name) + " AFTER startOfDay()" for name in dict.fromkeys(history)]
        query += " AND (created >= startOfDay() OR " + " OR ".join(changes) + ")"
        return self.mine(assignee, project, query)

    def get(self, key: str) -> dict:
        return self._flat(self._api("GET", f"/issue/{quote(key)}?fields=summary,description,status,issuetype,assignee"))

    def same_title(self, project: str, title: str) -> list[dict]:
        def literal(text):
            return '"' + text.replace('\\','\\\\').replace('"','\\"') + '"'
        query = "project = " + literal(project) + " AND summary ~ " + literal(title)
        return [i for i in self.mine("", jql=query) if i["title"].strip().casefold()==title.strip().casefold()]

    def create(self, project: str, title: str, details: str = "", issue_type: str = "Story", assignee: str | dict = "",
               extra: dict | None = None) -> str:
        fields = {"project": {"key": project}, "summary": title, "description": details, "issuetype": {"name": issue_type}}
        if assignee:
            fields["assignee"] = assignee if isinstance(assignee, dict) else {"name": assignee}
        fields.update(extra or {})
        return self._api("POST", "/issue", {"fields": fields})["key"]

    BASIC = ("project", "summary", "description", "issuetype", "assignee", "reporter")

    def missing_required(self, project: str, issue_type: str = "Story", provided=()) -> list[str] | None:
        """Fields this Jira demands on creation that Larry's Hoard would not send. ``None`` when Jira does not say."""
        try:
            meta = self._api("GET", f"/issue/createmeta?projectKeys={quote(project)}&issuetypeNames={quote(issue_type)}&expand=projects.issuetypes.fields")
            types = [t for p in meta.get("projects", []) for t in p.get("issuetypes", [])]
            fields = types[0].get("fields") if types else None
            if not isinstance(fields, dict):
                return None
        except (ConnectorError, AttributeError, TypeError):
            return None
        have = {*self.BASIC, *provided}
        return sorted(f"{f.get('name', k)} ({k})" for k, f in fields.items()
                      if isinstance(f, dict) and f.get("required") and not f.get("hasDefaultValue") and k not in have)

    def move(self, key: str, status: str) -> bool:
        """Moves the issue to ``status`` if a transition leads there. False when it is already there or none does."""
        for t in self._api("GET", f"/issue/{quote(key)}/transitions").get("transitions", []):
            if status.casefold() in (t.get("name", "").casefold(), (t.get("to") or {}).get("name", "").casefold()):
                self._api("POST", f"/issue/{quote(key)}/transitions", {"transition": {"id": t["id"]}})
                return True
        return False

    def comment(self, key: str, text: str) -> None:
        self._api("POST", f"/issue/{quote(key)}/comment", {"body": text})


__all__ = ["Jira", "ConnectorError"]


class BrowserJira(Jira):
    """Read-only connector for a user's interactive Jira sign-in on this workstation."""

    def __init__(self, url, data_dir):
        super().__init__(url)
        self.data_dir = data_dir

    def _api(self, method, path, body=None):
        import re
        from ..browser import pw
        resource = path.split("?", 1)[0]
        if method != "GET" or body is not None:
            raise ConnectorError("La conexión de Jira con navegador es de solo lectura.")
        if not re.fullmatch(r"/(?:myself|search|issue/[A-Za-z0-9_]+-[0-9]+|project/[A-Za-z0-9_]+)", resource):
            raise ConnectorError("Esta consulta de Jira no está disponible en modo de lectura.")
        return pw.read_jira_json(self.data_dir, self.url + "/rest/api/2" + path)

    def verify(self, project=""):
        who = self.myself()
        if not who:
            raise ConnectorError("Jira no ha identificado tu cuenta.")
        if project and self._api("GET", "/project/" + quote(project, safe="")).get("key") != project:
            raise ConnectorError("No se ha podido confirmar la lectura del proyecto configurado.")
        return "Sesión verificada: " + who + (" · proyecto " + project if project else "") + " · solo lectura."
