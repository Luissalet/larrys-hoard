"""Discover this workstation owner's open assignments and dispatch them to the first PR."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from datetime import date, datetime, timedelta

from ..connectors._http import ConnectorError
from ..connectors.jira_csv import folded, records
from . import gitobs

EXAMPLE = "Mira qué me han encargado hoy, crea las tareas de Jira y las ramas en los repos que toquen y ponte a ello"


def _words(value):
    return " ".join(re.findall(r"[\w-]+", folded(value)))


_COMPONENTS = {"libreria":"Librería", "biblioteca":"Librería", "lambda":"Lambda",
               "fargate":"Fargate", "servicio":"Servicio", "proceso":"Proceso", "tarea":"Tarea"}


def _order(command):
    original = _words(command)
    preview = original.startswith("vista previa ")
    if preview:
        original = original.removeprefix("vista previa ")
    text = re.sub(r" solo (?:las )?asignadas hoy$", "", original)
    scope_today = original != text
    component = ""
    only = re.search(r"(?:^| )(?:(empieza|empieza a trabajar|arranca) )?solo (?:por )?(?:(?:las|los) )?"
                     r"(librerias?|bibliotecas?|lambdas?|fargates?|servicios?|procesos?|tareas?)$", text)
    requested_start = bool(only and only[1])
    if only:
        component = _COMPONENTS[only[2].removesuffix("s")]
        text = re.sub(r" y$", "", text[:only.start()].strip())
    sender = ""
    by = re.fullmatch(r"(?:mira |consulta |revisa )?(?:lo )?que me ha (?:asignado|encargado) "
                      r"([a-z][a-z-]*(?: [a-z][a-z-]*){0,4}?)(?: hoy)?", text)
    if by:
        sender = by[1]
        text = "consulta mi jornada"
    day = r"(?:mira |consulta |revisa )?(?:lo )?que (?:me han encargado|me han asignado|me toca|tengo asignado)(?: hoy)?"
    execute = day + r" (?:y )?crea las tareas(?: de jira)? y las ramas(?: en los repos(?:itorios)? que toquen)? y ponte a ello"
    simple_day = text in {"consulta mi jornada","ver mis encargos","que tengo hoy","revisa mis encargos","consulta mis encargos"}
    if re.fullmatch(execute, text) or re.fullmatch(day + " y ponte a ello", text) or text in {"empieza mi jornada","inicia mi jornada","ponte a ello"}:
        mode = "execute"
    elif re.fullmatch(day, text) or simple_day or (not text and component):
        mode = "execute" if requested_start else "preview"
    else:
        raise ValueError("Prueba «Consulta mi jornada» o «Revisa mis encargos y empieza sólo por las librerías».")
    return ("preview" if preview else mode), {"component":component, "assigned_by":sender}, scope_today


def intent(command):
    return _order(command)[0]


def _groups(items):
    """Connected components by ticket or exact title. Conflicting keys remain visible for review."""
    index = {}
    groups = {}
    for i, item in enumerate(items):
        keys = [("title", folded(item["title"]))]
        if item.get("ticket"):
            keys.append(("ticket", item["ticket"]))
        group = {i}
        for key in keys:
            if key in index:
                group.update(groups[index[key]])
        for member in group:
            groups[member] = group
        for key in keys:
            index[key] = i
    return [[items[i] for i in sorted(g)] for start, g in groups.items() if start == min(g)]


def _route(service, group):
    repos = service.me()["repos"]
    mapping = service.profile.data.get("repositories", {})
    candidates, components, integrations, evidence = set(), set(), set(), []
    for item in group:
        explicit = item.get("repo")
        if explicit:
            candidates.add(explicit)
            evidence.append(f"{item['source']} indica {explicit}")
        else:
            description = folded(item["title"] + " " + item.get("details", ""))
            for name in repos:
                if re.search(r"(?<![\w-])(?<!\w\.)" + re.escape(folded(name)) + r"(?![\w-]|\.\w)", description):
                    candidates.add(name)
                    evidence.append(f"{item['source']} menciona {name}")
            for name, cfg in mapping.items():
                if not cfg.get("match"):
                    continue
                match = re.search(cfg["match"], item["title"] + " " + item.get("details", ""), re.IGNORECASE)
                if match:
                    candidates.add(name)
                    evidence.append(f"Regla de {name} en {item['source']}: {match.group(0)}")
        component = item.get("component")
        if component and component != "Por confirmar":
            components.add(component)
            evidence.append(f"{item['source']} indica {component}")
        if item.get("integration"):
            integrations.add(item["integration"])
    if len(candidates) != 1:
        return {}, evidence, "Falta un repositorio inequívoco."
    repo = candidates.pop()
    if repo not in repos or not gitobs.is_repo(repos[repo]):
        return {}, evidence, "El checkout indicado no está enlazado en este puesto."
    cfg = mapping.get(repo, {})
    if cfg.get("component"):
        components.add(cfg["component"])
        evidence.append(f"Perfil de {repo}: {cfg['component']}")
    if len(components) != 1 or not service.profile.component(next(iter(components))):
        return {}, evidence, "Falta un tipo de componente inequívoco."
    component = components.pop()
    route = {"repo": repo, "component": component}
    if "@integration" in (service.profile.component(component).get("merge_first"), service.profile.component(component).get("first_pr_base")):
        if cfg.get("integration"):
            integrations.add(cfg["integration"])
        if not integrations:
            integrations.update(b for b in service.profile["integration_options"] if gitobs.resolve_base(repos[repo], b))
        if len(integrations) != 1:
            return {}, evidence, "Revisa la rama de integración."
        branch = integrations.pop()
        if branch not in service.profile["integration_options"] or not gitobs.resolve_base(repos[repo], branch):
            return {}, evidence, "No se observa la rama de integración indicada."
        route["integration"] = branch
        evidence.append(f"Referencia Git local: {branch}")
    return route, evidence, ""


def _dependency_plan(service, group, ticket):
    """Propose two independent task branches only when both named roles are evidenced."""
    repos = service.me()["repos"]
    names = {folded(name): name for name in repos}
    roles = {"library": set(), "consumer": set()}
    evidence = []
    mentioned = set()
    for item in group:
        text = folded(item["title"] + " " + item.get("details", ""))
        for name in names:
            if re.search(r"(?<![\w-])(?<!\w\.)" + re.escape(name) + r"(?![\w-]|\.\w)", text):
                mentioned.add(names[name])
        for key, expression in (("library", r"(?:libreria|biblioteca)"), ("consumer", r"(?:consumidor(?:a)?|servicio consumidor)")):
            configured = item.get("producer_repo" if key == "library" else "consumer_repo")
            if configured:
                value = folded(configured)
                roles[key].add(value)
                evidence.append(f"{item['source']} indica {configured}")
            for match in re.finditer(r"\b" + expression + r"\s*(?:[:=]\s*|\s+)(?:`|«|\")?([a-z0-9_][a-z0-9_.-]*)", text):
                name = match[1].rstrip(".")
                repeat_from_card = item["source"] == "Ficha" and name in roles[key]
                roles[key].add(name)
                if not repeat_from_card:
                    evidence.append(f"{item['source']}: {match[0].strip()}")
    if not all(roles.values()):
        joint = " ".join(folded(i["title"] + " " + i.get("details", "")) for i in group)
        explicit_pair = any(i.get("producer_repo") or i.get("consumer_repo") for i in group)
        role_words = re.search(r"\b(?:libreria|biblioteca)\b", joint) and re.search(r"\bconsumidor(?:a|as|es)?\b", joint)
        if len(mentioned) > 1 or explicit_pair or (any(roles.values()) and role_words):
            return {"blocked":"Aparecen varios repositorios o roles. Identifica explícitamente la librería y cada consumidor."}
        return None
    if any(len(v) != 1 for v in roles.values()):
        return {"blocked":"Los orígenes indican más de un productor o consumidor."}
    pair = [next(iter(roles[k])) for k in ("library", "consumer")]
    if any(name not in names for name in pair) or pair[0] == pair[1]:
        return {"blocked":"El productor y el consumidor deben corresponder a dos repositorios enlazados distintos."}
    producer, consumer = (names[name] for name in pair)
    if mentioned - {producer, consumer} or any(i.get("repo") and i["repo"] not in (producer, consumer) for i in group):
        return {"blocked":"El encargo menciona otros repositorios. Confirma el desglose."}
    steps = []
    for number, repo in enumerate((producer,consumer),1):
        route, facts, problem = _route(service,[{"source":"Desglose","repo":repo,"title":""}])
        if problem:
            return {"blocked":f"{repo}: {problem}"}
        if number == 1 and folded(route["component"]) not in ("libreria","biblioteca"):
            return {"blocked":f"El perfil de {repo} no lo identifica como librería."}
        base = service.profile.component(route["component"]).get("first_pr_base", "")
        if base == "@integration":
            base = route.get("integration", "")
        if not base or not gitobs.resolve_base(repos[repo], base):
            return {"blocked":f"No se observa la base de primera PR de {repo}."}
        facts.append(f"Base observada en git: {base}")
        if number == 1:
            check = "Revisar el diff, pasar las pruebas de la librería y registrar la versión disponible para consumo."
        else:
            check = f"Usar la versión validada de {producer}, revisar el diff y ejecutar las pruebas del consumidor."
        steps.append({"order":number, **route, "first_pr_base":base, "depends_on":producer if number == 2 else "",
                      "check":check, "evidence":facts})
    identified = [i for i in group if i["source"] != "Ficha"] or group
    refs = list(dict.fromkeys([f"{i['source']} · " + (f"fila {i['row']}" if i.get("row") else
                              i.get("ticket") or i.get("view",{}).get("id") or i["title"]) for i in identified]))
    return {"parent_ticket":ticket, "sources":refs, "evidence":list(dict.fromkeys(evidence)), "steps":steps}


def plan_ficha(service, cid):
    return next((e["data"]["plan"] for e in reversed(service.log.all())
                 if e.get("type") == "jornada.plan" and e.get("ficha") == cid), None)


class Dispatch:
    """Run one queue per checkout; a review pause frees the lane for the next assignment."""
    def __init__(self, service):
        self.s = service
        self.pending = set()
        self.active = {}
        self.queues = {}
        self.lock = threading.Lock()
        self.selection_secret = secrets.token_bytes(32)

    def start(self, cid, repo, until="pr", resume=False):
        with self.lock:
            if self.s.chain.running(cid):
                return
            if cid in self.pending:
                # The worker can still be releasing its lane when Apply calls back after a pause.
                awaiting = any(item[0] == cid for item in self.queues.get(repo, ()))
                if not resume or awaiting or self.active.get(repo) != cid:
                    return
            self.pending.add(cid)
            if repo in self.queues:
                self.queues[repo].append((cid, until))
                return
            self.queues[repo] = deque([(cid, until)])
            threading.Thread(target=self._consume, args=(repo,), name=f"jornada-{cid}", daemon=True).start()

    def _consume(self, repo):
        while True:
            with self.lock:
                queue = self.queues[repo]
                if not queue:
                    del self.queues[repo]
                    return
                cid, until = queue.popleft()
                self.active[repo] = cid
            try:
                while True:
                    try:
                        self.s.chain.start(cid, until, review_changes=True)
                        break
                    except ValueError:
                        # A chain started from another view can hold this checkout.
                        occupied = any(self.s.chain.running(other) and self.s.chain._repo_of(other) == repo
                                       for other in list(self.s.chain.runs) if other != cid)
                        if not occupied:
                            raise
                        time.sleep(.3)
                while self.s.chain.running(cid):
                    self.s.chain.wait(cid, 5)
            except Exception as exc:
                self.s.log.append(cid, "card.note", {"text": f"No se pudo iniciar la jornada: {exc}"})
            finally:
                with self.lock:
                    self.active.pop(repo, None)
                    if not any(item[0] == cid for item in queue):
                        self.pending.discard(cid)


def assignment_day(value, date1904=False):
    raw = str(value).strip()
    if re.fullmatch(r"[0-9]{4,5}(?:\.[0-9]+)?", raw):
        epoch = date(1904, 1, 1) if date1904 else date(1899, 12, 30)
        return (epoch + timedelta(days=int(float(raw)))).isoformat()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


class SelectionChanged(ValueError):
    """At least one approved assignment or its planned destination has changed."""


def _selection_key(service, group, result, request_facts):
    # A preview belongs to this workstation process. Sign the source facts and
    # destinations so a stale choice cannot silently authorize a different plan.
    fields = ("source", "row", "title", "details", "ticket", "owner", "assignee",
              "assigned_by", "assigned_on", "status", "kind", "repo", "component", "branch", "integration")
    sources = [{k: item[k] for k in fields if k in item} for item in group]
    steps = (result.get("plan") or {}).get("steps") or [result["route"]]
    me = service.me()
    destinations = [(step, me["repos"].get(step["repo"]), service.profile.component(step["component"]),
                     service.profile.data.get("repositories", {}).get(step["repo"], {})) for step in steps]
    facts = [request_facts, sources, result["card"], result["reason"], destinations, service.profile["branch"]]
    encoded = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(service._jornada_dispatch.selection_secret, encoded, hashlib.sha256).hexdigest()


def jornada(service, command, scope="daily", *, selected=None):
    if scope not in ("daily", "today"):
        raise ValueError("Elige cola del día o sólo asignadas hoy.")
    mode, filters, force_today = _order(command)
    if selected is not None:
        if (not isinstance(selected, list) or not selected or
                any(not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key) for key in selected) or
                len(set(selected)) != len(selected)):
            raise ValueError("Selecciona al menos una asignación de la consulta actual.")
        mode = "execute"
    if force_today:
        scope = "today"
    today = date.today().isoformat()
    with service._jornada_lock:
        service.reload_profile()
        planning = service.planning_rows()
        warnings = [planning["error"]] if planning.get("error") else []
        jira = service.jira()
        identity = service.assignments()
        jira_owner = service.jira_owner(jira) if jira else identity.jira()
        issues = []
        source_error = ""
        day_keys = set()
        daily_jql = service.profile["jira"].get("daily_jql", "") if scope == "daily" else ""
        origin = "Jira"
        if jira:
            cfg = service.profile["jira"]
            try:
                issues = jira.mine(jira_owner, cfg.get("project", ""), cfg.get("jql", ""))
            except ConnectorError as exc:
                source_error = f"No se pudieron contrastar las asignaciones de Jira: {exc}"
                warnings.append(source_error)
            else:
                try:
                    daily = jira.assigned_today(jira_owner, cfg.get("project", ""), daily_jql)
                except ConnectorError:
                    warnings.append("Jira no pudo verificar su cola del día. Sólo entran tareas con fecha de asignación en el planning.")
                else:
                    day_keys = {i["ticket"] for i in daily if jira_owner.matches(i)}
                    known = {i["ticket"] for i in issues}
                    issues = [*issues, *(i for i in daily if i["ticket"] not in known)]
        elif service.me()["jira_export"]:
            origin = "CSV Jira"
            try:
                issues = records(Path(service.me()["jira_export"]).read_text(encoding="utf-8-sig"), service.profile["ticket"]["pattern"])
                warnings.append("Jira se consulta mediante la exportación guardada en este puesto.")
            except (OSError, ValueError) as exc:
                source_error = f"No se pudo leer la exportación Jira: {exc}"
                warnings.append(source_error)
        else:
            warnings.append("Jira sin conexión. La consulta muestra las fichas y el planning disponibles.")
        items = [dict(r, source="Planning", assigned=identity.in_planning(r.get("owner"))) for r in planning["rows"]]
        done = {folded(v) for v in service.profile["tickets"]["done"]}
        personal = [i for i in issues if jira_owner.matches(i) and folded(i.get("status", "")) not in done]
        items.extend(dict(i, source=origin, assigned=True) for i in personal)
        for raw in service._cards().values():
            v = service.card(raw["id"])
            items.append(dict(v["effective"], source="Ficha", view=v,
                              assigned=identity.is_card_owner(v["effective"].get("owner"), v.get("planning"))))
        sender = filters["assigned_by"]
        if sender:
            names = {folded(i["assigned_by"]):i["assigned_by"] for i in items
                     if i.get("assigned_by") and i.get("assigned")}
            matches = sorted(n for n in names if n == sender or n.startswith(sender + " "))
            if len(matches) == 1:
                filters["assigned_by"] = names[matches[0]]
            elif len(matches) > 1:
                filters["sender_matches"] = [names[n] for n in matches]
        seen = {e["ficha"] for e in service.log.all() if e["type"] == "jornada.dispatched"}
        results = []
        excluded = 0
        filtered_items = []
        pending_selection = {}
        me = service.me()
        request_facts = [today, scope, filters, service.author, jira_owner.account, jira_owner.pinned, jira_owner.names, me["planning"], me["planning_mode"],
                         me["jira_export"], service.profile["jira"].get("url"), service.profile["jira"].get("project"),
                         service.profile["planning"].get("sheet"), service.profile["planning"].get("columns")]
        def prepare(group, action):
            try:
                return _prepare(service, group, seen, jira, planning, action, source_error, personal, issues, filters)
            except (ValueError, OSError, ConnectorError) as exc:
                return {"title": group[0]["title"], "ticket": group[0].get("ticket", ""), "card": "",
                        "sources": list(dict.fromkeys(i["source"] for i in group)), "status": "omitted", "reason": str(exc)}

        for group in _groups(items):
            if not any(i["assigned"] for i in group):
                continue
            day_evidence = []
            for i in group:
                if i.get("ticket") in day_keys:
                    label = "Cola diaria de Jira del equipo" if daily_jql else "Asignación de hoy en Jira"
                    if label not in day_evidence:
                        day_evidence.append(label)
                if assignment_day(i.get("assigned_on", "")) == today:
                    day_evidence.append(f"{i['source']}: asignada el {today}")
            if not day_evidence:
                excluded += 1
                continue
            result = prepare(group, "preview" if selected is not None else mode)
            if result["status"] == "filtered":
                filtered_items.append(result)
                excluded += 1
                continue
            result.setdefault("evidence", []).extend(day_evidence)
            if (mode == "preview" or selected is not None) and result["status"] in ("ready", "plan"):
                key = _selection_key(service, group, result, request_facts)
                result["selection_key"] = key
                pending_selection[key] = (group, day_evidence)
            results.append(result)
        if selected is not None:
            if any(key not in pending_selection for key in selected):
                raise SelectionChanged("La selección ha cambiado o pertenece a otro puesto. Vuelve a consultar y revisa el destino de cada encargo. No se ha iniciado ninguna de las asignaciones seleccionadas.")
            results = []
            # Validate the entire batch above before the first Jira, Excel, Git or queue write.
            for key in selected:
                group, day_evidence = pending_selection[key]
                result = prepare(group, "execute")
                result.setdefault("evidence", []).extend(day_evidence)
                results.append(result)
        return {"scope": scope, "filters": filters, "filtered_items": filtered_items, "date": today, "excluded": excluded, "mode": mode, "owner": service.author, "until": "pr", "items": results, "warnings": warnings}


def _prepare(s, group, seen, jira, planning, mode, source_error, personal, issues, filters):
    sources = defaultdict(list)
    for item in group:
        sources[item["source"]].append(item)
    tickets = {i["ticket"] for i in group if i.get("ticket")}
    view = next((i["view"] for i in sources["Ficha"]), {})
    row = next(iter(sources["Planning"]), {})
    title = (view.get("record") or group[0])["title"]
    details = next((i["details"] for i in group if i.get("details")), "")
    ticket = next(iter(tickets), "")
    result = {"title": title, "ticket": ticket if len(tickets) <= 1 else "", "card": view.get("id", ""),
              "sources": [k for k, vals in sources.items() if vals], "status": "omitted", "reason": ""}
    reasons = [source_error] if source_error else []
    if view.get("delivery_child"):
        from . import coordinated
        try:
            coordinated.guard_start(s, view["id"], "pr")
        except ValueError as error:
            return {**result, "reason": str(error)}
    if ticket and (jira or issues) and ticket not in {i["ticket"] for i in personal}:
        reasons.append("El ticket no figura entre las asignaciones abiertas de Jira para esta persona.")
    if not ticket and any(folded(i["title"]) == folded(title) for i in issues if i not in personal):
        reasons.append("Ya existe un ticket con ese título fuera de las asignaciones abiertas.")
    if len(tickets) > 1 or any(len(vals) > 1 for vals in sources.values()):
        reasons.append("Coincidencias múltiples entre fichas, filas o tickets.")
    if any(not i["assigned"] for i in group):
        reasons.append("Las fuentes discrepan sobre el responsable.")
    if row.get("state") == "skip":
        reasons.append(row["reason"])
    rec = view.get("effective", {})
    ch = view.get("chain", {})
    if rec.get("pr") or ch.get("prs") or ch.get("closed") or ch.get("hop"):
        reasons.append("La ficha ya alcanzó la primera PR.")
    if rec.get("blocker"):
        reasons.append(rec["blocker"])
    sender = filters["assigned_by"]
    assignment_evidence = []
    if sender:
        if filters.get("sender_matches"):
            result["reason"] = "El nombre coincide con varias personas: " + ", ".join(filters["sender_matches"]) + ". Indica el nombre completo."
            return result
        verified = {folded(i["assigned_by"]) for i in group if i.get("assigned_by")}
        if not verified or len(verified) > 1:
            result["reason"] = "Falta un emisor de la asignación verificable y único."
            return result
        if verified != {folded(sender)}:
            return {**result, "status":"filtered", "reason":"La asignación corresponde a otro emisor."}
        assignment_evidence = [f"{i['source']}: asignada por {i['assigned_by']}" for i in group if i.get("assigned_by")]
    plan = _dependency_plan(s, group, ticket)
    if plan:
        if reasons or plan.get("blocked"):
            result["reason"] = " ".join(reasons + ([plan["blocked"]] if plan.get("blocked") else []))
            return result
        if filters["component"] and not any(folded(step["component"]) == folded(filters["component"]) for step in plan["steps"]):
            return {**result, "status":"filtered", "reason":"El desglose no incluye el tipo de componente seleccionado."}
        if mode == "execute":
            if not view:
                source = {k: row[k] for k in ("row", "title", "owner")} if row else None
                view = s.create({"title":title, "details":details[:1800], "owner":s.author, "ticket":ticket},
                                planning=source, summary="Abrió la ficha para revisar el desglose por repositorio.")
            result["card"] = view["id"]
            plan["parent_card"] = view["id"]
            if plan_ficha(s, view["id"]) != plan:
                s.log.append(view["id"], "jornada.plan", {"plan":plan})
        return {**result, "status":"plan", "plan":plan, "evidence":assignment_evidence + plan["evidence"],
                "reason":"Revisa el desglose y vincula las dos fichas al encargo original antes de crear sus ramas."}
    route, evidence, problem = _route(s, group)
    result.update(route=route, evidence=assignment_evidence + evidence)
    if route:
        result["first_pr_base"] = s.profile.target(route)
    if filters["component"] and route and folded(route["component"]) != folded(filters["component"]):
        return {**result, "status":"filtered", "reason":f"La ficha corresponde a {route['component']}."}
    if problem:
        reasons.append(problem)
    dispatched = view.get("id") in seen
    recovery = ch.get("recovery", {})
    if dispatched and recovery.get("state") == "interrupted" and recovery.get("mine") and not reasons:
        if view["id"] in s._jornada_dispatch.pending:
            result.update(status="existing", reason="La recuperación ya está en la cola de este puesto.")
        elif mode == "preview":
            result.update(status="ready", reason="La ejecución se interrumpió. Se comprobará el último paso antes de continuar.")
        else:
            s.resume_chain(view["id"], "paso" if recovery.get("until") == "paso" else "pr")
            result.update(status="started", reason="Recuperación en cola. Se comprobará el último paso sin superar la primera PR.")
        return result
    if view and (s.chain.running(view["id"]) or (dispatched and (ch.get("steps") or view["id"] in s._jornada_dispatch.pending))):
        result.update(status="existing", reason="Ya se encargó a la cadena. Consulta su estado en la ficha.")
        return result
    if not ticket and (not jira or not s.profile["jira"].get("project")):
        reasons.append("Falta conexión con el proyecto Jira para crear el ticket.")
    if not ticket and planning.get("error") and s.me()["planning"]:
        reasons.append("No se pudo contrastar el planning configurado.")
    if reasons:
        result["reason"] = " ".join(reasons)
        return result
    result.update(status="ready", reason="Se reutilizará el ticket." if ticket else "La cadena creará el ticket antes de la rama.")
    if mode == "preview":
        return result
    if view:
        changes = {k: v for k, v in {**route, "ticket": ticket}.items() if v and rec.get(k) != v}
        if changes:
            view = s.save(view["id"], view["rev"], changes=changes)
    else:
        source = {k: row[k] for k in ("row", "title", "owner")} if row else None
        view = s.create({"title": title, "details": details[:1800], "owner": s.author, "ticket": ticket, **route}, planning=source)
    cid = view["id"]
    if row and ticket and not row.get("ticket"):
        for step in s.plan(cid)["steps"]:
            if step["kind"] == "planning.write" and step["state"] == "pending":
                if step["mode"] != "file":
                    result.update(card=cid, reason="Anota el ticket en el planning y vuelve a iniciar la jornada.", status="omitted")
                    return result
                s.apply_step(step["id"])
    if not dispatched:
        s.log.append(cid, "jornada.dispatched", {"until": "pr"})
    s._jornada_dispatch.start(cid, s.me()["repos"][route["repo"]])
    result.update(card=cid, status="started", reason="Revisa el diff antes del commit. Tras conservarlo, la cadena continúa hasta la primera PR.")
    return result
