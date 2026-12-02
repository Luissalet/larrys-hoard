"""Local HTTP server: the API of CONTRATO.md and the web interface."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import mimetypes
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ..core.service import Conflict, NotFound, Service
from ..core.change_review import Changed
from ..core import cards, rules
from ..sync.peer import Peer, pairing, verify_pair
from ..core.knowledge import Knowledge
from .guard import check_request

STATIC = Path(__file__).resolve().parent / "static"
MAX_REQUEST = 6_000_000


class Handler(BaseHTTPRequestHandler):
    server: "Server"

    def log_message(self, fmt, *args):
        pass

    def reply(self, code: int, value, typ: str = "application/json; charset=utf-8"):
        body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self, path: str, method: str) -> bool:
        refused = check_request(self.headers, self.server.hosts, shared=self.server.shared, key=self.server.key,
                                sync_key=getattr(self.server, "sync_key", ""), path=path, method=method, api=path.startswith("/api/"))
        if refused:
            self.reply(refused[0], {"error": refused[1]})
            return False
        return True

    def body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length > MAX_REQUEST:
            raise ValueError("Solicitud demasiado grande.")
        if not length:
            return {}
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("Se esperaba un objeto JSON.")
        return data

    def do_GET(self):
        url = urlsplit(self.path)
        path, q = unquote(url.path), {k: v[0] for k, v in parse_qs(url.query).items()}
        api = path.startswith("/api/")
        if not self.allowed(path, "GET"):
            return
        if path.startswith("/evidence/"):
            return self.evidence(path)
        if not api:
            return self.static(path)
        self.run(lambda: self.get(path, q))

    def do_POST(self):
        path = unquote(urlsplit(self.path).path)
        if not self.allowed(path, "POST"):
            return
        if self.headers.get_content_type() != "application/json":
            return self.reply(400, {"error": "La solicitud necesita JSON."})
        self.run(lambda: self.post(path, self.body()))

    def run(self, fn):
        try:
            out = fn()
            code = 200
            if isinstance(out, tuple):
                code, out = out
            self.reply(code, out)
        except Conflict as e:
            self.reply(409, {"error": str(e), "fields": e.fields, "card": e.card})
        except Changed as e:
            self.reply(409, {"error": str(e)})
        except rules.RulesConflict as e:
            self.reply(409, {"error": str(e), "current": e.current})
        except NotFound as e:
            self.reply(404, {"error": str(e)})
        except (ValueError, KeyError, TypeError) as e:
            self.reply(400, {"error": str(e)[:300]})
        except Exception as e:  # the server must stay up; the message says what failed
            self.reply(500, {"error": f"No se pudo completar la operación: {type(e).__name__}: {str(e)[:200]}"})

    def evidence(self, path: str):
        m = re.fullmatch(r"/evidence/([\w.-]+)/([\w.-]+\.png)", path)
        f = (self.server.service.team / "evidencias" / m.group(1) / m.group(2)) if m else None
        if not f or not f.is_file():
            return self.reply(404, {"error": "No existe esa captura."})
        self.reply(200, f.read_bytes(), "image/png")

    def static(self, path: str):
        if self.server.shared and path in ("/", "/index.html"):
            path = "/shared-reader.html"
        if path == "/larrys-hoard-portable.zip":
            from tempfile import TemporaryDirectory
            from ..setup_package import build_zip
            with TemporaryDirectory() as scratch:
                package = build_zip(Path(scratch) / "larrys-hoard-portable.zip")
                return self.reply(200, package.read_bytes(), "application/zip")
        if path == "/relevo-copilot.vsix":
            package = STATIC.parents[1] / "copilot" / "relevo-copilot.vsix"
            return self.reply(200,package.read_bytes(),"application/octet-stream")
        name = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (STATIC / name).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file():
            return self.reply(404, {"error": "Recurso desconocido."})
        self.reply(200, f.read_bytes(), (mimetypes.guess_type(f.name)[0] or "text/plain") + "; charset=utf-8")

    # -- routes --------------------------------------------------------------
    def get(self, path: str, q: dict):
        s: Service = self.server.service
        if self.server.shared and path == "/api/state":
            return shared_board(s, q.get("stamp", ""))
        if path == "/api/sharing":
            public = self.server.public_listener
            return {"enabled":bool(public), "read_url":public.invite if public else "",
                    "peer":self.server.peer_worker.url if self.server.peer_worker else ""}
        s.reload_profile()
        if path == "/api/vulns":
            from ..core import vulns
            return vulns.overview(s)
        if path == "/api/metrics":
            from ..core import metrics
            return metrics.summary(s, int(q.get("days", "30") or 30))
        if path == "/api/guide/doc":
            from ..core import guide
            return guide.section(q.get("id", ""))
        if path == "/api/guide/docs":
            from ..core import guide
            return {"items": [{"id": x["id"], "doc": x["doc"], "title": x["title"]} for x in guide.sections()]}
        if path == "/api/guide/setting":
            from ..core import guide
            return guide.profile_value(s, q.get("key", ""))
        if path == "/api/search":
            from ..core.search import search
            return search(s, q.get("q", ""))
        if path == "/api/rules":
            return rules.view(s)
        delivery = re.fullmatch(r"/api/cards/([^/]+)/delivery", path)
        if delivery:
            from ..core import coordinated
            return coordinated.view(s, delivery[1])
        if path == "/api/setup":
            if self.server.shared:
                return 403, {"error": "Abre el asistente desde tu propio puesto local."}
            from .. import setup
            return setup.initial(s)
        if path == "/api/templates":
            from ..core import local_templates
            return local_templates.listing(s)
        if path == "/api/team-start":
            if self.server.shared:
                return 403, {"error": "Abre el alta del equipo desde un puesto local."}
            from ..core import team_start
            return team_start.view(s)
        if path == "/api/knowledge/context":
            return {"items": Knowledge(s).context(q.get("repo", ""), q.get("card", ""))}
        if path == "/api/knowledge":
            return Knowledge(s).list(q)
        doc = re.fullmatch(r"/api/knowledge/([^/]+)", path)
        if doc:
            return Knowledge(s).get(doc[1])
        review = re.fullmatch(r"/api/cards/([^/]+)/changes", path)
        if review:
            proposal = s.chain.reviews.view(review[1], q.get("source","proposal"))
            if proposal.get("status") == "pending":
                proposal["running"] = proposal.get("running") or s.recovery._busy(review[1])
                claim = s._card(review[1]).get("workstation") or {}
                if claim and (claim.get("to") or claim.get("station") != s.recovery.station):
                    proposal["readonly_reason"] = "La revisión continúa en el puesto de " + (claim.get("to") or claim["actor"]) + "."
            return proposal
        if path == "/api/state":
            out = s.state(q.get("stamp", ""))
            if not out.get("unchanged"):
                out["shared"] = self.server.shared
                out["invite"] = self.server.invite if self.server.shared else ""
            return out
        if path == "/api/profile":
            return s.profile.public()
        if path == "/api/me":
            return s.me()
        if path == "/api/planning":
            return s.planning_rows()
        if path == "/api/daily":
            return s.daily(q.get("person", ""), float(q.get("hours", 24)))
        if path == "/api/sync/authors":
            return {"authors": [{"slug": a, "last": (s.log.by_author(a) or [{"seq": 0}])[-1]["seq"]} for a in s.log.authors()]}
        if path == "/api/sync/events":
            author = sync_author(q.get("author", ""))
            after = int(q.get("after", 0))
            return {"events": [e for e in s.log.by_author(author) if e["seq"] > after][:2000]}
        if path == "/api/connect":
            from ..core import connect
            return connect.overview(s)
        if path == "/api/merges":
            return s.merges()
        if path == "/api/engines":
            cur = s.engine()
            return {"engines": s.engine_list(), "current": cur["name"] if cur else "", "model": cur["model"] if cur else ""}
        m = re.fullmatch(r"/api/cards/([^/]+)/chain", path)
        if m:
            return {**s.chain.status(m.group(1)), "card": s.card(m.group(1))}
        m = re.fullmatch(r"/api/cards/([^/]+)", path)
        if m:
            return s.card(m.group(1))
        m = re.fullmatch(r"/api/cards/([^/]+)/texts", path)
        if m:
            return s.texts(m.group(1))
        raise NotFound("Recurso desconocido.")

    def post(self, path: str, d: dict):
        s: Service = self.server.service
        if path == "/api/sharing/sync-invite":
            public = self.server.public_listener
            if not public:
                raise ValueError("Inicia este puesto con Compartir en red para emitir invitaciones.")
            return {"invitation": public.sync_invite}
        if path == "/api/sharing/connect":
            return self.server.connect_peer(str(d.get("invitation", "")))
        if path == "/api/sharing/disconnect":
            return self.server.disconnect_peer()
        s.reload_profile()
        if path == "/api/recovery/stations":
            if self.server.shared:
                return 403, {"error": "Usa tu puesto local para recibir un traslado."}
            return s.recovery.announce()
        delivery = re.fullmatch(r"/api/cards/([^/]+)/delivery", path)
        if delivery:
            if self.server.shared:
                return 403, {"error":"Gestiona la entrega desde tu puesto local."}
            from ..core import coordinated
            return coordinated.act(s, delivery[1], d)
        continuation = re.fullmatch(r"/api/cards/([^/]+)/recovery", path)
        intervention = re.fullmatch(r"/api/cards/([^/]+)/intervention", path)
        if intervention:
            if self.server.shared:
                return 403, {"error": "Registra el tiempo desde tu propio puesto."}
            return s.intervention(intervention[1], d)
        if continuation:
            if self.server.shared:
                return 403, {"error": "Abre la ficha desde tu puesto local."}
            cid, action = continuation[1], d.get("action")
            if action == "offer":
                return s.recovery.offer(cid, d.get("destination", ""))
            if action == "accept":
                return s.recovery.accept(cid)
            if action in ("resume", "take"):
                s.recovery.resume(cid, take=action=="take")
                return s.card(cid)
            raise ValueError("Acción de recuperación desconocida.")
        if path == "/api/rules":
            return rules.save(s, d)
        if path == "/api/templates":
            from ..core import local_templates
            return local_templates.change(s, d)
        if path == "/api/team-start":
            if self.server.shared:
                return 403, {"error": "Abre el alta del equipo desde un puesto local."}
            from ..core import team_start
            try:
                return 201, team_start.create(s, d)
            except team_start.ProfileExists as e:
                return 409, {"error": str(e)}
        if path == "/api/knowledge":
            return 201, Knowledge(s).create(d)
        doc = re.fullmatch(r"/api/knowledge/([^/]+)", path)
        if doc:
            return Knowledge(s).update(doc[1], d)
        if path in ("/api/setup/check", "/api/setup/save", "/api/setup/browse"):
            if self.server.shared:
                return 403, {"error": "Abre el asistente desde tu propio puesto local."}
            from .. import setup
            action = {"check": setup.diagnose, "save": setup.save, "browse": setup.browse}
            return action[path.rsplit("/", 1)[1]](s, d)
        review = re.fullmatch(r"/api/cards/([^/]+)/changes", path)
        if review:
            cid = review[1]
            from ..core.recovery import CardLock
            with CardLock(s.team, cid):
                s.recovery._check(s._card(cid))
                if d.get("action") == "request_changes":
                    return s.chain.reviews.request_changes(cid, d)
                result = s.chain.reviews.decide(cid, d)
            if d.get("action") == "apply" and result["status"] == "approved":
                result["continuation"] = s.resume_chain(cid, s.card(cid)["chain"].get("until") or "pr")
            return result
        if path == "/api/jornada":
            from ..core.jornada import jornada
            return jornada(s, str(d.get("command", "")), str(d.get("scope", "daily")))
        if path == "/api/jornada/selection":
            from ..core.jornada import SelectionChanged, jornada
            try:
                return jornada(s, str(d.get("command", "")), str(d.get("scope", "daily")), selected=d.get("selected") or [])
            except SelectionChanged as exc:
                return 409, {"error": str(exc)}
        if path == "/api/cards":
            return 201, s.create(d.get("record") or {})
        if path == "/api/me":
            return s.set_me(d)
        if path == "/api/vulns/fetch":
            from ..core import vulns
            return vulns.fetch(s, str(d.get("repo", "")))
        if path == "/api/vulns/open":
            from ..core import vulns
            return vulns.open_stories(s, str(d.get("repo", "")), [str(k) for k in d.get("keys") or []])
        if path == "/api/planning/import":
            return s.planning_import([int(n) for n in d.get("rows", [])])
        if path == "/api/merges/review":
            return s.pr_review(str(d.get("repo", "")), int(d.get("number", 0)), str(d.get("event", "APPROVE")), str(d.get("body", "")))
        if path.startswith("/api/connect/") or path == "/api/browser/open":
            from ..browser import pw
            from ..core import connect
            op = path.rsplit("/", 1)[1]
            if op == "scan":
                return connect.link_repos(s, str(d.get("root", "")).strip())
            if op == "forge":
                connect.save_team_forge(s, str(d.get("api", "")), d.get("repos") or {}, str(d.get("kind", "")))
                return connect.overview(s)
            if op in ("jira-browser", "jira-browser-off"):
                return connect.select_jira_browser(s, op == "jira-browser")
            if op == "test":
                return connect.test(s, str(d.get("what", "")))
            if op == "diagnostic":
                return connect.diagnostic(s)
            if op == "vsix":
                return {"ok": True, "detail": connect.install_bridge()}
            try:
                if op == "browser-install":
                    return {"ok": True, "detail": pw.install()}
                if op == "open":
                    return {"ok": True, "detail": "Abierto: " + pw.open_url(s.data, str(d.get("url", "")))}
            except pw.BrowserError as e:
                raise ValueError(str(e))
            raise NotFound("Operación desconocida.")
        m = re.fullmatch(r"/api/cards/([^/]+)/(capture|recipe)", path)
        if m:
            if m.group(2) == "capture":
                return s.capture(m.group(1), str(d.get("url", "")))
            s.run_recipe(m.group(1), str(d.get("name", "")), d.get("vars") or {})
            return s.card(m.group(1))
        if path == "/api/jira/pull":
            return s.jira_pull()
        if path == "/api/say":
            return s.say(str(d.get("text", "")), str(d.get("scope", "daily")))
        m = re.fullmatch(r"/api/cards/([^/]+)/chain", path)
        if m:
            cid, action = m.group(1), d.get("action", "start")
            if action == "stop":
                s.chain.stop(cid)
            elif action == "reset":
                s.recovery.reset(cid)
            else:
                s.chain.start(cid, str(d.get("until", "final")), str(d.get("confirm", "")), review_changes=d.get("reviewChanges") is True)
            return {**s.chain.status(cid), "card": s.card(cid)}
        if path == "/api/sync/events":
            author = sync_author(d.get("author", ""))
            batch = d.get("events")
            if not isinstance(batch, list) or len(batch) > 2000:
                raise ValueError("Lote de sincronización inválido.")
            from ..core.events import slug
            for event in batch:
                if (not isinstance(event, dict) or type(event.get("seq")) is not int or event["seq"] < 1
                        or event.get("slug") != author or not isinstance(event.get("author"), str)
                        or slug(event["author"]) != author or event.get("id") != f"{author}:{event['seq']}"
                        or type(event.get("lc")) is not int or event["lc"] < 1
                        or type(event.get("ts")) not in (float, int) or not math.isfinite(event["ts"])
                        or not isinstance(event.get("data"), dict) or not isinstance(event.get("type"), str)
                        or not isinstance(event.get("ficha"), str)):
                    raise ValueError("El lote contiene un evento sin identidad válida.")
            return {"stored": s.log.ingest(author, batch)}
        m = re.fullmatch(r"/api/steps/([^/]+)/(apply|done|discard)", path)
        if m:
            sid, op = m.groups()
            return s.apply_step(sid) if op == "apply" else s.finish_step(sid, "done" if op == "done" else "discarded")
        m = re.fullmatch(r"/api/cards/([^/]+)(?:/(observe|plan|handoff|note|baseline))?", path)
        if m:
            cid, op = m.groups()
            if op is None:
                return s.save(cid, int(d.get("rev", 0)), d.get("record"), d.get("changes"))
            if op == "observe":
                return s.observe(cid)
            if op == "plan":
                return s.plan(cid)
            if op == "baseline":
                return s.set_baseline(cid)
            if op == "note":
                return s.note(cid, str(d.get("text", "")))
            return s.handoff(cid, int(d.get("rev", 0)), str(d.get("to", "")), str(d.get("note", "")))
        raise NotFound("Operación desconocida.")


def sync_author(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9_.-]{1,160}",value) or value in (".",".."):
        raise ValueError("Autor de sincronización inválido.")
    return value


def shared_board(service, stamp):
    """Public projection. Workstation paths, tokens, peer details and event payloads stay local."""
    version = hashlib.sha256(service.log.stamp().encode()).hexdigest()
    if stamp == version:
        return {"unchanged":True, "stamp":version}
    fields = ("title", "owner", "ticket", "repo", "component", "branch", "base", "pr")
    rows = []
    for raw in service._cards().values():
        effective = cards.effective(raw)
        record = {field:effective.get(field,"") for field in fields}
        flow = service.route(effective,service.profile)
        rows.append({"id":raw["id"], "record":record, "status":flow.get("status","")})
    rows.sort(key=lambda row:(row["record"]["owner"].casefold(),row["record"]["title"].casefold()))
    return {"shared":True, "role":"reader", "team":service.profile["team"], "stamp":version, "cards":rows}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def connect_peer(self, invitation, persist=True):
        url, key = pairing(invitation)
        with self.peer_lock:
            if self.public_listener and url.rstrip("/") == self.public_listener.url.rstrip("/"):
                raise ValueError("Elige la invitación de otro puesto.")
            if persist:
                verify_pair(url, key)
            if self.peer_worker:
                self.peer_worker.stop()
                self.peer_worker.join(10)
                if self.peer_worker.is_alive():
                    raise ValueError("La conexión anterior aún se está cerrando. Reintenta en unos segundos.")
            if persist:
                self.service.secrets.set("peer_pairing", invitation.strip())
            self.peer_worker = Peer(self.service, url, key)
            self.peer_worker.start()
        return {"peer":url}

    def disconnect_peer(self):
        with self.peer_lock:
            if self.peer_worker:
                self.peer_worker.stop()
                self.peer_worker.join(10)
                if self.peer_worker.is_alive():
                    raise ValueError("La conexión sigue cerrándose. Vuelve a intentarlo en unos segundos.")
                self.peer_worker = None
            self.service.secrets.delete("peer_pairing")
            self.service.peer_status.clear()
        return {"peer":""}

    def handle_error(self, request, client_address):
        pass  # a browser closing a connection early is not worth a traceback


class Watcher(threading.Thread):
    """Keeps the cards of this person up to date with what git and the workbook say."""

    def __init__(self, service: Service, interval: float = 12.0):
        super().__init__(daemon=True)
        self.service, self.interval = service, interval
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.wait(self.interval):
            s = self.service
            try:
                me = s.me()
                if not (me["repos"] or me["planning"] or me["jira_export"]):
                    continue
                for card in list(s._cards().values()):
                    if card["record"]["owner"].casefold() != s.author.casefold() or s.chain.running(card["id"]):
                        continue
                    s.observe(card["id"])
                    ch = card["chain"]                    # a chain that stopped for approvals or checks picks itself up
                    if ch.get("until") == "final" and ch["steps"] and ch["steps"][-1]["state"] == "waiting":
                        resume = ch["steps"][-1].get("resume")
                        recheck_freeze = resume == "freeze" and (ch.get("pending_operation") or not rules.frozen_until(s, cards.effective(card)["repo"]))
                        if resume == "auto" or recheck_freeze:
                            s.chain.start(card["id"], "final")
            except Exception:
                pass


def make_server(service: Service, host: str = "127.0.0.1", port: int = 8840, share: bool = False, persist_invites: bool = False) -> Server:
    if not share and host != "localhost" and not ipaddress.ip_address(host).is_loopback:
        raise ValueError("El puesto personal debe escuchar en loopback.")
    srv = Server((host, port), Handler)
    srv.service = service
    srv.shared = share
    def credential(name):
        value = service.secrets.get(name) if share and persist_invites else ""
        if not value:
            value = secrets.token_urlsafe(32)
            if share and persist_invites:
                service.secrets.set(name,value)
        return value
    srv.key = credential("share_reader")
    srv.sync_key = credential("share_sync")
    srv.public_listener = None
    srv.peer_worker = None
    srv.peer_lock = threading.Lock()
    real = srv.server_port
    srv.hosts = {f"{host}:{real}"}
    if not share:
        srv.hosts |= {f"localhost:{real}", f"127.0.0.1:{real}"}
    srv.url = f"http://{host}:{real}/"
    srv.invite = srv.url + "#join=" + srv.key
    srv.sync_invite = srv.url + "#sync=" + srv.sync_key
    return srv
