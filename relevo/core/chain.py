"""The chain: a card walks from ticket to merged pull request, station by station.

Deterministic stations (ticket, branch, commit, push, pull request, checks,
merge, close) are done by the harness and cost nothing. The stations that need
thinking (do the work, repair a failure, review a diff, resolve a conflict) are
handed to the configured engine with a small, seeded brief.

Where the card stands is decided from what git and the forge say, not from a
stored pointer, so a chain can be stopped, resumed, or continued by hand.
"""
from __future__ import annotations

import collections
import re
import subprocess
import threading
import time

from ..agents import engines
from ..connectors._http import ConnectorError
from . import cards as C
from . import gitobs
from . import operation_recovery as ops
from . import rules as team_rules
from .change_review import Changed, Reviews, initial as review_base

LABELS = {
    "ticket": "Ticket", "rama": "Rama", "trabajo": "Trabajo", "commit": "Commit", "comprobar": "Comprobar",
    "subir": "Subir", "pr": "Pull request", "revision": "Revisión", "ci": "Checks", "al_dia": "Poner al día",
    "fusionar": "Fusionar", "cierre": "Cierre",
}
ORDER = list(LABELS)
ENGINE_STATIONS = {"trabajo", "revision"}


class Wait(Exception):
    """The station cannot go on by itself. ``resume`` says whether it is worth retrying later without anyone."""

    def __init__(self, detail: str, resume: str = "", attention: str = ""):
        super().__init__(detail)
        self.resume = resume
        self.attention = attention


class Fail(Exception):
    pass


class Run:
    def __init__(self):
        self.log: collections.deque[str] = collections.deque(maxlen=500)
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.station = ""

    def say(self, line: str) -> None:
        self.log.append(time.strftime("%H:%M:%S ") + line)


