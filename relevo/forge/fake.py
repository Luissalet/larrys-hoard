"""A stand-in for Jira and for a GitHub-style forge, to try the whole chain with nothing corporate.

It speaks the small subset of both REST APIs that the connectors use. Pull
requests are real: the repositories are bare git repositories on disk, merges
are real merges, and the "CI" really runs the checks of the pushed commit.
The token sent as ``Bearer`` is taken as the user name.
"""
from __future__ import annotations

from html import escape
import hashlib
import io
from datetime import date
import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

TRANSITIONS = ["To Do", "In Progress", "In Review", "Done"]


def _rm(path) -> None:
    def retry(fn, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        fn(p)
    shutil.rmtree(path, onerror=retry)


def _git(cwd, *args, check=True) -> str:
    p = subprocess.run(["git", "-C", str(cwd), "-c", "user.name=Forja", "-c", "user.email=forja@example.test",
                        "-c", "commit.gpgsign=false", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip())
    return p.stdout.strip() if p.returncode == 0 else ""


class Forge:
    def __init__(self, root, ci_command: list[str] | None = None):
        self.root = Path(root)
        self.remotes = self.root / "remotes"
        self.remotes.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "forja.json"
        self.lock = threading.RLock()
        self.ci_command = ci_command or [sys.executable, "-m", "unittest", "discover", "-q"]
        self.ci: dict[str, dict] = {}
        self.merge_cache: dict[tuple, str] = {}
        try:
            self.state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.state = {"issues": {}, "seq": {}, "prs": {}, "reviews": {}}

    def save(self) -> None:
        self.path.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")

    # -- tickets -------------------------------------------------------------
    def issue(self, key: str) -> dict:
        i = self.state["issues"].get(key)
        if not i:
            raise KeyError(f"Issue {key} does not exist")
        return {"key": key, "fields": {"summary": i["summary"], "description": i.get("description", ""),
                                       "status": {"name": i["status"]}, "issuetype": {"name": i.get("type", "Story")},
                                       "assignee": {"name": i["assignee"], "displayName": i["assignee"]} if i.get("assignee") else None}}

    def create_issue(self, fields: dict, key: str = "") -> str:
        with self.lock:
            project = (fields.get("project") or {}).get("key") or "DEMO"
            if not key:
                n = self.state["seq"].get(project, 100) + 1
                self.state["seq"][project] = n
                key = f"{project}-{n}"
            self.state["issues"][key] = {"summary": fields.get("summary", ""), "description": fields.get("description", ""),
                                         "status": "To Do", "assigned_on": date.today().isoformat(), "type": (fields.get("issuetype") or {}).get("name", "Story"),
                                         "assignee": (fields.get("assignee") or {}).get("name", ""), "comments": []}
            self.save()
            return key

    # -- repositories ----------------------------------------------------------
    def bare(self, repo: str) -> Path:
        p = self.remotes / (repo.split("/")[-1] + ".git")
        if not p.exists():
            raise KeyError(f"Repository {repo} does not exist")
        return p

    def sha(self, repo: str, ref: str) -> str:
        return _git(self.bare(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{ref}", check=False)

    def _try_merge(self, repo: str, base: str, head: str, push: bool = False, message: str = "", expected_head: str = "") -> str:
        """Returns "clean", "dirty" (conflicts) or, with push, the merge commit."""
        tmp = Path(tempfile.mkdtemp(prefix="forja-"))
        try:
            _git(tmp, "clone", "-q", "--shared", "--branch", base, str(self.bare(repo)), "w")
            w = tmp / "w"
            _git(w, "fetch", "-q", "origin", head)
            if expected_head and _git(w, "rev-parse", "FETCH_HEAD") != expected_head:
                raise ValueError("Ha cambiado la cabeza de la PR.")
            p = subprocess.run(["git", "-C", str(w), "-c", "user.name=Forja", "-c", "user.email=forja@example.test",
                                "-c", "commit.gpgsign=false", "merge", "--no-ff", "-m", message or f"Merge {head} into {base}", "FETCH_HEAD"],
                               capture_output=True, text=True)
            if p.returncode:
                return "dirty"
            if push:
                _git(w, "push", "-q", "origin", f"HEAD:refs/heads/{base}")
                return _git(w, "rev-parse", "HEAD")
            return "clean"
        finally:
            _rm(tmp)

    def pr_view(self, repo: str, number: int) -> dict:
        pr = self.state["prs"][repo][str(number)]
        head = pr.get("head_sha_at_merge") or self.sha(repo, pr["head"])
        base_sha = self.sha(repo, pr["base"])
        state = "unknown"
        if pr["state"] == "open" and head and base_sha:
            key = (repo, base_sha, head)
            if key not in self.merge_cache:
                behind = subprocess.run(["git", "-C", str(self.bare(repo)), "merge-base", "--is-ancestor", base_sha, head],
                                        capture_output=True).returncode != 0
                merge = self._try_merge(repo, pr["base"], pr["head"])
                self.merge_cache[key] = "dirty" if merge == "dirty" else "behind" if behind else "clean"
            state = self.merge_cache[key]
            if state == "clean" and self.status(repo, head)["state"] != "success":
                state = "unstable"
        return {"number": number, "html_url": f"{self.url}pr/{repo.split('/')[-1]}/{number}", "title": pr["title"], "body": pr["body"],
                "state": pr["state"], "merged": pr.get("merged", False), "user": {"login": pr["user"]},
                "head": {"ref": pr["head"], "sha": head, "repo": {"full_name": repo}},
                "base": {"ref": pr["base"], "sha": base_sha, "repo": {"full_name": repo}},
                "merge_commit_sha": pr.get("merge_sha", ""), "mergeable_state": state}

    # -- checks: really run on the pushed commit -------------------------------
    def status(self, repo: str, sha: str) -> dict:
        key = f"{repo}@{sha}"
        with self.lock:
            run = self.ci.get(key)
            if run is None:
                run = self.ci[key] = {"state": "pending", "description": "En cola", "log": ""}
                threading.Thread(target=self._run_ci, args=(repo, sha, run), daemon=True).start()
        return {"state": run["state"], "statuses": [{"context": "ci/pruebas", "state": run["state"], "description": run["description"],
                                                      "log": run["log"], "target_url": f"{self.url}ci/{sha[:10]}"}]}

    def _run_ci(self, repo: str, sha: str, run: dict) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="forja-ci-"))
        try:
            raw = subprocess.run(["git", "-C", str(self.bare(repo)), "archive", "--format=zip", sha], capture_output=True, check=True).stdout
            zipfile.ZipFile(io.BytesIO(raw)).extractall(tmp)
            p = subprocess.run(self.ci_command, cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            out = (p.stdout + "\n" + p.stderr).strip()
            run.update(state="success" if p.returncode == 0 else "failure", log=out[-4000:],
                       description="Pruebas en verde" if p.returncode == 0 else "Pruebas fallidas: " + (out.splitlines() or ["?"])[-1][:120])
        except Exception as e:
            run.update(state="error", description=f"No se pudo ejecutar: {e}"[:200])
        finally:
            _rm(tmp)


class Handler(BaseHTTPRequestHandler):
    server: "Server"

    def log_message(self, *a):
        pass

    def reply(self, code: int, value) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("X-AUSERNAME", getattr(self, "_user", "") or "anonymous")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _go(self, method: str) -> None:
        f: Forge = self.server.forge
        url = urlsplit(self.path)
        path, q = unquote(url.path), {k: v[0] for k, v in parse_qs(url.query).items()}
        n = int(self.headers.get("Content-Length", "0") or 0)
        page = re.fullmatch(r"/pr/([\w.-]+)/(\d+)(/artefacto)?", path)
        if page:
            try:
                with f.lock:
                    self.pr_page(f, method, page, n)
            except (ValueError, KeyError, RuntimeError) as error:
                self.send_error(409, "PR unavailable", str(error))
            return
        body = json.loads(self.rfile.read(n)) if n else {}
        scheme, _, secret = self.headers.get("Authorization", "").partition(" ")
        user = (secret or "anon").strip()
        if scheme.lower() == "basic":            # user:token, as the self-hosted flavour is usually called
            try:
                user = base64.b64decode(secret).decode("utf-8").partition(":")[0] or "anon"
            except ValueError:
                user = "anon"
        self._user = user
        try:
            with f.lock:
                out = self.route(f, method, path, q, body, user)
            self.reply(*out) if isinstance(out, tuple) else self.reply(200, out)
        except KeyError as e:
            self.reply(404, {"message": str(e).strip("'\"")})
        except (ValueError, RuntimeError) as e:
            self.reply(422, {"message": str(e)[:300]})

    def pr_page(self, f, method, match, size):
        alias, number, artifact = match.groups()
        repos = [r for r in f.state["prs"] if r.split("/")[-1] == alias and number in f.state["prs"][r]]
        if len(repos) != 1:
            self.send_error(404)
            return
        repo = repos[0]
        view = f.pr_view(repo, int(number))
        head = view["head"]["sha"]
        checks = f.status(repo, head)
        decisions = {}
        for review in f.state["reviews"].get(f"{repo}#{number}", []):
            login = review["user"]["login"].casefold()
            if login not in ("anon", view["user"]["login"].casefold()) and review.get("commit_id") == head and review["state"] in ("APPROVED", "CHANGES_REQUESTED"):
                decisions[login] = review["state"]
        approved = [name for name, decision in decisions.items() if decision == "APPROVED"]
        ready = (view["state"] == "open" and approved and "CHANGES_REQUESTED" not in decisions.values()
                 and checks["state"] == "success" and view["mergeable_state"] == "clean")
        if method == "POST" and not artifact:
            if self.headers.get("Origin", "").rstrip("/") != f.url.rstrip("/") or size > 1024:
                self.send_error(403)
                return
            params = parse_qs(self.rfile.read(size).decode())
            if not ready or params.get("sha") != [head]:
                raise ValueError("Actualiza la página y verifica el SHA, la aprobación externa y las pruebas.")
            result = self.route(f, "PUT", f"/repos/{repo}/pulls/{number}/merge", {}, {"sha": head}, "demo")
            if not isinstance(result, dict) or not result.get("merged"):
                raise ValueError("La forja no pudo fusionar la PR.")
            self.send_response(303)
            self.send_header("Location", match[0])
            self.end_headers()
            return
        if method != "GET":
            self.send_error(405)
            return
        content = b""
        if alias == "demo-utils" and view["merged"]:
            revision = view["merge_commit_sha"]
            manifest = _git(f.bare(repo), "show", f"{revision}:pyproject.toml", check=False)
            if 'version = "1.6.0"' in manifest:
                blob = subprocess.run(["git", "-C", str(f.bare(repo)), "show", f"{revision}:demo_utils/__init__.py"], capture_output=True)
                if blob.returncode == 0:
                    content = blob.stdout
        if artifact:
            if not content:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="demo_utils-1.6.0.py"')
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        title = escape(view["title"])
        html = f"""<!doctype html><html lang="es"><meta charset="utf-8"><title>PR #{number} · {title}</title>
        <main><p>Forja local de demostración · {escape(repo)}</p><h1>PR #{number} · {title}</h1>
        <p>Cabeza: {escape(view["head"]["ref"])} · <code>{head}</code></p><p>Base: {escape(view["base"]["ref"])} · <code>{view["base"]["sha"]}</code></p>
        <p>Estado: {"Fusionada" if view["merged"] else escape(view["state"])} · {escape(view["mergeable_state"])}</p>
        <p>Aprobación externa del SHA actual: {escape(", ".join(approved) or "Pendiente")}</p>
        <p>Checks: {escape(checks["state"])} · {escape(checks["statuses"][0]["description"])}</p>"""
        if view["state"] == "open":
            html += f'<form method="post"><input type="hidden" name="sha" value="{head}"><button {"" if ready else "disabled"}>Fusionar esta PR</button></form><p>Las aprobaciones se registran en Fusiones desde el otro puesto. Actualiza esta página para consultar el resultado.</p>'
        if content:
            html += f'<h2>Fuente de la versión demo 1.6.0</h2><p>Extraída del commit de fusión <code>{view["merge_commit_sha"]}</code>. SHA-256 <code>{hashlib.sha256(content).hexdigest()}</code>.</p><a href="{match[0]}/artefacto">Descargar módulo de la librería</a>'
        data = (html + "</main></html>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self): self._go("GET")
    def do_POST(self): self._go("POST")
    def do_PUT(self): self._go("PUT")

    # ---- the second forge flavour (REST 1.0, PROJECT/slug, build statuses): same repositories, same rules.
    def _flavour2(self, f: Forge, method: str, path: str, q: dict, body: dict, user: str):
        st = f.state
        if path == "/rest/api/1.0/application-properties":
            return {"version": "8.19.0", "displayName": "Forja de pruebas"}
        m = re.fullmatch(r"/rest/build-status/1\.0/commits/([0-9a-f]+)", path)
        if m:
            sha = m.group(1)
            repo = next((r for r in st["prs"] if subprocess.run(["git", "-C", str(f.bare(r)), "cat-file", "-e", sha + "^{commit}"],
                                                               capture_output=True).returncode == 0), None)
            if repo is None:
                return {"values": [], "isLastPage": True}
            s = f.status(repo, sha)["statuses"][0]
            state = {"success": "SUCCESSFUL", "failure": "FAILED", "error": "FAILED"}.get(s["state"], "INPROGRESS")
            return {"values": [{"state": state, "key": "ci-pruebas", "name": s["context"], "url": s["target_url"],
                                "description": s["description"], "log": s["log"], "dateAdded": int(time.time() * 1000)}], "isLastPage": True}
        m = re.fullmatch(r"/rest/api/1\.0/projects/([^/]+)/repos/([^/]+)/(.*)", path)
        if not m:
            raise KeyError("Not found")
        project, slug, rest = m.groups()
        repo = f"{project.lower()}/{slug}"
        f.bare(repo)
        prs = st["prs"].setdefault(repo, {})

        def show(number: int) -> dict:
            pr, view = prs[str(number)], f.pr_view(repo, number)
            last: dict[str, str] = {}
            for r in st["reviews"].get(f"{repo}#{number}", []):
                if r["state"] in ("APPROVED", "CHANGES_REQUESTED"):
                    last[r["user"]["login"]] = "APPROVED" if r["state"] == "APPROVED" else "NEEDS_WORK"
            ref = lambda name, sha: {"id": "refs/heads/" + name, "displayId": name, "latestCommit": sha,
                                     "repository": {"slug": slug, "project": {"key": project.upper()}}}
            return {"id": number, "version": pr.get("version", 0), "title": pr["title"], "description": pr["body"],
                    "state": "MERGED" if pr.get("merged") else "OPEN" if pr["state"] == "open" else "DECLINED",
                    "fromRef": ref(pr["head"], view["head"]["sha"]), "toRef": ref(pr["base"], view["base"]["sha"]),
                    "author": {"user": {"name": pr["user"]}}, "participants": [],
                    "reviewers": [{"user": {"name": u}, "status": s} for u, s in sorted(last.items())],
                    "links": {"self": [{"href": view["html_url"]}]},
                    "properties": {"mergeCommit": {"id": pr["merge_sha"]}} if pr.get("merge_sha") else {}}

        branch = lambda ref: ref.get("id", "").replace("refs/heads/", "")
        if rest == "pull-requests" and method == "POST":
            code, made = self.route(f, "POST", f"/repos/{repo}/pulls", {}, {"title": body.get("title", ""), "body": body.get("description", ""),
                                                                           "head": branch(body["fromRef"]), "base": branch(body["toRef"])}, user)
            return 201, show(made["number"])
        if rest == "pull-requests":
            want = {"OPEN": ("open",), "MERGED": ("closed",), "DECLINED": ("closed",)}.get(q.get("state", "OPEN").upper())
            at = q.get("at", "").replace("refs/heads/", "")
            hits = [int(n) for n, p in sorted(prs.items(), key=lambda x: -int(x[0]))
                    if (want is None or p["state"] in want) and (not at or p["head"] == at)]
            return {"values": [show(n) for n in hits], "isLastPage": True}
        if rest == "compare/commits":
            base, head = f.sha(repo, q.get("from", "").replace("refs/heads/", "")), f.sha(repo, q.get("to", "").replace("refs/heads/", ""))
            behind = bool(base and head) and subprocess.run(["git", "-C", str(f.bare(repo)), "merge-base", "--is-ancestor", base, head],
                                                            capture_output=True).returncode != 0
            return {"values": [{"id": base}] if behind else [], "isLastPage": True}
        m = re.fullmatch(r"pull-requests/(\d+)(?:/(merge|approve|comments|activities|participants/[^/]+))?", rest)
        if not m or m.group(1) not in prs:
            raise KeyError("Not found")
        number, sub = int(m.group(1)), m.group(2) or ""
        pr = prs[str(number)]
        if not sub:
            return show(number)
        if sub == "activities":
            return {"values": [{"action": "MERGED", "commit": {"id": pr["merge_sha"]}}] if pr.get("merge_sha") else [], "isLastPage": True}
        if sub == "merge" and method == "GET":
            state = f.pr_view(repo, number)["mergeable_state"]
            return {"canMerge": state == "clean", "conflicted": state == "dirty", "vetoes": [] if state == "clean" else [{"summaryMessage": state}]}
        if sub == "merge":
            if str(q.get("version", "")) != str(pr.get("version", 0)):
                return 409, {"errors": [{"message": "The pull request has changed since you last saw it."}]}
            out = self.route(f, "PUT", f"/repos/{repo}/pulls/{number}/merge", {}, {"sha": f.pr_view(repo, number)["head"]["sha"]}, user)
            return out if isinstance(out, tuple) else show(number)
        if sub == "comments":
            self.route(f, "POST", f"/repos/{repo}/pulls/{number}/reviews", {}, {"event": "COMMENT", "body": body.get("text", "")}, user)
            return 201, {"text": body.get("text", "")}
        event = "APPROVE" if sub == "approve" else "REQUEST_CHANGES" if body.get("status") == "NEEDS_WORK" else "COMMENT"
        self.route(f, "POST", f"/repos/{repo}/pulls/{number}/reviews", {}, {"event": event}, user)
        return {"user": {"name": user}, "status": "APPROVED" if event == "APPROVE" else "NEEDS_WORK"}

    def route(self, f: Forge, method: str, path: str, q: dict, body: dict, user: str):
        st = f.state
        if path == "/api/authentication/validate":
            return {"valid": user != "anon"}
        if path == "/api/issues/search":       # the analysis server: issues a test put in the state
            issues = [i for i in st.get("analysis", []) if i.get("project") == q.get("componentKeys")]
            page, size = int(q.get("p", 1)), int(q.get("ps", 100))
            return {"paging": {"total": len(issues)}, "issues": issues[(page - 1) * size: page * size]}
        if path.startswith(("/rest/api/1.0/", "/rest/build-status/1.0/")):
            return self._flavour2(f, method, path, q, body, user)
        if path == "/user":
            return {"login": user}
        if path == "/rest/api/2/myself":
            return {"name": user, "displayName": user}
        # ---- Jira
        if path == "/rest/api/2/search":
            jql = q.get("jql", "")
            who = re.search(r'assignee\s*=\s*"([^"]+)"', jql)
            owners = {who.group(1).casefold()} if who else set()
            if re.search(r'assignee\s*=\s*currentUser\(\)', jql, re.I):
                owners = {user.casefold()}
            group = re.search(r'assignee\s+in\s*\(([^)]+)\)', jql, re.I)
            if group:
                owners = {s.casefold() for s in re.findall(r'"([^"]+)"', group[1])}
            keys = [k for k, i in st["issues"].items() if (not owners or i.get("assignee", "").casefold() in owners)
                    and ("startOfDay()" not in jql or i.get("assigned_on") == date.today().isoformat())
                    and not ("!= Done" in jql and i["status"] == "Done")]
            return {"issues": [f.issue(k) for k in sorted(keys)]}
        required = st.get("required_fields") or {}      # {"customfield_1": "Equipo"}: lets a test behave like a strict Jira
        if path == "/rest/api/2/issue/createmeta":
            fields = {k: {"name": k.title(), "required": k in ("project", "summary", "issuetype")} for k in ("project", "summary", "issuetype", "description", "assignee")}
            fields.update({k: {"name": n, "required": True} for k, n in required.items()})
            return {"projects": [{"key": q.get("projectKeys", "DEMO"), "issuetypes": [{"name": q.get("issuetypeNames", "Story"), "fields": fields}]}]}
        if path == "/rest/api/2/issue" and method == "POST":
            sent = body.get("fields") or {}
            lacking = {k: f"{n} is required." for k, n in required.items() if not sent.get(k)}
            if lacking:
                return 400, {"errorMessages": [], "errors": lacking}
            return 201, {"key": f.create_issue(sent)}
        m = re.fullmatch(r"/rest/api/2/issue/([^/]+)(?:/(transitions|comment))?", path)
        if m:
            key, sub = m.groups()
            issue = st["issues"].get(key)
            if not issue:
                raise KeyError(f"Issue {key} does not exist")
            if sub is None:
                return f.issue(key)
            if sub == "transitions" and method == "GET":
                return {"transitions": [{"id": str(i), "name": s, "to": {"name": s}} for i, s in enumerate(TRANSITIONS) if s != issue["status"]]}
            if sub == "transitions":
                issue["status"] = TRANSITIONS[int(body["transition"]["id"])]
            else:
                issue["comments"].append({"author": user, "body": body.get("body", ""), "ts": time.time()})
            f.save()
            return 204 if sub == "transitions" else 201, {}
        # ---- forge
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/(.*)", path)
        if not m:
            raise KeyError("Not found")
        repo, rest = m.groups()
        f.bare(repo)
        prs = st["prs"].setdefault(repo, {})
        if rest == "pulls" and method == "POST":
            if not f.sha(repo, body["head"]) or not f.sha(repo, body["base"]):
                raise ValueError("head or base branch does not exist on the remote")
            if any(p["state"] == "open" and p["head"] == body["head"] and p["base"] == body["base"] for p in prs.values()):
                raise ValueError("A pull request already exists for this branch")
            number = st["seq"].get(repo, 0) + 1
            st["seq"][repo] = number
            prs[str(number)] = {"title": body.get("title", ""), "body": body.get("body", ""), "head": body["head"], "base": body["base"],
                                "state": "open", "user": user, "created": time.time()}
            f.save()
            return 201, f.pr_view(repo, number)
        if rest == "pulls":
            head = q.get("head", "").split(":")[-1]
            return [f.pr_view(repo, int(n)) for n, p in sorted(prs.items(), key=lambda x: -int(x[0]))
                    if (q.get("state", "open") == "all" or p["state"] == q.get("state", "open"))
                    and (not head or p["head"] == head) and (not q.get("base") or p["base"] == q["base"])]
        m = re.fullmatch(r"commits/([0-9a-f]+)/status", rest)
        if m:
            return f.status(repo, m.group(1))
        if re.fullmatch(r"commits/[0-9a-f]+/check-runs",rest):
            return {"total_count":0,"check_runs":[]}
        m = re.fullmatch(r"pulls/(\d+)(?:/(reviews|merge|update-branch))?", rest)
        if not m or m.group(1) not in prs:
            raise KeyError("Not found")
        number, sub = int(m.group(1)), m.group(2)
        pr, key = prs[str(number)], f"{repo}#{number}"
        if sub is None:
            return f.pr_view(repo, number)
        if sub == "reviews" and method == "GET":
            return st["reviews"].get(key, [])
        if method != ("POST" if sub == "reviews" else "PUT"):
            return 405, {"message": "Method not allowed"}
        if sub == "reviews":
            event = {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}.get(body.get("event", ""), "COMMENTED")
            if event == "APPROVED" and user.casefold() == pr["user"].casefold():
                raise ValueError("Can not approve your own pull request")
            st["reviews"].setdefault(key, []).append({"user": {"login": user}, "state": event, "commit_id": f.sha(repo, pr["head"]), "body": body.get("body", ""), "ts": time.time()})
            f.save()
            return 200, {}
        if pr["state"] != "open":
            raise ValueError("Pull request is not open")
        if sub == "update-branch":
            if f._try_merge(repo, pr["head"], pr["base"], push=True) == "dirty":
                raise ValueError("merge conflict between base and head")
            return 202, {}
        view = f.pr_view(repo, number)
        if body.get("sha") and body["sha"] != view["head"]["sha"]:
            return 409, {"message":"La revisión de la PR ha cambiado."}
        if view["mergeable_state"] == "dirty":
            return 405, {"message": "Pull Request is not mergeable"}
        sha = f._try_merge(repo, pr["base"], pr["head"], push=True, message=f"Merge pull request #{number} from {pr['head']}", expected_head=view["head"]["sha"])
        if sha == "dirty":
            return 405, {"message": "Pull Request is not mergeable"}
        pr.update(state="closed", merged=True, head_sha_at_merge=view["head"]["sha"], merge_sha=sha)
        f.save()
        return {"merged": True, "sha": sha}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False       # on Windows a reused port would let two forges answer in turns

    def handle_error(self, request, client_address):
        pass


def make_server(root, port: int = 0, ci_command: list[str] | None = None) -> Server:
    srv = Server(("127.0.0.1", port), Handler)
    srv.forge = Forge(root, ci_command)
    srv.url = srv.forge.url = f"http://127.0.0.1:{srv.server_port}/"
    return srv
