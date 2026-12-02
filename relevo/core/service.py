"""Everything the API, the agent tools and the tests do goes through here."""
from __future__ import annotations

import datetime as _dt
import getpass
import hashlib
import json
import re
import tempfile
import threading
import time
from pathlib import Path

from ..excel import xlsx
from . import cards as C
from . import findings as F
from ..agents import engines
from ..connectors import jira_csv
from ..connectors._http import ConnectorError
from ..connectors.github import GitHub
from ..connectors.jira import BrowserJira, Jira
from . import gitobs, reports, local_templates
from .events import EventLog, slug
from .identity import Assignments, normalized
from .profile import Profile
from .route import resolve as resolve_route

PREP = ("ticket", "component", "integration", "alert")
STEP_FIELDS = {"ticket": "ticket", "component": "component", "integration": "integration", "alert": "alert",
               "branch": "branch", "pr": "pr", "ci": "ci", "promotion": "promotion", "scan": "scan"}


class Conflict(Exception):
    def __init__(self, message: str, fields: list[str], card: dict):
        super().__init__(message)
        self.fields, self.card = fields, card


class NotFound(Exception):
    pass


class Service:
    def __init__(self, data_dir, team_dir=None, author: str = "", profile_path: str = ""):
        self.data = Path(data_dir)
        self.data.mkdir(parents=True, exist_ok=True)
        self.me_path = self.data / "me.json"
        me = self._read_me()
        self.team = Path(team_dir or me.get("team") or (self.data / "equipo"))
        self.team.mkdir(parents=True, exist_ok=True)
        self.author = author or me.get("name") or getpass.getuser()
        shared = self.team / "perfil.json"
        self.profile = Profile.load(profile_path or (str(shared) if shared.exists() else ""))
        self._uses_team_profile = not profile_path or Path(profile_path).resolve() == shared.resolve()
        self._profile_stamp = shared.stat().st_mtime_ns if self._uses_team_profile and shared.is_file() else 0
        self._profile_source = profile_path
        self._template_stamp, active_template = local_templates.active(self)
        self.profile = local_templates.overlay(self.profile, active_template)
        self.log = EventLog(self.team, self.author)
        self.route = resolve_route()
        self._lock = threading.RLock()
        self._cache: tuple[str, dict] = ("", {})
        self.peer_status: dict = {}
        from .secrets import Secrets
        self.secrets = Secrets(self.data)
        from .chain import Chain
        self.chain = Chain(self)
        from .recovery import Recovery
        self.recovery = Recovery(self)
        from .jornada import Dispatch
        self._jornada_dispatch = Dispatch(self)
        self._jornada_lock = threading.Lock()

    # -- this workstation ----------------------------------------------------
    def _read_me(self) -> dict:
        try:
            return json.loads(self.me_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def me(self) -> dict:
        me = self._read_me()
        return {"name": self.author, "repos": me.get("repos", {}), "planning": me.get("planning", ""),
                "planning_mode": me.get("planning_mode", "file"), "jira_export": me.get("jira_export", ""),
                "team": str(self.team), "peer": me.get("peer", ""), "engine": me.get("engine", ""), "model": me.get("model", ""),
                "has_tokens": {k: True for k in self._saved_tokens()}, "tokens_where": self.secrets.where}

    def set_me(self, data: dict) -> dict:
        with self._lock:
            me = self._read_me()
            for k in ("repos", "planning", "planning_mode", "jira_export", "peer", "engine", "model", "scan_root"):
                if k in data:
                    me[k] = data[k]
            for k, v in (data.get("tokens") or {}).items():  # never leave this workstation, never in the settings file
                if k in self.TOKEN_KEYS and v:
                    self.secrets.set(k, str(v).strip())
            for k in data.get("forget_tokens") or []:
                if k in self.TOKEN_KEYS:
                    self.secrets.delete(k)
            if data.get("engine") and not self.engine_allowed(data["engine"]):
                raise ValueError("El perfil del equipo no permite ese motor en este proyecto.")
            me.pop("tokens", None)
            me.setdefault("name", self.author)
            self._write_me(me)
        return self.me()

    def _write_me(self, settings: dict) -> None:
        payload = json.dumps(settings, ensure_ascii=False, indent=2)
        draft = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.data,
                                            prefix=".puesto-", delete=False)
        path = Path(draft.name)
        try:
            with draft:
                draft.write(payload)
            path.replace(self.me_path)
        finally:
            path.unlink(missing_ok=True)

    # -- what this workstation can reach -------------------------------------
    def assignments(self):
        return Assignments(self.author, self._read_me())

    def jira_owner(self, jira):
        try:
            current = jira.current_account()
        except ConnectorError:
            current = None
        return self.assignments().jira(current)

    def _tokens(self) -> dict:
        """Saved tokens, plus the forge credential the machine already holds when none was saved."""
        tokens = self._saved_tokens()
        api = self.profile["forge"].get("api", "")
        if not tokens.get("forge") and api:
            from . import connect
            tokens["forge"] = connect.found_token(connect.host_of(api))[0]
            tokens["forge_user"] = connect.found_user(connect.host_of(api))
        return tokens

    TOKEN_KEYS = ("jira", "jira_user", "forge", "forge_user", "sonar")

    def _saved_tokens(self) -> dict:
        """Tokens typed on this workstation. Ones an older version left in the settings file move to the store."""
        if self._read_me().get("tokens"):
            with self._lock:
                me = self._read_me()
                for k, v in (me.pop("tokens", None) or {}).items():
                    if k in self.TOKEN_KEYS and v and not self.secrets.get(k):
                        self.secrets.set(k, v)
                self._write_me(me)
        return self.secrets.all(self.TOKEN_KEYS)

    def engine_allowed(self, name: str) -> bool:
        allowed = self.profile["chain"].get("engines_allowed") or []
        return not allowed or name in allowed

    def reload_profile(self) -> None:
        shared = self.team / "perfil.json"
        with self._lock:
            stamp = shared.stat().st_mtime_ns if self._uses_team_profile and shared.is_file() else 0
            template_stamp, template = local_templates.active(self)
            if (stamp, template_stamp) != (self._profile_stamp, self._template_stamp):
                source = shared if stamp else self._profile_source
                self.profile = local_templates.overlay(Profile.load(source), template)
                self._profile_stamp = stamp
                self._template_stamp = template_stamp
                self._cache = ("", {})

    def jira(self) -> Jira | None:
        cfg, tok = self.profile["jira"], self._tokens()
        url = cfg.get("url", "").rstrip("/")
        if url and tok.get("jira"):
            return Jira(url, tok["jira"], tok.get("jira_user", ""))
        if url and self._read_me().get("jira_browser_url") == url:
            return BrowserJira(url, self.data)
        return None

    def forge(self, repo: str) -> GitHub | None:
        cfg = self.profile["forge"]
        full = (cfg.get("repos") or {}).get(repo)
        token = self._tokens().get("forge", "")
        if not (cfg.get("api") and full and token):
            return None
        if self.forge_kind() == "bitbucket":
            from ..connectors.bitbucket import Bitbucket
            return Bitbucket(cfg["api"], full, token, self._tokens().get("forge_user", ""))
        return GitHub(cfg["api"], full, token)

    def forge_kind(self) -> str:
        cfg = self.profile["forge"]
        return cfg.get("kind") or ("bitbucket" if "/rest/api/1" in cfg.get("api", "") else "github")

    def engine(self) -> dict | None:
        me = self._read_me()
        name = me.get("engine") or self.profile["chain"].get("engine") or ""
        if not self.engine_allowed(name):   # a personal choice never overrides what the team allows
            name = self.profile["chain"].get("engine") or ""
        cfg = engines.catalog(self.profile["engines"]).get(name)
        if not cfg or not engines.available(cfg) or not self.engine_allowed(name):
            return None
        return {"name": name, "label": cfg.get("label", name), "cfg": cfg, "model": me.get("model") or self.profile["chain"].get("model", "")}

    def engine_list(self) -> list[dict]:
        return [{"name": n, "label": c.get("label", n), "kind": c.get("kind", "cli"), "available": engines.available(c)}
                for n, c in engines.catalog(self.profile["engines"]).items() if self.engine_allowed(n)]

    # -- reading -------------------------------------------------------------
    def _cards(self) -> dict:
        with self._lock:
            stamp = self.log.stamp()
            if self._cache[0] != stamp:
                self._cache = (stamp, C.fold(self.log.all(), self.profile))
            return self._cache[1]

    def _card(self, cid: str) -> dict:
        card = self._cards().get(cid)
        if card is None:
            raise NotFound(f"No existe la ficha {cid}.")
        return card

    def card(self, cid: str) -> dict:
        return self.view(self._card(cid))

    def view(self, card: dict) -> dict:
        p = self.profile
        rec = C.effective(card)
        flow = self.route(rec, p)
        git = card["observed"].get("git") or {}
        scan = card["observed"].get("scan") or {}
        plan = card["observed"].get("planning") or {}
        steps = []
        for sid, label, hint, done in flow["steps"]:
            f = STEP_FIELDS.get(sid, sid)
            steps.append({"id": sid, "label": label, "hint": hint, "done": bool(done),
                          "origin": "observado" if f in card["overlay"] else "declarado"})
            if sid == "branch" and git.get("exists"):
                mf = p.merge_first(rec)
                if mf:
                    steps.append({"id": "merged_first", "label": f"Incorporar {mf}",
                                  "hint": f"Trae {mf} a tu rama antes de abrir la PR: git merge origin/{mf}",
                                  "done": bool(git.get("merged_first")), "origin": "observado"})
                rel = git.get("release")
                if rel:
                    missing = [k for k, v in rel.items() if not v]
                    steps.append({"id": "release", "label": "Versión y changelog",
                                  "hint": "Falta tocar: " + ", ".join(missing) if missing else "Versión y changelog actualizados.",
                                  "done": not missing, "origin": "observado"})
                if scan:
                    steps.append({"id": "analysis", "label": "Análisis de la rama",
                                  "hint": scan.get("summary", ""), "done": not scan.get("blocking"), "origin": "observado"})
        pending = next((s for s in steps if not s["done"]), None)
        status, action = flow["status"], flow["action"]
        if scan.get("blocking"):
            status = "Bloqueada"
            if not rec["blocker"]:
                first = scan["blocking"][0]
                action = f"Corrige {len(scan['blocking'])} hallazgo(s) nuevo(s) que bloquean: {first['title']} ({first['file']})."
        elif status != "Bloqueada":
            if not pending:
                status, action = "Completada", "Actualiza la historia y comparte el cierre con el equipo."
            else:
                status = "Por preparar" if pending["id"] in PREP else "En curso"
                action = pending["hint"]
        if card.get("dependency_plan"):
            from .coordinated import child_id
            children = self._cards()
            library = children.get(child_id(card["id"], "library"), {})
            consumer = children.get(child_id(card["id"], "consumer"), {})
            stages = (
                ("parent_ticket", "Registrar el ticket del encargo", bool(rec["ticket"])),
                ("children", "Preparar dos fichas enlazadas", bool(library and consumer)),
                ("library_pr", "Verificar el ticket, revisar el diff y abrir la PR de la librería", bool(library.get("chain", {}).get("prs", {}).get("0"))),
                ("release", "Comprobar la fusión y registrar la versión publicada de la librería", bool(card.get("delivery_release"))),
                ("consumer_pr", "Verificar el ticket, revisar el diff y abrir la PR del consumidor", bool(consumer.get("chain", {}).get("prs", {}).get("0"))),
            )
            steps = [dict(id=key, label=label, hint=label, done=done, origin="observado") for key, label, done in stages]
            if not rec.get("blocker") and not scan.get("blocking"):
                action = next((label for _, label, done in stages if not done), "Revisar la PR del consumidor en la forja.")
                status = "En curso" if library or consumer else "Por preparar"
        sources = dict(card["sources"])
        for f, o in card["overlay"].items():
            sources[f] = {"origin": "observado", "by": o["by"], "ts": o["ts"], "from": o["source"]}
        return {
            "id": card["id"], "rev": card["rev"], "record": card["record"], "effective": rec, "sources": sources,
            "field_rev": card["field_rev"],
            "assigned_here": self.assignments().is_card_owner(rec["owner"], card.get("planning")),
            "flow": {"status": status, "action": action, "target": flow["target"], "branchHint": flow["branchHint"], "steps": steps},
            "observed": card["observed"], "drift": self._drift(card, rec, git, plan),
            "steps": card["steps"], "history": card["history"][-60:], "notices": card["notices"][-20:],
            "handoff": card.get("handoff"), "planning": card["planning"], "updated": card["updated"],
            "has_baseline": card["baseline"] is not None, "captures": card.get("captures", []),
            "measurement": {"turns": card.get("motor_turns", []), "interventions": list(card.get("interventions", {}).values())},
            "dependency_plan": card.get("dependency_plan"), "delivery_child": card.get("delivery_child"),
            "chain": {**card["chain"], "running": self.chain.running(card["id"]), "stations": self._stations(card["chain"]),
                      "recovery": self.recovery.describe(card)},
        }

    @staticmethod
    def _stations(ch: dict) -> list[dict]:
        from .chain import LABELS
        last: dict[str, dict] = {}
        for st in ch["steps"]:
            last[st["station"]] = st
        return [{"id": sid, "label": label, "state": (last.get(sid) or {}).get("state", "todo"),
                 "detail": (last.get(sid) or {}).get("detail", ""), "seconds": (last.get(sid) or {}).get("seconds")}
                for sid, label in LABELS.items()]

    def _drift(self, card: dict, rec: dict, git: dict, plan: dict) -> list[dict]:
        p, out, declared = self.profile, [], card["record"]
        label = lambda f: p["fields"].get(f, f)
        for f, o in card["overlay"].items():
            if declared.get(f) and o["value"] and declared[f] != o["value"]:
                out.append({"id": f"mismatch-{f}", "field": f,
                            "text": f"«{label(f)}» dice {declared[f]}; lo observado es {o['value']}."})
        if git.get("repo") and declared.get("branch") and not git.get("exists"):
            out.append({"id": "branch-missing", "field": "branch",
                        "text": f"La rama {declared['branch']} no existe en el checkout de {rec['repo']}."})
        if git.get("exists") and not p.ticket_in_branch(rec["ticket"], git.get("branch", "")):
            out.append({"id": "branch-name", "field": "branch", "text": "La rama no lleva el ID del ticket."})
        if git.get("bad_commits"):
            out.append({"id": "commits", "field": "branch",
                        "text": f"{git['bad_commits']} commit(s) sin el ID del ticket en el mensaje."})
        if git.get("unpushed") and rec["pr"]:
            out.append({"id": "unpushed", "field": "head", "text": f"Hay {git['unpushed']} commit(s) sin subir y la PR ya está abierta."})
        if rec["ci"] == "En verde" and rec["head"] and rec["tested"] and rec["head"] != rec["tested"]:
            out.append({"id": "tested-stale", "field": "tested",
                        "text": f"Los checks se comprobaron en {rec['tested']} y la PR va por {rec['head']}."})
        scan = card["observed"].get("scan") or {}
        if scan.get("stale"):
            out.append({"id": "scan-stale", "field": "scan", "text": "El informe del análisis es anterior al último commit."})
        jira = card["observed"].get("ticket") or {}
        tk = p["tickets"]
        if jira.get("suggest"):
            out.append({"id": "jira-suggest", "field": "ticket",
                        "text": f"En la exportación de Jira hay una historia con este título: {jira['suggest']}."})
        elif rec["ticket"] and jira and not jira.get("found"):
            out.append({"id": "jira-missing", "field": "ticket", "text": f"{rec['ticket']} no aparece en " + ("Jira." if jira.get("live") else "la exportación de Jira.")})
        elif jira.get("found"):
            status = self.route(rec, p)["status"]
            identity = self.assignments()
            same_owner = (identity.jira().matches(jira) if identity.is_card_owner(rec["owner"], card["planning"])
                          else normalized(jira.get("owner")) == normalized(rec["owner"]))
            if jira.get("owner") and not same_owner:
                out.append({"id": "jira-owner", "field": "owner", "text": f"En Jira está asignada a {jira['owner']}; la ficha, a {rec['owner']}."})
            if jira.get("status") in tk["todo"] and (git.get("ahead") or rec["pr"]):
                out.append({"id": "jira-status", "field": "ticket", "text": f"Jira sigue en «{jira['status']}» y ya hay trabajo en la rama."})
            elif jira.get("status") in tk["done"] and status != "Completada":
                out.append({"id": "jira-status", "field": "ticket", "text": f"Jira dice «{jira['status']}» y a la ficha le faltan pasos."})
            elif status == "Completada" and jira.get("status") and jira["status"] not in tk["done"]:
                out.append({"id": "jira-status", "field": "ticket", "text": f"La ficha está completa y Jira sigue en «{jira['status']}»."})
        if plan.get("row"):
            sheet_ticket = str(plan.get("ticket") or "")
            if rec["ticket"] and not sheet_ticket:
                out.append({"id": "planning-ticket", "field": "ticket",
                            "text": f"Falta el ID {rec['ticket']} en el planning (fila {plan['row']})."})
            elif sheet_ticket and rec["ticket"] and sheet_ticket != rec["ticket"]:
                out.append({"id": "planning-ticket", "field": "ticket",
                            "text": f"El planning (fila {plan['row']}) tiene {sheet_ticket}; la ficha, {rec['ticket']}."})
            if plan.get("owner") and not self.assignments().same_planning_owner(plan["owner"], card):
                out.append({"id": "planning-owner", "field": "owner",
                            "text": f"El planning dice que el responsable es {plan['owner']}; la ficha, {rec['owner']}."})
        elif plan.get("missing"):
            out.append({"id": "planning-row", "field": "title", "text": "La fila de esta historia ya no está en el planning."})
        return out

    def state(self, stamp: str = "") -> dict:
        from .attention import decisions
        self.reload_profile()
        current = self.log.stamp() + f"|{self.me_path.stat().st_mtime_ns if self.me_path.exists() else 0}|{self._profile_stamp}|{self._template_stamp}"
        cards = self._cards()
        reviews = self.chain.reviews.attention_states()
        if reviews:
            from hashlib import sha256
            current += "|" + sha256(repr(sorted(reviews.items())).encode()).hexdigest()
        # A crashed worker releases its OS lock without appending a final event.
        for cid, card in sorted(cards.items()):
            claim = card.get("workstation") or {}
            if claim.get("active") and claim.get("realm") == self.recovery.realm:
                current += f"|{cid}:{int(self.chain.running(cid) or self.recovery._busy(cid))}"
        if stamp and stamp == current:
            return {"unchanged": True, "stamp": current}
        views = sorted((self.view(c) for c in cards.values()), key=lambda v: -v["updated"])
        events = []
        for v in views:
            for h in v["history"]:
                events.append({**h, "card": v["id"], "ticket": v["record"]["ticket"], "title": v["record"]["title"]})
        events.sort(key=lambda e: -e["ts"])
        return {"me": self.me(), "team": self.profile["team"], "stamp": current, "profileStamp": f"{self._profile_stamp}|{self._template_stamp}", "cards": views,
                "events": events[:150], "people": self.people(views), "sync": {"authors": self.log.authors(), "peer": self.peer_status},
                "attention": decisions(views, cards, reviews, self.me()["repos"], self.author)}

    def people(self, views: list[dict] | None = None) -> list[dict]:
        views = views if views is not None else [self.view(c) for c in self._cards().values()]
        seen: dict[str, dict] = {}
        for a in self.log.authors():
            evs = self.log.by_author(a)
            if evs:
                seen[evs[-1]["author"]] = {"name": evs[-1]["author"], "last": evs[-1]["ts"], "cards": 0, "blocked": 0}
        for v in views:
            o = seen.setdefault(v["record"]["owner"], {"name": v["record"]["owner"], "last": 0, "cards": 0, "blocked": 0})
            if v["flow"]["status"] != "Completada":
                o["cards"] += 1
            if v["flow"]["status"] == "Bloqueada":
                o["blocked"] += 1
        return sorted(seen.values(), key=lambda x: x["name"].casefold())

    # -- writing -------------------------------------------------------------
    def _ticket_taken(self, ticket: str, except_id: str = "") -> bool:
        return bool(ticket) and any(c["record"]["ticket"] == ticket and c["id"] != except_id for c in self._cards().values())

    def create(self, record: dict, planning: dict | None = None, summary: str = "", *, delivery_child=None) -> dict:
        with self._lock, self.log.exclusive("cards:identity"):
            rec = self.profile.clean(record)
            if self._ticket_taken(rec["ticket"]):
                raise ValueError(f"Ya hay una ficha con el ticket {rec['ticket']}.")
            if planning and planning.get("row") and planning.get("title"):
                for existing in self._cards().values():
                    source = existing.get("planning") or {}
                    if (source.get("row"), source.get("title")) == (planning["row"], planning["title"]):
                        raise ValueError(f"La fila del planning ya está en la ficha {existing['id']}.")
            data = {"record": rec}
            if delivery_child:
                from .coordinated import child_id
                cid = child_id(delivery_child["parent"], delivery_child["role"])
                if cid in self._cards():
                    return self.card(cid)
                data["delivery_child"] = delivery_child
            if planning:
                data["planning"] = planning
            if summary:
                data["summary"] = summary
            event = self.log.append(cid if delivery_child else None, "card.opened", data)
        return self.card(event["ficha"])

    def save(self, cid: str, rev: int, record: dict | None = None, changes: dict | None = None) -> dict:
        with self._lock, self.log.exclusive("cards:identity"):
            card = self._card(cid)
            if changes is None:
                rec = self.profile.clean(record or {})
                base = card["_snap"].get(rev, card["record"])
                changes = {f: v for f, v in rec.items() if base.get(f) != v}
            changes = {f: v for f, v in changes.items() if f in card["record"] and card["record"][f] != v}
            if not changes:
                return self.view(card)
            clash = C.conflicts(card, rev, changes)
            if clash:
                names = ", ".join(self.profile["fields"][f].lower() for f in clash)
                raise Conflict(f"Otra persona cambió {names} mientras editabas. Tu borrador sigue abierto: compara y vuelve a guardar.",
                               clash, self.view(card))
            merged = self.profile.clean({**card["record"], **changes})
            link = card.get("delivery_child")
            if link and (any(f in changes for f in ("repo", "integration", "component"))
                         or ("ticket" in changes and card.get("delivery_binding"))):
                raise ValueError("El plan fija el repositorio, la ruta y el ticket verificado de cada ficha hija.")
            if card.get("dependency_plan") and "ticket" in changes and any(
                    (other.get("delivery_child") or {}).get("parent") == cid for other in self._cards().values()):
                raise ValueError("El ticket padre ya identifica las dos fichas de trabajo.")
            if self._ticket_taken(merged["ticket"], cid):
                raise ValueError(f"Ya hay una ficha con el ticket {merged['ticket']}.")
            self.log.append(cid, "card.updated", {"changes": {f: merged[f] for f in changes},
                                                  "seen": {f: card["field_ev"].get(f, "") for f in changes}}, base_rev=rev)
            return self.card(cid)

    def note(self, cid: str, text: str, review_status: str = "") -> dict:
        self._card(cid)
        data = {"text": text.strip()[:600]}
        if review_status:
            data["review"] = {"station":self.recovery.station, "status":review_status}
        self.log.append(cid, "card.note", data)
        return self.card(cid)

    def intervention(self, cid, data):
        key, minutes, note = data.get("key"), data.get("minutes"), data.get("note")
        if (not isinstance(key, str) or not re.fullmatch(r"[a-f0-9-]{36}", key)
                or type(minutes) not in (float, int) or not 0 < minutes <= 1440
                or not isinstance(note, str) or not note.strip() or len(note) > 320):
            raise ValueError("Indica el tiempo empleado y una nota de hasta 320 caracteres.")
        with self._lock:
            if key not in self._card(cid).get("interventions", {}):
                self.log.append(cid, "card.intervention", {"key": key, "minutes": minutes, "note": note.strip()})
        return self.card(cid)

    def handoff(self, cid: str, rev: int, to: str, note: str = "") -> dict:
        with self._lock:
            card = self._card(cid)
            to = to.strip()
            if not to:
                raise ValueError("Indica a quién pasa la ficha.")
            changes = {"owner": to, "handoff": note.strip()[:1800]}
            clash = C.conflicts(card, rev, {"owner": to})
            if clash:
                raise Conflict("El responsable cambió mientras preparabas el relevo.", clash, self.view(card))
            packet = self.texts(cid)["handoff"]
            self.log.append(cid, "card.handoff", {"changes": changes, "note": changes["handoff"], "packet": packet,
                                                  "seen": {"owner": card["field_ev"].get("owner", "")}}, base_rev=rev)
            return self.card(cid)

    # -- observation ---------------------------------------------------------
    def _emit_observed(self, card: dict, source: str, facts: dict, fields: dict, summary: str = "") -> bool:
        old = {k: v for k, v in (card["observed"].get(source) or {}).items() if k not in ("by", "ts")}
        old_fields = {f: o["value"] for f, o in card["overlay"].items() if o["source"] == source}
        if old == facts and old_fields == fields:
            return False
        data = {"source": source, "facts": facts, "fields": fields}
        if summary:
            data["summary"] = summary
        self.log.append(card["id"], "card.observed", data)
        return True

    def observe(self, cid: str) -> dict:
        with self._lock:
            card = self._card(cid)
            rec, me, p = C.effective(card), self.me(), self.profile
            repo = (me["repos"] or {}).get(rec["repo"], "")
            repo = gitobs.existing_task_tree(self.data, cid, repo) or repo
            if repo and gitobs.is_repo(repo):
                self._observe_git(card, rec, repo)
                card = self._card(cid)
                self._observe_scan(card, C.effective(card), repo)
            if me["planning"]:
                self._observe_planning(self._card(cid), me["planning"])
            if self.jira() and rec["ticket"]:
                self._observe_ticket_live(self._card(cid), rec["ticket"])
            elif me["jira_export"]:
                self._observe_ticket(self._card(cid), me["jira_export"])
            return self.card(cid)

    def _observe_git(self, card: dict, rec: dict, repo: str) -> None:
        p = self.profile
        comp = p.component(rec["component"]) or {}
        name = card["record"]["branch"] or p.branch_hint(rec) or ""
        base = p["branch"]["base"]
        g = gitobs.observe(repo, name, base) if name else {"repo": True, "exists": False, "branch": ""}
        facts: dict = {k: g.get(k) for k in ("repo", "exists", "branch", "ahead", "behind", "dirty", "unpushed", "upstream", "tip",
                                             "merged_into_base", "last_commit_ts") if k in g}
        fields: dict = {}
        needs = "@integration" in (comp.get("first_pr_base", ""), comp.get("merge_first", ""))
        if needs:
            found = [c for c in p["integration_options"] if gitobs.resolve_base(repo, c)]
            facts["integration_found"] = found
            if len(found) == 1:
                fields["integration"] = found[0]
        if g.get("exists"):
            fields["branch"] = name
            fields["head"] = g.get("tip", "")
            commits = g.get("commits", [])
            facts["commits"] = [{"sha": c["sha"][:7], "subject": c["subject"], "ts": c["ts"]} for c in commits[:8]]
            facts["bad_commits"] = sum(1 for c in commits if rec["ticket"] and rec["ticket"] not in c["subject"] and not c["subject"].startswith("Merge "))
            mf = p.merge_first({**rec, **fields})
            if mf:
                facts["merged_first"] = gitobs.contains(repo, name, mf)
            if commits and (comp.get("release_files") or comp.get("version_file")):
                stat = gitobs.diff_stat(repo, name, base)
                touched = {f["file"] for f in stat["files"]}
                rel = {f: f in touched for f in comp.get("release_files", [])}
                vf = comp.get("version_file")
                if vf:
                    added = gitobs.added_lines(repo, name, base)
                    rel[f"versión en {vf}"] = any(f == vf and re.match(r"\s*\"?version\"?\s*[=:]", t) for f, _, t in added)
                facts["release"] = rel
                facts["changed"] = {"files": len(stat["files"]), "added": stat["added"], "removed": stat["removed"]}
        was = (card["observed"].get("git") or {}).get("exists")
        summary = f"Rama {name} creada" if (g.get("exists") and not was) else ""
        self._emit_observed(card, "git", facts, fields, summary)

    def _observe_scan(self, card: dict, rec: dict, repo: str) -> None:
        p, git = self.profile, card["observed"].get("git") or {}
        if not git.get("exists"):
            return
        found = reports.read_folder(repo, p["scans"]["reports"])
        head = list(found["findings"])
        if p["scans"].get("secrets"):
            head += F.scan_added_lines(gitobs.added_lines(repo, git["branch"], p["branch"]["base"]))
        if not found["files"] and not head:
            return
        base = card["baseline"]["findings"] if card["baseline"] else None
        cmp = F.compare(head, base)
        gate = F.gate(cmp["new"], p["scans"]["block_on"])
        facts = {"summary": F.summary_line(cmp, gate), "new": cmp["new"][:40], "blocking": gate["blocking"][:40],
                 "fixed": len(cmp["fixed"]), "inherited": len(cmp["inherited"]), "files": found["files"],
                 "errors": found["errors"], "has_base": cmp["has_base"],
                 "stale": bool(found["files"] and git.get("last_commit_ts") and found["newest"] + 1 < git["last_commit_ts"])}
        prev = card["observed"].get("scan") or {}
        summary = ""
        if gate["blocking"] and not prev.get("blocking"):
            summary = f"El análisis bloquea: {len(gate['blocking'])} hallazgo(s) nuevo(s)"
        elif prev.get("blocking") and not gate["blocking"]:
            summary = "El análisis ya no bloquea"
        self._emit_observed(card, "scan", facts, {}, summary)

    def _observe_ticket_live(self, card: dict, ticket: str) -> None:
        try:
            i = self.jira().get(ticket)
            facts = {"found": True, "status": i["status"], "owner": i["owner"], "title": i["title"], "live": True}
            if i.get("assignee"):
                facts["assignee"] = i["assignee"]
        except ConnectorError as e:
            if e.status != 404:
                self.peer_status["jira_error"] = str(e)[:200]
                return
            facts = {"found": False, "live": True}
        self.peer_status.pop("jira_error", None)
        self._emit_observed(card, "ticket", facts, {})

    def _observe_ticket(self, card: dict, path: str) -> None:
        """Looks the story up in a Jira export kept on this workstation (a CSV file, no connection)."""
        rec = C.effective(card)
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
            pattern = self.profile["ticket"]["pattern"]
            if rec["ticket"]:
                hits = jira_csv.matches(text, rec["ticket"], "", pattern)
                facts = {"found": bool(hits), **({k: hits[0][k] for k in ("status", "owner", "title")} if hits else {})}
                if hits and hits[0].get("assignee"):
                    facts["assignee"] = hits[0]["assignee"]
            else:
                hits = jira_csv.matches(text, "", rec["title"], pattern)
                facts = {"found": False, "suggest": hits[0]["ticket"] if len(hits) == 1 else ""}
        except (OSError, ValueError, UnicodeDecodeError) as e:
            self.peer_status["jira_error"] = str(e)[:200]
            return
        self.peer_status.pop("jira_error", None)
        self._emit_observed(card, "ticket", facts, {})

    def set_baseline(self, cid: str) -> dict:
        card = self._card(cid)
        rec = C.effective(card)
        repo = (self.me()["repos"] or {}).get(rec["repo"], "")
        if not (repo and gitobs.is_repo(repo)):
            raise ValueError("Enlaza primero el repositorio de esta ficha en este puesto.")
        found = reports.read_folder(repo, self.profile["scans"]["reports"])
        self.log.append(cid, "card.baseline", {"findings": found["findings"]})
        return self.observe(cid)

    # -- planning workbook ---------------------------------------------------
    def _planning_table(self, path: str) -> tuple[dict, dict]:
        cfg = self.profile["planning"]
        t = xlsx.table(path, cfg.get("sheet", ""), cfg.get("header_row", 1))
        cols = {}
        for field, spec in cfg["columns"].items():
            cols[field] = spec[4:].upper() if spec.lower().startswith("col:") else t["headers"].get(spec, "")
        return t, cols

    @staticmethod
    def _cell(row: dict, letter: str) -> str:
        v = row["_cells"].get(letter, "") if letter else ""
        return "" if v is None else str(v).strip()

    def _find_row(self, card: dict, t: dict, cols: dict) -> dict | None:
        if card.get("delivery_child"):
            return None
        rec, src = card["record"], card["planning"]
        rows = t["rows"]
        if src.get("row"):
            for r in rows:
                if r["_row"] == src["row"] and self._cell(r, cols["title"]) == src.get("title", rec["title"]):
                    return r
        if rec["ticket"]:
            hits = [r for r in rows if self._cell(r, cols["ticket"]) == rec["ticket"]]
            if len(hits) == 1:
                return hits[0]
        title = src.get("title") or rec["title"]
        hits = [r for r in rows if self._cell(r, cols["title"]) == title]
        return hits[0] if len(hits) == 1 else None

    def _observe_planning(self, card: dict, path: str) -> None:
        try:
            t, cols = self._planning_table(path)
        except xlsx.ExcelError as e:
            self.peer_status["planning_error"] = str(e)
            return
        self.peer_status.pop("planning_error", None)
        row = self._find_row(card, t, cols)
        if row is None:
            if card["planning"].get("row"):
                self._emit_observed(card, "planning", {"missing": True}, {})
            return
        facts = {"row": row["_row"], "ticket": self._cell(row, cols["ticket"]), "owner": self._cell(row, cols["owner"]),
                 "title": self._cell(row, cols["title"]), "column": cols["ticket"], "sheet": t["sheet"]}
        self._emit_observed(card, "planning", facts, {})

    def planning_rows(self) -> dict:
        me = self.me()
        if not me["planning"]:
            return {"path": "", "rows": [], "error": "Indica dónde está el Excel del planning en este puesto."}
        try:
            t, cols = self._planning_table(me["planning"])
        except xlsx.ExcelError as e:
            return {"path": me["planning"], "rows": [], "error": str(e)}
        cards = list(self._cards().values())
        by_ticket = {c["record"]["ticket"]: c for c in cards if c["record"]["ticket"]}
        by_row = {(c["planning"].get("row"), c["planning"].get("title")): c for c in cards if c["planning"].get("row")}
        assignment = self.assignments()
        mine = [r for r in t["rows"] if assignment.in_planning(self._cell(r, cols["owner"])) and self._cell(r, cols["title"])]
        tickets = [self._cell(r, cols["ticket"]) for r in mine]
        titles = [self._cell(r, cols["title"]).casefold() for r in mine]
        out = []
        for r in mine:
            title, ticket = self._cell(r, cols["title"]), self._cell(r, cols["ticket"])
            item = {"row": r["_row"], "title": title, "details": self._cell(r, cols.get("details", "")),
                    "owner": self._cell(r, cols["owner"]), "ticket": ticket, "state": "skip", "reason": "", "card": ""}
            card = by_row.get((r["_row"], title)) or (by_ticket.get(ticket) if ticket else None)
            ref = f"{cols['ticket']}{r['_row']}" if cols["ticket"] else ""
            if card:
                item.update(state="card", card=card["id"], reason="Ya tiene ficha")
            elif any(f"{c}{r['_row']}" in t["formulas"] for c in (cols["title"], cols["ticket"]) if c):
                item["reason"] = "Revisar fórmula"
            elif ticket and (not re.fullmatch(self.profile["ticket"]["pattern"], ticket) or tickets.count(ticket) > 1):
                item["reason"] = "ID no válido o repetido en la hoja"
            elif titles.count(title.casefold()) > 1:
                item["reason"] = "Título repetido: revisar a mano"
            else:
                item.update(state="import", reason="Lista para abrir ficha" if ticket else "Sin ticket todavía: se abre «por preparar»")
            for field in ("repo", "component", "integration", "assigned_on", "assigned_by"):
                if cols.get(field):
                    item[field] = self._cell(r, cols[field])
            if cols.get("assigned_on"):
                from .jornada import assignment_day
                item["assigned_on"] = assignment_day(item.get("assigned_on", ""), t.get("date1904", False))
            item["cell"] = ref
            out.append(item)
        return {"path": me["planning"], "sheet": t["sheet"], "rows": out, "locked_by": xlsx.locked_by(me["planning"])}

    def planning_import(self, rows: list[int]) -> dict:
        listing = {r["row"]: r for r in self.planning_rows()["rows"]}
        created = []
        for n in rows:
            r = listing.get(n)
            if not r or r["state"] != "import":
                continue
            card = self.create({"title": r["title"], "details": r["details"][:1800], "owner": self.author, "ticket": r["ticket"]},
                               planning={"row": r["row"], "owner": r["owner"], "title": r["title"]},
                               summary=f"Abrió la ficha desde el planning (fila {r['row']})")
            created.append(card["id"])
            self.observe(card["id"])
        return {"created": created}

    # -- outbox --------------------------------------------------------------
    def plan(self, cid: str) -> dict:
        with self._lock:
            v = self.observe(cid)
            rec, p = v["effective"], self.profile
            git, plan = v["observed"].get("git") or {}, v["observed"].get("planning") or {}
            repo = (self.me()["repos"] or {}).get(rec["repo"], "")
            wanted = []
            if not v.get("delivery_child") and plan.get("row") and rec["ticket"] and str(plan.get("ticket") or "") != rec["ticket"] and self.assignments().same_planning_owner(plan.get("owner"), v):
                was = plan.get("ticket") or "(vacío)"
                if self.me()["planning_mode"] == "browser" and self.profile["planning"].get("url"):
                    cell = f"{plan.get('column', '')}{plan['row']}"
                    wanted.append({"kind": "browser.recipe", "mode": "live", "title": f"Anotar {rec['ticket']} en el planning en línea ({cell})",
                                   "payload": {"recipe": self.profile["planning"].get("browser_recipe", "hoja_en_linea"), "vars": {"cell": cell, "value": rec["ticket"]}},
                                   "preview": f"Abre el planning en el navegador de Larry's Hoard, va a la celda {cell} y escribe {rec['ticket']}.\nDeja una captura en la ficha para que lo compruebes."})
                else:
                    wanted.append({"kind": "planning.write", "mode": self.me()["planning_mode"] if self.me()["planning_mode"] in ("file", "manual") else "file",
                                 "title": f"Anotar {rec['ticket']} en el planning",
                                 "payload": {"row": plan["row"], "title": plan.get("title", ""), "value": rec["ticket"]},
                                 "preview": f"Hoja «{plan.get('sheet', '')}», celda {plan.get('column', '')}{plan['row']}: {was} → {rec['ticket']}\nNo se toca ninguna otra celda."})
            jira = v["observed"].get("ticket") or {}
            if jira.get("suggest") and not rec["ticket"]:
                wanted.append({"kind": "card.ticket", "mode": "live", "title": f"Usar {jira['suggest']} como ticket de esta historia",
                               "payload": {"ticket": jira["suggest"]},
                               "preview": f"La exportación de Jira tiene {jira['suggest']} con el mismo título.\nSe anota en la ficha; después se podrá escribir en el planning."})
            if any(d["id"] == "jira-status" for d in v["drift"]):
                wanted.append({"kind": "ticket.transition", "mode": "manual", "title": f"Mover {rec['ticket']} en Jira",
                               "payload": {"from": jira.get("status", ""), "status": v["flow"]["status"]},
                               "preview": f"{p.ticket_url(rec['ticket']) or rec['ticket']}\nEstado en Jira: {jira.get('status', '')}\nEstado de la ficha: {v['flow']['status']}"})
            hint = p.branch_hint(rec)
            if not (v.get("delivery_child") or v.get("dependency_plan")) and rec["ticket"] and hint and v["flow"]["target"] and not git.get("exists") and not v["record"]["branch"]:
                base = p["branch"]["base"]
                mf = p.merge_first(rec)
                cmd = f"git switch -c {hint} {base}" + (f"\ngit merge origin/{mf}" if mf else "")
                wanted.append({"kind": "git.branch", "mode": "live" if repo else "manual", "title": f"Crear la rama {hint}",
                               "payload": {"branch": hint, "base": base}, "preview": cmd})
            texts = self._texts(v)
            blocked_scan = bool((v["observed"].get("scan") or {}).get("blocking"))
            if (git.get("exists") or v["record"]["branch"]) and not rec["pr"] and v["flow"]["target"] and not blocked_scan \
                    and (git.get("ahead") or not git.get("repo")):
                wanted.append({"kind": "pr.open", "mode": "manual", "title": f"Abrir la PR hacia {v['flow']['target']}",
                               "payload": {"base": v["flow"]["target"], "branch": rec["branch"]},
                               "preview": f"Base: {v['flow']['target']}\nTítulo: {texts['pr_title']}\n\n{texts['pr_body']}"})
            if rec["pr"] and rec["ticket"]:
                wanted.append({"kind": "ticket.comment", "mode": "manual", "title": f"Comentar en {rec['ticket']}",
                               "payload": {"pr": rec["pr"]}, "preview": texts["ticket_comment"]})
            have = {s["key"] for s in v["steps"] if s["state"] != "discarded"}
            for step in wanted:
                step["key"] = step["kind"] + ":" + hashlib.sha1(json.dumps(step["payload"], sort_keys=True).encode()).hexdigest()[:10]
                if step["key"] not in have:
                    self.log.append(cid, "step.planned", {"step": step})
            return self.card(cid)

    def _step(self, step_id: str) -> tuple[dict, dict]:
        for card in self._cards().values():
            for s in card["steps"]:
                if s["id"] == step_id:
                    return card, s
        raise NotFound("No existe ese paso.")

    def apply_step(self, step_id: str) -> dict:
        with self._lock:
            card, step = self._step(step_id)
            if step["state"] in ("applied", "done"):
                return self.card(card["id"])
            try:
                detail = self._run_step(card, step)
                state = "applied"
            except (xlsx.ExcelError, gitobs.GitError, ValueError) as e:
                detail, state = str(e), "failed"
            self.log.append(card["id"], "step.result", {"id": step_id, "state": state, "detail": detail})
            return self.observe(card["id"])

    def _run_step(self, card: dict, step: dict) -> str:
        pay, me = step["payload"], self.me()
        if (card.get("delivery_child") or card.get("dependency_plan")) and step["kind"] == "git.branch":
            raise ValueError("Inicia el trabajo desde el plan multirrepo para comprobar sus dependencias.")
        if card.get("delivery_child") and step["kind"] in ("planning.write", "browser.recipe"):
            raise ValueError("El planning corresponde al ticket padre.")
        if step["kind"] == "planning.write":
            if not me["planning"]:
                raise ValueError("Este puesto no tiene configurado el Excel del planning.")
            # read, check and replace as one turn: another workstation writing the same book waits for it
            with xlsx.exclusive(me["planning"], self.author) as turn:
                t, cols = self._planning_table(me["planning"])
                row = next((r for r in t["rows"] if r["_row"] == pay["row"] and self._cell(r, cols["title"]) == pay["title"]), None)
                if row is None:
                    hits = [r for r in t["rows"] if self._cell(r, cols["title"]) == pay["title"]]
                    if len(hits) != 1:
                        raise ValueError("La fila ha cambiado en el planning. Revísala y vuelve a planificar.")
                    row = hits[0]
                ref = f"{cols['ticket']}{row['_row']}"
                if not self.assignments().same_planning_owner(self._cell(row, cols["owner"]), card):
                    raise ValueError("El responsable de la fila no coincide con la ficha. Revisa el planning antes de escribir.")
                current = self._cell(row, cols["ticket"])
                if current == pay["value"]:
                    return f"{ref} ya tenía {pay['value']}."
                if current:
                    raise ValueError(f"{ref} ya tiene otro valor ({current}). No se sobrescribe.")
                xlsx.patch_cells(me["planning"], t["sheet"], {ref: pay["value"]}, turn=turn)
                return f"Escrito {pay['value']} en {ref}."
        if step["kind"] == "card.ticket":
            self.save(card["id"], card["rev"], changes={"ticket": pay["ticket"]})
            return f"Ticket {pay['ticket']} anotado en la ficha."
        if step["kind"] == "browser.recipe":
            out = self.run_recipe(card["id"], pay["recipe"], pay.get("vars"))
            return f"Hecho en el navegador ({out['steps']} pasos)." + (" Captura guardada en la ficha." if out["shots"] else "")
        if step["kind"] == "git.branch":
            repo = (me["repos"] or {}).get(C.effective(card)["repo"], "")
            if not repo:
                raise ValueError("Este puesto no tiene enlazado el repositorio.")
            res = gitobs.create_branch(repo, pay["branch"], pay["base"])
            return f"Rama {pay['branch']} " + ("creada." if res["created"] else "ya existía.")
        raise ValueError("Este paso se hace a mano: copia el texto y márcalo como hecho.")

    def finish_step(self, step_id: str, state: str) -> dict:
        card, _ = self._step(step_id)
        self.log.append(card["id"], "step.result", {"id": step_id, "state": state, "detail": ""})
        return self.card(card["id"])

    # -- team pull requests and tickets ---------------------------------------
    def merges(self) -> dict:
        """Open pull requests of every repository of the team, with what each one is waiting for."""
        cfg, cards = self.profile["forge"], [self.view(c) for c in self._cards().values()]
        need, out, errors = int(self.profile["chain"].get("approvals", 1)), [], []
        login = None
        for name in sorted(cfg.get("repos") or {}):
            forge = self.forge(name)
            if not forge:
                continue
            try:
                open_prs = forge.list_open()
                if open_prs and login is None:
                    try:
                        login = forge.whoami()
                    except ConnectorError:
                        login = ""
                        errors.append("No se pudo verificar la cuenta de la forja. No se han marcado PR como propias.")
                for pr in open_prs:
                    rv, ck = forge.reviews(pr["number"]), forge.checks(pr["head"])
                    card = next((v for v in cards if v["effective"]["ticket"] and self.profile.ticket_in_branch(v["effective"]["ticket"], pr["branch"])
                                 or any(x.get("number") == pr["number"] and v["effective"]["repo"] == name for x in v["chain"]["prs"].values())), None)
                    waits = ("conflictos con la base" if pr["mergeable_state"] == "dirty" else "checks fallidos" if ck["state"] in ("failure", "error")
                             else "checks en marcha" if ck["state"] == "pending" else "cambios pedidos" if rv["changes"]
                             else f"falta {need - len(rv['approved'])} aprobación" if len(rv["approved"]) < need
                             else "por detrás de la base" if pr["mergeable_state"] == "behind" else "lista para fusionar")
                    out.append({**pr, "repo": name, "checks": ck["state"], "checks_detail": ck["detail"], "approved": rv["approved"],
                                "changes": rv["changes"], "waits": waits, "card": card["id"] if card else "",
                                "ticket": card["effective"]["ticket"] if card else "", "mine": bool(login) and pr["author"].casefold() == login.casefold()})
            except ConnectorError as e:
                errors.append(f"{name}: {e}")
        return {"prs": out, "errors": errors, "connected": bool(out or any(self.forge(n) for n in cfg.get("repos") or {}))}

    def pr_review(self, repo: str, number: int, event: str, body: str = "") -> dict:
        forge = self.forge(repo)
        if not forge:
            raise ValueError("Este puesto no tiene conexión con la forja.")
        try:
            forge.review(int(number), event, body)
        except ConnectorError as e:
            raise ValueError(str(e))
        return self.merges()

    def jira_pull(self) -> dict:
        """Opens a card for every open issue assigned to this person that has none yet."""
        jira = self.jira()
        if not jira:
            raise ValueError("Este puesto no tiene conexión con Jira (dirección en el perfil y token en «Este puesto»).")
        try:
            owner = self.jira_owner(jira)
            issues = jira.mine(owner, self.profile["jira"].get("project", ""), self.profile["jira"].get("jql", ""))
            done = {normalized(v) for v in self.profile["tickets"]["done"]}
            issues = [i for i in issues if owner.matches(i) and normalized(i.get("status")) not in done]
        except ConnectorError as e:
            raise ValueError(str(e))
        created = []
        for i in issues:
            if not self._ticket_taken(i["ticket"]):
                card = self.create({"title": i["title"][:320], "details": i["details"][:1800], "owner": self.author, "ticket": i["ticket"]},
                                   summary=f"Abrió la ficha desde Jira ({i['status']})")
                created.append(card["id"])
        return {"created": created, "seen": len(issues)}

    # -- the shift: "look at what I have been assigned and get on with it" ------
    def resume_chain(self, cid: str, until: str) -> dict:
        """Resume after a reviewed edit, queuing behind any other run in this checkout."""
        if until not in ("paso", "pr", "final"):
            raise ValueError("Destino de cadena desconocido.")
        self._jornada_dispatch.start(cid, self.chain._repo_of(cid), until, resume=True)
        return {"queued": True, "until": until}

    def shift(self, start: bool = True) -> dict:
        from .jornada import jornada
        return self._shift_reply(jornada(self, "Empieza mi jornada" if start else "Consulta mi jornada"))

    def _shift_reply(self, out: dict) -> dict:
        stories = [{**item, **item.get("route", {}), "state": item["reason"]} for item in out["items"]]
        for story in stories:
            story.setdefault("repo", "")
            story.setdefault("component", "")
        lines = [f"{len(stories)} asignaciones del {out['date']} para {self.author}. Fuera del alcance: {out['excluded']}."]
        lines.extend(f"- {i['ticket'] or 'Sin ticket'} · {i['title']} · {i['reason']}" for i in stories)
        lines.extend(out["warnings"])
        return {**out, "intent": "turno", "reply": "\n".join(lines), "stories": stories,
                "errors": out["warnings"], "started": sum(i["status"] == "started" for i in stories),
                "engine": (self.engine() or {}).get("label", "")}

    def say(self, text: str, scope: str = "daily") -> dict:
        """A plain sentence in, an action out. The few orders it knows are matched without any model."""
        t = text.casefold()
        has = lambda *words: any(w in t for w in words)
        from .jornada import intent, jornada
        try:
            mode = intent(text)
        except ValueError:
            mode = ""
        if mode:
            return self._shift_reply(jornada(self, text, scope))
        if has("encarg", "asignad", "ponte", "jornada"):
            raise ValueError("Escribe «Consulta mi jornada» o «Empieza mi jornada».")
        if has("daily"):
            return {"intent": "daily", "reply": self.daily()["text"]}
        command = jira_csv.folded(text).strip("¡!. ")
        if re.fullmatch(r"(?:para|deten|detente|stop)(?:\s+(?:todo|todas las cadenas|las cadenas))?", command):
            running = [cid for cid in list(self.chain.runs) if self.chain.running(cid)]
            for cid in running:
                self.chain.stop(cid)
            return {"intent": "parar", "reply": f"Parando {len(running)} cadena(s)."}
        if has("fusion", "merge", "pull request", " pr"):
            m = self.merges()
            lines = [f"- {p['repo']} #{p['number']} {p['title']} ({p['author']}): {p['waits']}" for p in m["prs"]] or ["No hay PR abiertas."]
            return {"intent": "fusiones", "reply": "\n".join(lines)}
        if has("estado", "cómo va", "como va", "qué tengo", "que tengo"):
            lines = []
            for c in self._cards().values():
                v = self.view(c)
                if v["assigned_here"] and v["flow"]["status"] != "Completada":
                    last = v["chain"]["steps"][-1] if v["chain"]["steps"] else None
                    where = f"{last['station']}: {last['detail'] or last['state']}" if last else v["flow"]["action"]
                    lines.append(f"- {v['effective']['ticket'] or 'sin ticket'} · {v['effective']['title']} → {where}")
            return {"intent": "estado", "reply": "\n".join(lines) or "No tienes historias abiertas."}
        return {"intent": "", "reply": "Entiendo estas órdenes: «mira lo que me han encargado y ponte a ello», «qué tengo», «fusiones», «daily», «para»."}

    # -- the browser, for what has no API on this workstation -----------------
    def _recipe_vars(self, cid: str, extra: dict | None = None) -> dict:
        v = self.card(cid)
        plan = v["observed"].get("planning") or {}
        out = {**v["effective"], "url": self.profile["planning"].get("url", ""), "row": plan.get("row", ""),
               "cell": f"{plan.get('column', '')}{plan.get('row', '')}", "value": v["effective"]["ticket"],
               "ticket_url": self.profile.ticket_url(v["effective"]["ticket"])}
        out.update(extra or {})
        return out

    def capture(self, cid: str, url: str) -> dict:
        """A screenshot of a page kept with the card, in the team folder so everyone can open it."""
        from ..browser import pw
        self._card(cid)
        if not re.match(r"https?://", url or ""):
            raise ValueError("Indica una dirección http o https.")
        name = time.strftime("%Y%m%d-%H%M%S") + ".png"
        folder = self.team / "evidencias" / re.sub(r"[^\w.-]", "_", cid)
        try:
            out = pw.capture(self.data, url, folder / name)
        except pw.BrowserError as e:
            raise ValueError(str(e))
        self.log.append(cid, "card.capture", {"file": name, "url": url, "title": out["title"]})
        return self.card(cid)

    def run_recipe(self, cid: str, name: str, extra: dict | None = None, headless: bool = False) -> dict:
        from ..browser import pw
        steps = self.profile["browser_recipes"].get(name) or pw.BUILTIN.get(name)
        if not steps:
            raise ValueError(f"No existe la receta «{name}».")
        folder = self.team / "evidencias" / re.sub(r"[^\w.-]", "_", cid)
        try:
            out = pw.run_recipe(self.data, steps, self._recipe_vars(cid, extra), folder, headless=headless)
        except (pw.BrowserError, KeyError) as e:
            raise ValueError(f"Receta «{name}»: {e}")
        for shot in out["shots"]:
            self.log.append(cid, "card.capture", {"file": Path(shot).name, "url": out["url"], "title": f"Receta {name}"})
        self.log.append(cid, "card.note", {"text": f"Receta de navegador «{name}» ejecutada ({out['steps']} pasos)"})
        return out

    # -- generated texts (no model involved) ---------------------------------
    def texts(self, cid: str) -> dict:
        return self._texts(self.card(cid))

    def _texts(self, v: dict) -> dict:
        p, rec = self.profile, v["effective"]
        scan = v["observed"].get("scan") or {}
        checks = "\n".join(f"- [{'x' if s['done'] else ' '}] {s['label']}" for s in v["flow"]["steps"])
        ctx = {"ticket": rec["ticket"] or "SIN-TICKET", "title": rec["title"], "details": rec["details"],
               "ticket_url": p.ticket_url(rec["ticket"]) or rec["ticket"], "checks": checks,
               "scan_summary": scan.get("summary") or "Sin informe de análisis en este puesto."}
        pending = [s["label"] for s in v["flow"]["steps"] if not s["done"]]
        last = [f"- {_day(h['ts'])} {h['author']}: {h['text']}" for h in v["history"][-5:]]
        handoff = "\n".join(filter(None, [
            f"{rec['ticket'] or '(sin ticket)'} · {rec['title']}",
            f"Estado: {v['flow']['status']}. Responsable: {rec['owner']}.",
            f"Repositorio: {rec['repo']} ({rec['component']})." if rec["repo"] else "",
            f"Rama: {rec['branch']}." if rec["branch"] else "",
            f"PR: {rec['pr']} hacia {rec['base'] or v['flow']['target']}." if rec["pr"] else "",
            f"Siguiente paso: {v['flow']['action']}",
            ("Falta: " + ", ".join(pending) + ".") if pending else "No falta ningún paso.",
            f"Bloqueo: {rec['blocker']}" if rec["blocker"] else "",
            ("Avisos: " + " ".join(d["text"] for d in v["drift"])) if v["drift"] else "",
            f"Nota: {rec['handoff']}" if rec["handoff"] else "",
            "Últimos movimientos:", *last,
        ]))
        comment = "\n".join(filter(None, [
            f"PR {rec['pr']} abierta hacia {rec['base'] or v['flow']['target']}." if rec["pr"] else "",
            f"Rama: {rec['branch']}." if rec["branch"] else "",
            f"Checks: {rec['ci']}" + (f" en {rec['tested']}." if rec["tested"] else "."),
            f"Seguridad: {scan['summary']}" if scan.get("summary") else "",
            f"Siguiente paso: {v['flow']['action']}",
        ]))
        return {
            "branch": v["flow"]["branchHint"] or p.branch_hint(rec),
            "commit": p.commit_message(rec["ticket"], "<qué cambia>") if rec["ticket"] else "",
            "pr_title": p["pr"]["title"].format(**ctx),
            "pr_body": re.sub(r"\n{3,}", "\n\n", p["pr"]["body"].format(**ctx) + (self._proof(v) if p["pr"].get("proof", True) else "")),
            "ticket_comment": comment, "handoff": handoff, "agent": self._agent_line(v),
        }

    def _proof(self, v: dict) -> str:
        """What backs this pull request, taken from what the harness observed. Nothing here is typed by anyone."""
        rec, ch, git = v["effective"], v["chain"], v["observed"].get("git") or {}
        checks = self.profile["chain"].get("checks") or {}
        cmds = list(checks.get(rec["repo"]) or checks.get("*") or [])
        lines = []
        if ch.get("checked_tip"):
            lines.append(f"Comprobaciones locales superadas en `{ch['checked_tip']}`" + (": " + ", ".join(f"`{c}`" for c in cmds) + "." if cmds else " (sin comandos de prueba configurados)."))
        rounds = sum(1 for s in ch.get("steps", []) if s.get("station") in ("comprobar", "ci") and "arreglo" in (s.get("detail") or ""))
        if rounds:
            lines.append(f"Vueltas de arreglo antes de pasar: {rounds}.")
        scan = v["observed"].get("scan") or {}
        if scan.get("summary"):
            lines.append("Análisis frente a la base: " + scan["summary"])
        reviewed = next((h for h in reversed(v["history"]) if h["text"].startswith("Revisó los cambios")), None)
        if reviewed:
            lines.append(f"Diff revisado por {reviewed['author']} antes del commit. " + reviewed["text"].split(". ", 1)[-1])
        if git.get("ahead"):
            lines.append(f"{git['ahead']} commit(s) sobre la base; último `{git.get('tip', '')}`.")
        if v.get("captures"):
            lines.append(f"{len(v['captures'])} captura(s) de evidencia guardadas con la historia.")
        eng = self.engine()
        if eng and any(s.get("station") == "trabajo" for s in ch.get("steps", [])):
            lines.append(f"Cambios propuestos por {eng['label']}" + (f" ({eng['model']})" if eng.get("model") else "") + " y aplicados por la cadena.")
        return ("\n\n## Prueba de trabajo\n" + "\n".join("- " + l for l in lines)) if lines else ""

    def _agent_line(self, v: dict) -> str:
        """One short English sentence to type into a coding assistant on a machine where nothing can be pasted."""
        p, rec, f = self.profile, v["effective"], v["flow"]
        if not rec["ticket"]:
            return "Find the existing Jira story first."
        head = f"Continue {rec['ticket']}."
        blocking = (v["observed"].get("scan") or {}).get("blocking") or []
        if blocking:
            b = blocking[0]
            return f"{head} Fix {len(blocking)} new security finding(s), first {b['rule']} in {b['file']}."
        step = next((s["id"] for s in f["steps"] if not s["done"]), "")
        base, mf, branch = p["branch"]["base"], p.merge_first(rec), rec["branch"] or f["branchHint"]
        return head + " " + {
            "component": "Confirm the repository and the component type.",
            "integration": "Check the exact name of the integration branch on the remote.",
            "branch": f"Create branch {branch} from updated {base}." + (f" Then merge origin/{mf}." if mf else ""),
            "merged_first": f"Merge origin/{mf} into {branch}.",
            "release": "Update the changelog and bump the version.",
            "pr": f"Open the pull request into {f['target']}.",
            "ci": "Check the failing pull request check." if rec["ci"] == "Fallidos" else "Verify the checks on the current commit.",
            "promotion": "Promote after validation and record the evidence.",
            "scan": "Verify the alert is closed after the default branch scan.",
        }.get(step, "Verify the next pending workflow step.")

    def daily(self, person: str = "", hours: float = 24) -> dict:
        person = person or self.author
        since = time.time() - hours * 3600
        done, nxt, blocked = [], [], []
        for card in self._cards().values():
            v = self.view(card)
            rec = v["effective"]
            name = f"{rec['ticket'] or 'Sin ticket'} · {rec['title']}"
            mine = [h["text"] for h in v["history"] if h["author"].casefold() == person.casefold() and h["ts"] >= since]
            if mine:
                done.append({"card": v["id"], "name": name, "items": list(dict.fromkeys(mine))})
            if (v["assigned_here"] if normalized(person) == normalized(self.author) else normalized(rec["owner"]) == normalized(person)) and v["flow"]["status"] != "Completada":
                (blocked if v["flow"]["status"] == "Bloqueada" else nxt).append({"card": v["id"], "name": name, "action": v["flow"]["action"]})
        lines = [f"Daily de {person} · {_dt.date.today().strftime('%d-%m')}", "", "Hecho:"]
        lines += [f"- {d['name']}: " + "; ".join(i[0].lower() + i[1:] for i in d["items"]) for d in done] or ["- Nada registrado."]
        lines += ["", "Siguiente:"] + ([f"- {n['name']}: {n['action']}" for n in nxt] or ["- Nada pendiente."])
        lines += ["", "Bloqueos:"] + ([f"- {b['name']}: {b['action']}" for b in blocked] or ["- Ninguno."])
        return {"person": person, "text": "\n".join(lines), "done": done, "next": nxt, "blocked": blocked}


def _day(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts).strftime("%d-%m %H:%M")