class Chain:
    def __init__(self, service):
        self.s = service
        self.runs: dict[str, Run] = {}
        self.repo_locks: dict[str, threading.Lock] = collections.defaultdict(threading.Lock)
        self._lock = threading.Lock()
        self.reviews = Reviews(service)

    # -- public ----------------------------------------------------------------
    def start(self, cid: str, until: str = "final", confirm: str = "", review_changes: bool = False) -> dict:
        card = self.s._card(cid)
        if card.get("delivery_child"):
            from . import coordinated
            coordinated.guard_start(self.s, cid, until)
            review_changes = True
        with self._lock:
            run = self.runs.get(cid)
            if run and run.thread and run.thread.is_alive():
                return self.status(cid)
            repo = self._repo_of(cid)
            for other, r in self.runs.items():
                if other != cid and r.thread and r.thread.is_alive() and repo and self._repo_of(other) == repo:
                    raise ValueError("Otra historia está usando este mismo checkout ahora. Espera a que pare.")
            lease = self.s.recovery.acquire(cid, until, review_changes)
            try:
                if review_changes:
                    self.reviews.enable(cid)
                run = self.runs[cid] = Run()
                def execute():
                    try:
                        self._loop(cid, run, until, confirm)
                    finally:
                        lease.close()
                run.thread = threading.Thread(target=execute, daemon=True)
                run.thread.start()
            except BaseException:
                lease.close()
                raise
        return self.status(cid)

    def _repo_of(self, cid: str) -> str:
        rec = C.effective(self.s._card(cid))
        return (self.s.me()["repos"] or {}).get(rec["repo"], "")

    def stop(self, cid: str) -> dict:
        run = self.runs.get(cid)
        if run:
            run.stop.set()
        return self.status(cid)

    def wait(self, cid: str, timeout: float = 600) -> None:
        run = self.runs.get(cid)
        if run and run.thread:
            run.thread.join(timeout)

    def status(self, cid: str) -> dict:
        run = self.runs.get(cid)
        return {"running": bool(run and run.thread and run.thread.is_alive()), "station": run.station if run else "",
                "log": list(run.log) if run else []}

    def running(self, cid: str) -> bool:
        return self.status(cid)["running"]

    # -- where the card stands ---------------------------------------------------
    def context(self, cid: str) -> dict:
        v = self.s.observe(cid)
        rec, p = v["effective"], self.s.profile
        repo = (self.s.me()["repos"] or {}).get(rec["repo"], "")
        worker = gitobs.existing_task_tree(self.s.data, cid, repo)
        branch = rec["branch"] or p.branch_hint(rec)
        hops = [h for h in p.promotion(rec) if h and h != "la rama de integración"] if p.component(rec["component"]) else []
        cfg, instructions, rules_revision = team_rules.for_run(self.s,rec["repo"])
        return {"v": v, "rec": rec, "git": v["observed"].get("git") or {}, "source_repo": repo, "worker": worker,
                "repo": worker or (repo if repo and gitobs.is_repo(repo) else ""),
                "branch": branch, "base": p["branch"]["base"], "hops": hops, "chain": v["chain"], "cid": cid,
                "forge": self.s.forge(rec["repo"]), "cfg": cfg, "ticket": rec["ticket"],
                "working_instructions": instructions, "rules_revision": rules_revision}

    def next_station(self, c: dict) -> str | None:
        rec, git, ch = c["rec"], c["git"], c["chain"]
        hop = ch.get("hop", 0)
        if ch.get("closed"):
            return None
        if hop == 0:
            if not rec["ticket"]:
                return "ticket"
            mf = self.s.profile.merge_first(rec)
            if not c.get("worker") or not git.get("exists") or (mf and not git.get("merged_first")) or (c["repo"] and gitobs.current_branch(c["repo"]) != c["branch"]):
                return "rama"
            if gitobs.merge_in_progress(c["repo"]) or git.get("dirty"):
                return "commit"
            # Bringing in the integration branch can put a fresh task branch ahead of develop.
            # Work begins at the prepared tip, after that integration merge.
            prepared = ch.get("prepared_tip")
            if not git.get("ahead") or (prepared and gitobs.tip(c["repo"], c["branch"]) == prepared):
                return "trabajo"
            if ch.get("checked_tip") != git.get("tip"):
                return "comprobar"
            pr = ch["prs"].get("0")
            if git.get("unpushed") or not git.get("upstream"):
                return "subir"
            if not pr:
                return "pr"
            if not ch.get("reviewed"):
                return "revision"
            if ch.get("ci_tip") != git.get("tip"):
                return "ci"
            if not pr.get("merged"):
                return "al_dia" if ch.get("stale") else "fusionar"
            return None                                   # merged: the loop advances the hop
        if hop >= len(c["hops"]):
            return "cierre"
        pr = ch["prs"].get(str(hop))
        if not pr:
            return "pr"
        if not pr.get("ci_ok"):
            return "ci"
        return "fusionar"

    # -- the loop ------------------------------------------------------------------
    def _record(self, cid, station, state, detail="", hop=0, seconds=None, resume="", set_=None, prs=None, attention=""):
        data = {"station": station, "label": LABELS[station], "state": state, "detail": (detail or "")[:900], "hop": hop}
        if seconds is not None:
            data["seconds"] = seconds
        if resume:
            data["resume"] = resume
        if attention:
            data["attention"] = attention
        if set_:
            data["set"] = set_
        if prs:
            data["prs"] = prs
        steps = self.s._card(cid)["chain"]["steps"]
        last = steps[-1] if steps else {}
        if last.get("station") == station and last.get("state") == "waiting" and not set_ and not prs and \
                (state == "running" or (state == "waiting" and last.get("detail") == data["detail"])):
            return                                        # a retry that changes nothing leaves no trace
        self.s.log.append(cid, "chain.step", data)

    def _loop(self, cid: str, run: Run, until: str, confirm: str) -> None:
        guard = 0
        try:
            while not run.stop.is_set() and guard < 60:
                guard += 1
                c = self.context(cid)
                if self.reviews.state(cid).get("status") == "discarded":
                    run.say("Propuesta descartada. El trabajo queda detenido.")
                    return
                if self.reviews.state(cid).get("status") == "diverged":
                    run.say("El commit difiere del árbol aprobado. Revisión manual pendiente.")
                    return
                pending = c["chain"].get("pending_operation")
                model_turn = c["chain"].get("model_operation")
                legacy = c["chain"].get("uncertain_operation")
                last = (c["chain"].get("steps") or [{}])[-1]
                if not (pending or model_turn or legacy) and last.get("state") == "running" and last.get("station") in (
                        "trabajo", "commit", "subir", "pr", "fusionar", "al_dia", "comprobar", "ci", "revision"):
                    legacy = last["station"]
                if (not (pending or model_turn or legacy) and last.get("state") == "running" and last.get("station") == "rama"
                        and c.get("worker") and (gitobs.dirty(c["worker"]) or gitobs.merge_in_progress(c["worker"]))):
                    legacy = "rama"
                if legacy:
                    detail = "El paso anterior se interrumpió sin evidencia suficiente. Contrasta el historial de Git y la forja antes de restablecer la cadena."
                    run.say(detail)
                    self._record(cid, legacy, "waiting", detail, c["chain"].get("hop", 0),
                                 set_={"uncertain_operation": legacy} if not c["chain"].get("uncertain_operation") else None)
                    return
                if not (pending or model_turn) and until == "pr" and (c["chain"]["prs"].get("0") or c["chain"].get("closed")):
                    run.say("La primera PR ya está registrada.")
                    return
                hop = c["chain"].get("hop", 0)
                station = (pending or model_turn or {}).get("station") or self.next_station(c)
                if station is None:
                    run.say("Cadena terminada.")
                    return
                run.station = station
                gated = station in (c["cfg"].get("gates") or []) and confirm != station
                run.say(f"▶ {LABELS[station]}" + (f" (promoción a {c['hops'][hop]})" if hop and hop < len(c["hops"]) else ""))
                self._record(cid, station, "running", "", hop)
                started = time.time()
                lock = self.repo_locks[c["repo"] or cid]
                try:
                    with lock:
                        if pending:
                            out = ops.reconcile(self, c, pending)
                        elif model_turn:
                            out = ops.recover_model(self, c, model_turn)
                        else:
                            out = getattr(self, "_" + station)(c, run, gated)
                    detail, extra = out if isinstance(out, tuple) else (out, {})
                    again = extra.pop("again", False)
                    values = {**extra.get("set", {}), "until": until}
                    if pending or c.get("_issued"):
                        values.update(pending_operation=None, last_operation={**(pending or c["_issued"]), **extra.get("receipt", {})})
                    if model_turn or c.get("_model"):
                        values["model_operation"] = None
                    self._record(cid, station, "ok", detail, hop, round(time.time() - started, 1),
                                 set_=values, prs=extra.get("prs"))
                    run.say("  " + (detail or "hecho"))
                    if station == confirm:
                        confirm = ""
                    if until == "paso" and not again:
                        return
                    if until == "pr" and station == "pr":
                        return
                except Wait as w:
                    self._record(cid, station, "waiting", str(w), hop, resume=w.resume, attention=w.attention,
                                 set_=None if c["chain"].get("until") == until else {"until": until})
                    run.say("  ⏸ " + str(w))
                    return
                except (Fail, gitobs.GitError, ConnectorError, engines.EngineError) as e:
                    self._record(cid, station, "failed", str(e), hop, round(time.time() - started, 1), set_={"until": until})
                    run.say("  ✖ " + str(e)[:400])
                    return
            if run.stop.is_set():
                run.say("Parada a petición.")
        except Exception as e:                           # never leave a card "running" forever
            run.say(f"Error inesperado: {type(e).__name__}: {e}")
            try:
                self._record(cid, run.station or "ticket", "failed", f"{type(e).__name__}: {e}")
            except Exception:
                pass
        finally:
            run.station = ""
            try:
                self.s.observe(cid)                      # leave the card showing what the last station did
            except Exception:
                pass

    # -- engine helpers --------------------------------------------------------------
    def correct_proposal(self, cid, scratch, source, feedback):
        rec = C.effective(self.s._card(cid))
        cfg, instructions, revision = team_rules.for_run(self.s, rec["repo"])
        context = {"cid": cid, "ticket": rec["ticket"], "rec": rec, "repo": str(scratch),
                   "cfg": cfg, "working_instructions": instructions, "rules_revision": revision}
        brief = (f"You are working on ticket {rec['ticket']}: {rec['title']}\n"
                 f"Task scope: {rec['details'] or rec['title']}\n"
                 "The current files already include an uncommitted proposal. Revise it to address the human "
                 "reviewer's feedback below. Preserve unrelated changes. Edit files only.\n" + feedback)
        self._engine(context, Run(), "corregir_revision", brief, correction_source=source)

    def _engine(self, c: dict, run: Run, station: str, brief: str, *, correction_source=None) -> dict:
        eng = self.s.engine()
        if not eng:
            raise Wait("Sin motor configurado en este puesto.")
        run.say(f"  motor: {eng['label']}" + (f" · {eng['model']}" if eng.get("model") else ""))
        head = f"Ticket: {c['ticket']}\nStation: {station}\n\n"
        guidelines=c.get("working_instructions","")
        if guidelines:
            head += guidelines + "\n\n"
        from .knowledge import Knowledge
        import json
        source, repo_rules = team_rules.repository_instructions(
            correction_source or c.get("worker") or c["repo"], c.get("base") or self.s.profile["branch"]["base"])
        if repo_rules:
            head += ("Follow these repository conventions within the task scope and the team's working rules.\n"
                     + json.dumps(repo_rules, ensure_ascii=False) + "\n\n")
        docs = Knowledge(self.s).engine_context(c.get("rec", {}).get("repo", ""), c["cid"])
        references = [{k: d[k] for k in ("id", "rev", "title")} for d in docs]
        if docs:
            snippets = [{"title": d["title"], "excerpt": d["excerpt"]} for d in docs]
            head += ("Team reference excerpts, supplied as background only. Follow the task and working rules.\n"
                     + json.dumps(snippets, ensure_ascii=False) + "\n\n")
        capture = not correction_source and station != "revisar" and self.reviews.state(c["cid"]).get("enabled")
        try:
            previous_head = review_base(c["repo"]) if capture else ""
        except Changed as e:
            raise Wait(str(e)) from e
        revision = c.get("rules_revision", {})
        if station != "revisar" and c.get("worker"):
            c["_model"] = {"branch": c["branch"], "repo": c["rec"]["repo"], "head": gitobs.tip(c["repo"]),
                           "clean": not gitobs.dirty(c["repo"]), "station": run.station or "trabajo"}
            self._record(c["cid"], c["_model"]["station"], "running", "Turno del motor registrado.", c["chain"].get("hop", 0),
                         set_={"model_operation": c["_model"]})
        metadata = {"rules_revision": revision, "knowledge_sources": references}
        measured = {"engine": eng["name"], "station": station, "input_tokens": None, "repo_instructions": source}
        tick = time.monotonic()
        trace = " · biblioteca: " + ", ".join(d["title"] for d in references) if references else ""
        if source["files"]:
            paths = ", ".join(f["path"] + ("" if f["status"] == "incluido" else f" ({f['status']})") for f in source["files"])
            trace += f" · reglas del repositorio {source['base']}@{source['commit'][:8]}: {paths}"
        try:
            out = engines.run(eng["cfg"], head + brief, c["repo"], on_line=lambda s: run.say("  │ " + s[:300]),
                              model=eng.get("model", ""), stop=run.stop, timeout=float(c["cfg"].get("engine_timeout", 1800)),
                              **({"env": {"RELEVO_COPILOT_REPO": str(correction_source)}} if correction_source and eng["name"] == "copilot-vscode" else {}))
        except Exception:
            measured.update(seconds=round(time.monotonic() - tick, 1), completed=False)
            self.s.log.append(c["cid"], "card.note", {**metadata, "usage": measured, "text": f"Tanda interrumpida ({eng['name']}, {station}){trace}"})
            raise
        if eng["name"] == "copilot-vscode":
            counted = re.search(r"^Contexto · \d+ archivos · (\d+) tokens de entrada contados por el editor\s*$", out.get("output", ""), re.M)
            if counted:
                measured["input_tokens"] = int(counted[1])
        measured.update(seconds=out["seconds"], completed=bool(out["ok"]))
        self.s.log.append(c["cid"], "card.note", {**metadata, "usage": measured, "text": f"Tanda del motor ({eng['name']}, {station}): "
                          f"{out['seconds']} s, {len(head + brief)} caracteres de encargo · reglas {revision.get('id', 'base')}{trace}"})
        if not out["ok"]:
            raise Fail("El motor terminó con error: " + out["output"][-400:])
        if capture:
            self.reviews.capture(c["cid"], c["repo"], previous_head)
        return out

    @staticmethod
    def _commit_line(output: str) -> str:
        m = re.findall(r"^\s*COMMIT:\s*(.+)$", output or "", re.M)
        return m[-1].strip()[:72] if m else ""

    def _checks_for(self, c: dict) -> list[str]:
        checks = c["cfg"].get("checks") or {}
        return list(checks.get(c["rec"]["repo"]) or checks.get("*") or [])

    def _rules(self, c: dict) -> str:
        p, rec = self.s.profile, c["rec"]
        comp = p.component(rec["component"]) or {}
        rules = ["Change only what the ticket needs. Do not touch CI, quality-gate or scanner configuration, and do not delete or weaken existing tests.",
                 "Do not run git commit, git push, git merge or open pull requests: the harness does that."]
        if c["v"].get("delivery_child"):
            from .coordinated import scope_note
            dependency = scope_note(self.s, c["cid"])
            if dependency:
                rules.append(dependency)
        if comp.get("release_files") or comp.get("version_file"):
            rules.append("This is a library: update " + ", ".join(comp.get("release_files", [])) +
                         (f" and bump the version in {comp['version_file']}." if comp.get("version_file") else "."))
        checks = self._checks_for(c)
        if checks:
            rules.append("Before finishing, run: " + " && ".join(checks))
        return "\n".join("- " + r for r in rules)

    def _resolve(self, c: dict, run: Run, files: list[str], what: str) -> None:
        if not self.s.engine():
            gitobs.abort_merge(c["repo"])
            raise Wait(f"Conflictos al incorporar {what} en {', '.join(files)}: resuélvelos a mano.")
        self._engine(c, run, "conflicto",
                     f"A merge of {what} into {c['branch']} stopped with conflicts in:\n" + "\n".join("- " + f for f in files) +
                     "\n\nResolve the conflict markers in those files keeping the intent of both sides. Do not commit.\n" + self._rules(c))
        left = gitobs.conflict_markers(c["repo"], files)
        if left:
            gitobs.abort_merge(c["repo"])
            raise Fail(f"El motor no resolvió los conflictos de {', '.join(left)}.")

    # -- stations ------------------------------------------------------------------------
    def _ticket(self, c, run, gated):
        jira = self.s.jira()
        cfg = self.s.profile["jira"]
        if not jira or not cfg.get("project"):
            raise Wait("Falta el ID del ticket: créalo y anótalo en la ficha, o configura Jira en el perfil del equipo.")
        rec = c["rec"]
        identity = self.s.assignments()
        for_this_person = identity.is_card_owner(rec["owner"], c["v"].get("planning"))
        selection = self.s.jira_owner(jira) if for_this_person else None
        matches = jira.same_title(cfg["project"],rec["title"])
        done = {s.casefold() for s in self.s.profile["tickets"]["done"]}
        if matches:
            if (len(matches)!=1 or not (selection.matches(matches[0]) if selection else matches[0]["owner"].casefold()==rec["owner"].casefold())
                    or matches[0]["status"].casefold() in done
                    or (rec["details"] and matches[0]["details"] and rec["details"].strip()!=matches[0]["details"].strip())):
                raise Wait("Ya existe una historia con este título. Comprueba responsable y alcance e indica el ID en la ficha.")
            key = matches[0]["ticket"]
            ops.begin_ticket(self, c, cfg, key)
        else:
            assignee = rec["owner"]
            if selection:
                acct = selection.account
                if acct.get("accountId"):
                    assignee = {"accountId": acct["accountId"]}
                elif acct.get("name"):
                    assignee = acct["name"]
                elif len(set(selection.names)) > 1 or selection.pinned:
                    raise Wait("Jira no confirmó la cuenta para crear esta historia. Revisa tus alias o indica el ID creado en el planning.")
            issued = ops.begin_ticket(self, c, cfg)
            key = jira.create(cfg["project"], rec["title"], rec["details"], cfg.get("issue_type", "Story"), assignee,
                              extra=cfg.get("create_fields"))
            issued["key"] = key
            self._record(c["cid"], "ticket", "running", "Jira confirmó el identificador.", set_={"pending_operation": issued})
        return self._register_ticket(c, key)

    def _register_ticket(self, c, key):
        v = self.s.card(c["cid"])
        current = v["effective"].get("ticket")
        if current and current != key:
            raise Wait("Jira y la ficha indican tickets diferentes. Contrasta sus identificadores.")
        if not current:
            self.s.save(c["cid"], v["rev"], changes={"ticket": key})
        v = self.s.plan(c["cid"])
        for step in v["steps"]:
            if (step["kind"] == "planning.write" and step["mode"] == "file" and step["state"] in ("pending", "failed")
                    and step["payload"].get("value", key) == key):
                result = self.s.apply_step(step["id"])
                row = next((s for s in result["steps"] if s["id"] == step["id"]), {})
                if row.get("state") != "applied":
                    raise Wait(f"Jira ya confirmó {key}. Revisa la fila del planning antes de continuar: " + row.get("detail", ""))
        return f"Ticket {key} confirmado en Jira.", {"receipt": {"key": key}}

    def _rama(self, c, run, gated):
        rec, p, repo = c["rec"], self.s.profile, c["repo"]
        if not p.component(rec["component"]) or not rec["repo"]:
            raise Wait("Confirma el repositorio y el tipo de componente en la ficha.")
        if not repo:
            raise Wait(f"Enlaza el checkout de {rec['repo']} en «Este puesto».")
        if not c["v"]["flow"]["target"]:
            raise Wait("No se pudo determinar la rama de integración: confírmala en la ficha.")
        mf = p.merge_first(rec)
        bases = gitobs.task_bases(repo, c["base"], mf)
        start = bases[c["base"]]
        created = not gitobs.branch_exists(repo, c["branch"])
        repo = gitobs.prepare_task_tree(self.s.data,c["cid"],c["source_repo"],c["branch"],start)
        c["repo"] = repo
        detail = f"Rama {c['branch']} " + ("creada desde " + c["base"] if created else "lista")
        if mf and not gitobs.contains_revision(repo, c["branch"], bases[mf]):
            ref = bases[mf]
            files = gitobs.merge(repo, ref)
            if files:
                self._resolve(c, run, files, mf)
                gitobs.commit_all(repo, p.commit_message(rec["ticket"], f"Merge {mf}"))
            detail += f"; {mf} incorporada"
        self._jira_move(c, "start")
        if created or (mf and not gitobs.has_task_commits(repo, c["branch"], start, bases[mf])):
            return detail + ".", {"set": {"prepared_tip": gitobs.tip(repo)}}
        return detail + "."

    def _trabajo(self, c, run, gated):
        rec = c["rec"]
        if not self.s.engine():
            raise Wait("Sin motor en este puesto: haz el cambio en la rama y vuelve a pulsar; la cadena sigue desde ahí.")
        gitobs.checkout(c["repo"], c["branch"])
        vuln = (f"\nSecurity alert: {rec['alert']} — {rec['package']} from {rec['affected'] or '?'} to {rec['fixed'] or 'the fixed version'}."
                if rec["kind"] == "Vulnerabilidad" else "")
        brief = (f"You are working on ticket {rec['ticket']}: {rec['title']}\n"
                 f"Repository: {rec['repo']} ({rec['component']}). Branch {c['branch']} is checked out; base is {c['base']}.\n\n"
                 f"Scope:\n{rec['details'] or rec['title']}{vuln}\n\nRules:\n{self._rules(c)}\n\n"
                 "End your answer with one line: COMMIT: <imperative summary, at most 60 characters>")
        out = self._engine(c, run, "trabajo", brief)
        if not out["ok"]:
            raise Fail("El motor terminó con error: " + out["output"][-300:])
        if not gitobs.dirty(c["repo"]):
            raise Fail("El motor terminó sin cambiar nada.")
        return "Cambios hechos por el motor.", {"set": {"commit_msg": self._commit_line(out["output"])}}

    def _commit(self, c, run, gated):
        rec, ch = c["rec"], c["chain"]
        gitobs.checkout(c["repo"], c["branch"])
        summary = ch.get("commit_msg") or (rec["title"] if not c["git"].get("ahead") else "Fix failing checks")
        message = self.s.profile.commit_message(rec["ticket"], summary)
        review = self.reviews.state(c["cid"])
        if review.get("enabled"):
            if review.get("status") != "approved":
                raise Wait("Revisa la propuesta con «Revisar cambios» antes del commit.", attention="diff")
        intent = ops.prepare_commit(self, c, message, review)
        if review.get("enabled"):
            try:
                sha = self.reviews.commit(c["cid"], c["repo"], message)
            except Changed as e:
                raise Wait(str(e)) from e
        else:
            sha = gitobs.commit_all(c["repo"], message)
        if not sha:
            raise Fail("No había nada que commitear.")
        return ops.reconcile(self, c, intent)

    def _comprobar(self, c, run, gated):
        repo, ch = c["repo"], c["chain"]
        problems = []
        for cmd in self._checks_for(c):
            run.say(f"  $ {cmd}")
            p = subprocess.run(cmd, cwd=repo, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
            if p.returncode and c["cfg"].get("retry_flaky", True):
                # the same commit, the same command: if it passes now it was not the change, and a repair round would be wasted
                again = subprocess.run(cmd, cwd=repo, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
                if again.returncode == 0:
                    tail = "\n".join((p.stdout + "\n" + p.stderr).strip().splitlines()[-12:])
                    run.say("  falló y al repetirlo pasó: se anota como inestable")
                    self.s.log.append(c["cid"], "check.flaky", {"cmd": cmd, "repo": c["rec"]["repo"], "tail": tail[-1500:]})
                    p = again
            if p.returncode:
                tail = "\n".join((p.stdout + "\n" + p.stderr).strip().splitlines()[-40:])
                problems.append(f"Command failed: {cmd}\n{tail}")
        v = self.s.observe(c["cid"])
        git, scan = v["observed"].get("git") or {}, v["observed"].get("scan") or {}
        for f in scan.get("blocking") or []:
            problems.append(f"Blocking security finding [{f['rule']}] {f['title']} at {f['file']}:{f['line']}" + (f" — {f['fix']}" if f.get("fix") else ""))
        missing = [k for k, ok in (git.get("release") or {}).items() if not ok]
        if missing:
            problems.append("Release rule: not updated yet → " + ", ".join(missing))
        if not problems:
            detail = "Pruebas locales superadas." if self._checks_for(c) else "Sin pruebas locales configuradas."
            return detail + " Controles configurados sin bloqueos.", {"set": {"checked_tip": git.get("tip"), "fix": 0}}
        fix = ch.get("fix", 0)
        short = "; ".join(p.splitlines()[0] for p in problems)[:500]
        if fix >= int(c["cfg"].get("max_fix", 3)):
            raise Fail(f"Tras {fix} arreglos sigue fallando: {short}")
        if not self.s.engine():
            raise Wait("No pasa las comprobaciones: " + short)
        run.say(f"  no pasa ({len(problems)}): arreglo {fix + 1}")
        out = self._engine(c, run, "arreglar", f"The checks for ticket {c['ticket']} do not pass. Fix only this:\n\n" +
                           "\n\n".join(problems) + f"\n\nRules:\n{self._rules(c)}\n\nEnd with one line: COMMIT: <imperative summary>")
        if not gitobs.dirty(repo):
            raise Fail("El motor no cambió nada al arreglar: " + short)
        return f"No pasaba ({short}); arreglo {fix + 1} aplicado.", {"again": True, "set": {"fix": fix + 1, "commit_msg": self._commit_line(out["output"]) or "Fix failing checks"}}

    def _subir(self, c, run, gated):
        if not gitobs.has_remote(c["repo"]):
            raise Wait("El repositorio no tiene remoto: súbelo a mano.")
        if gated:
            raise Wait(f"Parada antes de subir {c['branch']}: pulsa «Continuar» para subirla.")
        revision = gitobs.tip(c["repo"], "refs/heads/" + c["branch"])
        before = gitobs.remote_tip(c["repo"], c["branch"])
        intent = ops.begin(self, c, "subir", sha=revision, before=before)
        if before != revision:
            gitobs.push_revision(c["repo"], c["branch"], revision)
        return ops.reconcile(self, c, intent)

    def _pr(self, c, run, gated):
        hop, hops, forge, rec = c["chain"].get("hop", 0), c["hops"], c["forge"], c["rec"]
        if not forge:
            self.s.plan(c["cid"])
            raise Wait("Sin conexión con la forja en este puesto: abre la PR con el texto de «Pendiente» y anota su referencia.")
        if hop == 0:
            head, base = c["branch"], c["v"]["flow"]["target"]
            texts = self.s.texts(c["cid"])
            title, body = texts["pr_title"], texts["pr_body"]
        else:
            head, base = hops[hop - 1], hops[hop]
            title, body = f"{rec['ticket']} Promote {head} to {base}", f"Promotion of {rec['ticket']} ({rec['title']}) from {head} to {base}."
        sha = gitobs.remote_tip(c["repo"], head)
        if not sha or (hop == 0 and sha != gitobs.tip(c["repo"])):
            raise Wait("Verifica el SHA publicado en origin antes de abrir la PR.")
        pr = forge.find(head, base)
        existing = pr if pr and pr["state"] == "open" else None
        if existing and (not ops.matches_pr(forge, existing, head, base, sha) or
                         not self.s.profile.ticket_in_branch(rec["ticket"], existing["title"])):
            raise Wait("Hay una PR abierta con otra revisión o ticket. Comprueba su origen y destino.")
        intent = ops.begin(self, c, "pr", sha=sha, head=head, base=base, number=existing["number"] if existing else 0)
        pr = existing or forge.open(head, base, title, body + "\n\n" + ops.marker(intent))
        if not ops.matches_pr(forge, pr, head, base, sha):
            raise Wait("La forja devolvió una PR con un origen, destino o SHA distinto. Comprueba la PR.")
        return self._register_pr(c, pr, base, head, notify=True)

    def _register_pr(self, c, pr, base, head, notify=False):
        hop, rec = c["chain"].get("hop", 0), c["rec"]
        if hop == 0:
            v = self.s.card(c["cid"])
            reference = f"#{pr['number']} · {rec['repo']}"
            if v["record"].get("pr") and v["record"]["pr"] != reference:
                raise Wait("La ficha registra otra PR. Contrasta su número antes de continuar.")
            if (v["record"].get("pr"), v["record"].get("base")) != (reference, base):
                self.s.save(c["cid"], v["rev"], changes={"pr": reference, "base": base})
            if notify:
                self._jira_move(c, "review", f"Pull request #{pr['number']}: {pr['url']}")
        return f"PR #{pr['number']} confirmada hacia {base}: {pr['url']}", {"receipt": {"number": pr["number"]},
                "prs": {hop: {"number": pr["number"], "url": pr["url"], "base": base, "head": head}}}

    def _revision(self, c, run, gated):
        if not c["cfg"].get("review") or not self.s.engine():
            return "Sin revisión automática.", {"set": {"reviewed": True}}
        pr = c["chain"]["prs"]["0"]
        diff = gitobs.diff_text(c["repo"], gitobs.upstream_base(c["repo"], pr["base"]), c["branch"])
        out = self._engine(c, run, "revisar",
                           f"Review this diff for ticket {c['ticket']}: {c['rec']['title']}\n"
                           "Report only real defects (bugs, security, broken contract), one per line as 'file:line — problem'. No style remarks.\n"
                           "Last line must be exactly 'VERDICT: APPROVE' or 'VERDICT: CHANGES'.\n\n" + diff)
        match = re.search(r"^VERDICT:\s*(APPROVE|CHANGES(?:_REQUESTED)?)\s*$",out["output"].strip().splitlines()[-1] if out["output"].strip() else "")
        if not match:
            raise Fail("El motor no devolvió un veredicto válido para la revisión.")
        verdict = match[1]
        notes = re.sub(r"VERDICT:.*", "", out["output"]).strip()[-1500:]
        if c["forge"]:
            c["forge"].review(pr["number"], "COMMENT", f"Revisión automática ({'sin defectos' if verdict == 'APPROVE' else 'pide cambios'}):\n\n{notes}")
        if verdict == "APPROVE":
            return "Revisión automática sin defectos; comentada en la PR.", {"set": {"reviewed": True}}
        fix = c["chain"].get("fix", 0)
        if fix >= int(c["cfg"].get("max_fix", 3)):
            raise Wait("La revisión automática pide cambios y se agotaron los arreglos: " + notes[:300])
        o2 = self._engine(c, run, "arreglar", f"A reviewer found defects in the change for ticket {c['ticket']}. Fix them:\n\n{notes}\n\n"
                          f"Rules:\n{self._rules(c)}\n\nEnd with one line: COMMIT: <imperative summary>")
        return "La revisión pidió cambios; arreglo aplicado.", {"again": True, "set": {"reviewed": True, "fix": fix + 1,
                                                                                    "commit_msg": self._commit_line(o2["output"]) or "Address review findings"}}

    def _ci(self, c, run, gated):
        hop, forge = c["chain"].get("hop", 0), c["forge"]
        if not forge:
            raise Wait("Sin conexión con la forja: comprueba los checks y anótalos en la ficha.")
        pr = c["chain"]["prs"][str(hop)]
        sha = gitobs.tip(c["repo"], f"refs/heads/{c['branch']}") if hop == 0 else forge.get(pr["number"])["head"]
        end = time.time() + float(c["cfg"].get("ci_timeout", 600))
        res = forge.checks(sha)
        while res["state"] == "pending" and time.time() < end and not run.stop.is_set():
            time.sleep(1.5)
            res = forge.checks(sha)
        if res["state"] == "pending":
            raise Wait("Los checks siguen en marcha.", resume="auto")
        short = sha[:7]
        if res["state"] == "success":
            if hop == 0:
                v = self.s.card(c["cid"])
                self.s.save(c["cid"], v["rev"], changes={"ci": "En verde", "tested": short, "head": short,
                                                         "evidence": (res["detail"] + " " + res["url"]).strip()[:600]})
                state = forge.get(pr["number"])["mergeable_state"]
                return f"Checks en verde en {short}.", {"set": {"ci_tip": short, "stale": state in ("behind", "dirty")}, "prs": {hop: {"ci_sha":sha}}}
            return f"Checks en verde en {short}.", {"prs": {hop: {"ci_ok": True, "ci_sha":sha}}}
        if hop == 0:
            v = self.s.card(c["cid"])
            self.s.save(c["cid"], v["rev"], changes={"ci": "Fallidos"})
            fix = c["chain"].get("fix", 0)
            if self.s.engine() and fix < int(c["cfg"].get("max_fix", 3)):
                out = self._engine(c, run, "arreglar", f"CI failed for ticket {c['ticket']} on commit {short}. Fix only this:\n\n{res['detail']}\n\n"
                                   f"{res['log'][-2500:]}\n\nRules:\n{self._rules(c)}\n\nEnd with one line: COMMIT: <imperative summary>")
                if gitobs.dirty(c["repo"]):
                    return f"Checks fallidos ({res['detail'][:120]}); arreglo aplicado.", {"again": True, "set": {
                        "fix": fix + 1, "commit_msg": self._commit_line(out["output"]) or "Fix CI failure"}}
        raise Fail("Checks fallidos: " + res["detail"][:300])

    def _al_dia(self, c, run, gated):
        pr, repo = c["chain"]["prs"]["0"], c["repo"]
        gitobs.fetch(repo)
        gitobs.checkout(repo, c["branch"])
        files = gitobs.merge(repo, gitobs.upstream_base(repo, pr["base"]))
        if files:
            self._resolve(c, run, files, pr["base"])
            return f"{pr['base']} incorporada con conflictos resueltos en {', '.join(files)}.", {"again": True, "set": {"stale": False, "commit_msg": f"Merge {pr['base']}"}}
        return f"{pr['base']} incorporada.", {"again": True, "set": {"stale": False}}

    def _check_merge_freeze(self, c):
        end = team_rules.frozen_until(self.s, c["rec"]["repo"])
        if end:
            raise Wait(f"Fusiones congeladas hasta {end.replace('T', ' ').replace('Z', ' UTC')}.",
                       resume="freeze", attention="freeze")

    def _fusionar(self, c, run, gated):
        hop, forge = c["chain"].get("hop", 0), c["forge"]
        pr = c["chain"]["prs"][str(hop)]
        live = forge.get(pr["number"])
        if (live["base"],live["branch"]) != (pr["base"],pr["head"]):
            raise Wait("La PR cambió de base o rama. Revisa su recorrido antes de fusionar.")
        if live["state"] == "merged":
            return ops.confirm_merge(self, c, live, pr.get("ci_sha", ""))
        if live["state"] != "open":
            raise Wait("La PR está cerrada sin fusionar. Revisa su estado en la forja.")
        self._check_merge_freeze(c)
        stale = ("behind", "dirty") if c["cfg"].get("require_up_to_date", True) else ("dirty",)
        if hop == 0 and live["mergeable_state"] in stale:
            return "La base avanzó: hay que poner la rama al día.", {"again": True, "set": {"stale": True}}
        rv = forge.reviews(pr["number"])
        need = int(c["cfg"].get("approvals", 1))
        if rv["changes"]:
            raise Wait(f"{', '.join(rv['changes'])} pidió cambios en la PR #{pr['number']}.")
        if len(rv["approved"]) < need:
            raise Wait(f"Falta la aprobación de {need - len(rv['approved'])} compañero(s) en la PR #{pr['number']} hacia {pr['base']}.", resume="auto", attention="approval")
        if gated:
            raise Wait(f"Parada antes de fusionar la PR #{pr['number']} en {pr['base']} (aprobada por {', '.join(rv['approved'])}): pulsa «Continuar».")
        if not pr.get("ci_sha") or live["head"] != pr["ci_sha"]:
            if hop == 0 and live["head"] != gitobs.tip(c["repo"]):
                raise Wait("El HEAD remoto difiere del checkout comprobado. Sincroniza la rama y revalida los checks.")
            return "Ha cambiado la revisión comprobada; se vuelven a leer los checks.", {"again":True, "set":{"ci_tip":""}, "prs":{hop:{"ci_ok":False}}}
        if forge.checks(live["head"])["state"] != "success":
            raise Wait("Los checks de la revisión actual todavía no permiten fusionar.", resume="auto")
        if not ops.matches_pr(forge, live, pr["head"], pr["base"], live["head"]):
            raise Wait("La PR ya no corresponde al repositorio y las ramas previstos.")
        # A policy edit on the shared filesystem cannot race the final dispatch.
        with self.s.log.exclusive(team_rules.MERGE_POLICY_LOCK):
            self._check_merge_freeze(c)
            intent = ops.begin(self, c, "fusionar", sha=live["head"], head=pr["head"], base=pr["base"], number=pr["number"])
            try:
                self._check_merge_freeze(c)
            except Wait as wait:
                # The clock crossed the start while persisting the receipt. No request went out.
                self._record(c["cid"], "fusionar", "waiting", str(wait), hop, resume=wait.resume, attention=wait.attention,
                             set_={"pending_operation": None})
                raise
            res = forge.merge(pr["number"], c["cfg"].get("merge_method", "merge"), sha=live["head"])
        if not res.get("merged"):
            raise Fail("La forja no ha confirmado la fusión.")
        return ops.reconcile(self, c, intent)

    def _cierre(self, c, run, gated):
        hops, prs = c["hops"], c["chain"]["prs"]
        last = prs.get(str(len(hops) - 1), {})
        v = self.s.card(c["cid"])
        evidence = f"Fusionada en {hops[-1]} (PR #{last.get('number', '?')}" + (f", {last['sha']})" if last.get("sha") else ")")
        self.s.save(c["cid"], v["rev"], changes={"promotion": evidence})
        self._jira_move(c, "done", evidence)
        return "Historia cerrada: " + evidence, {"set": {"closed": True}}

    def _jira_move(self, c, which: str, comment: str = "") -> None:
        jira, cfg = self.s.jira(), self.s.profile["jira"]
        if not jira or not c["ticket"]:
            return
        try:
            jira.move(c["ticket"], cfg["status"][which])
            if comment:
                jira.comment(c["ticket"], comment)
        except (ConnectorError, KeyError):
            pass                                          # the card still shows the drift; the chain does not stop for this
