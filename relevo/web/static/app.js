"use strict";
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const invited = new URLSearchParams(location.hash.slice(1)).get("join");
if (invited) { sessionStorage.setItem("relevo.key", invited); history.replaceState(null, "", location.pathname); }

let S = null, P = null, selected = "", view = "team", bucket = "", ownerF = "", query = "", tab = "Cadena";
if (/^#knowledge(?:\/doc-[a-f0-9]+)?$/.test(location.hash)) view = "knowledge";
if (location.hash === "#attention") view = "attention";
const storyKey = () => /^#story\/([\w.-]+)$/.exec(location.hash)?.[1] || "";
let pendingStory = storyKey();
window.addEventListener("hashchange", () => {
  pendingStory = storyKey();
  if (location.hash === "#attention") { view = "attention"; render(); }
  else if (pendingStory) render();
});
let M = null, chainLog = {}, wasRunning = {};
let original = null, textsCache = null, busy = false;
const statusClass = {"Por preparar": "", "En curso": "progress", "Bloqueada": "blocked", "Completada": "done"};
const GROUPS = [
  ["Rama, PR y validación", ["integration", "branch", "pr", "base", "head", "tested", "ci", "evidence", "promotion"]],
  ["Análisis de vulnerabilidad", ["alert", "severity", "package", "affected", "fixed", "scan"]],
  ["Bloqueo y relevo", ["blocker", "handoff"]],
];
const SEV = {critical: "crítico", high: "alto", medium: "medio", low: "bajo", info: "info"};
const ORDER = ["Bloqueada", "En curso", "Por preparar", "Completada"];
const MAIN = ["title", "owner", "ticket", "kind", "component", "repo", "details"];
const WIDE = ["title", "details", "handoff", "blocker", "evidence"];

const btn = (action, label, cls = "secondary", extra = "") => `<button type="button" class="${cls}" data-action="${action}" ${extra}>${label}</button>`;
const badge = s => `<span class="badge ${statusClass[s] || ""}">${esc(s)}</span>`;
const same = (a, b) => String(a || "").trim().toLocaleLowerCase("es") === String(b || "").trim().toLocaleLowerCase("es");
const me = () => S.me.name;
const getCard = id => S.cards.find(c => c.id === id);
const when = ts => new Date(ts * 1000).toLocaleString("es-ES", {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
const ago = ts => { if (!ts) return "sin actividad"; const m = Math.round((Date.now() / 1000 - ts) / 60); return m < 2 ? "ahora" : m < 60 ? `hace ${m} min` : m < 1440 ? `hace ${Math.round(m / 60)} h` : `hace ${Math.round(m / 1440)} d`; };
const originChip = o => o === "observado" ? '<span class="chip seen">leído</span>' : "";

function toast(s) { $("#notice").textContent = s; if (s) setTimeout(() => { if ($("#notice").textContent === s) $("#notice").textContent = ""; }, 6000); }
function message(s) { $("#dialogMsg").textContent = s; }
function show(title, html, wide = false) {
  $("#dialogTitle").textContent = title; $("#dialogBody").innerHTML = html; message("");
  $("#dialog").classList.toggle("wide", wide);
  if (!$("#dialog").open) $("#dialog").showModal();
}
async function api(path, body) {
  const headers = {"X-Relevo-Key": sessionStorage.getItem("relevo.key") || ""};
  const init = {headers, cache: "no-store"};
  if (body !== undefined) { init.method = "POST"; headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
  const res = await fetch("/api/" + path, init);
  const data = await res.json();
  if (!res.ok) { const err = new Error(data.error || "Error"); err.status = res.status; err.data = data; throw err; }
  return data;
}
function put(card) { const i = S.cards.findIndex(c => c.id === card.id); if (i < 0) S.cards.unshift(card); else S.cards[i] = card; }
async function act(fn, done) {
  if (busy) return; busy = true; document.body.style.cursor = "progress";
  try { const card = await fn(); if (card && card.id) { put(card); selected = card.id; } render(); if (done) toast(done); refresh(true); }
  catch (e) { ($("#dialog").open ? message : toast)(e.message); }
  finally { busy = false; document.body.style.cursor = ""; }
}
async function refresh(force = false) {
  try {
    const next = await api("state" + (S && !force ? "?stamp=" + encodeURIComponent(S.stamp) : ""));
    $("#sync").classList.remove("off");
    if (!next.unchanged) {
      if (S && S.profileStamp !== next.profileStamp) P = await api("profile");
      S = next; render();
    }
    const n = S.people.length;
    $("#sync span").textContent = (S.shared ? "Compartiendo en red" : S.sync.peer.url ? (S.sync.peer.ok ? "Conectado al anfitrión" : "Anfitrión sin respuesta") : "Carpeta del equipo") + ` · ${n} persona${n === 1 ? "" : "s"}`;
    if (S.sync.peer.url && !S.sync.peer.ok) $("#sync").classList.add("off");
  } catch (e) {
    $("#sync span").textContent = e.status === 401 ? "Falta la invitación" : "Sin conexión"; $("#sync").classList.add("off");
    if (!S) toast(e.message);
  }
}

// ---------------------------------------------------------------- board
function render() {
  window.renderJornadaScope?.();
  if (!S || !P) return;
  if (pendingStory) {
    const linked = S.cards.find(c => c.id === pendingStory || c.effective.ticket === pendingStory);
    if (linked) { selected = linked.id; view = "team"; bucket = ownerF = query = ""; tab = "Cadena"; pendingStory = ""; }
  }
  const activeEngine = S.me.engine || P.chain.engine || "";
  $("#jornada-engine").textContent = activeEngine === "demo" ? "Motor de demostración" : activeEngine ? "Motor · " + activeEngine + (S.me.model ? " / " + S.me.model : "") : "Motor por configurar";
  $("#jornada").hidden = !["team","mine"].includes(view);
  $("#setup-first").hidden = S.shared || !["team","mine"].includes(view) ||
    !!(S.me.planning || S.me.jira_export || Object.keys(S.me.repos || {}).length || activeEngine);
  document.querySelector(".page-title [data-tool='new']").hidden = !["team","mine"].includes(view);
  $("#actorLabel").textContent = me();
  $("#initials").textContent = me().split(/\s+/).slice(0, 2).map(n => n[0]).join("").toUpperCase();
  $("#teamName").textContent = S.team; $("#teamSub").textContent = S.me.team.split(/[\\/]/).filter(Boolean).pop(); $("#teamSub").title = S.me.team;
  $("#eyebrow").textContent = S.team.toUpperCase();
  document.querySelectorAll("[data-nav]").forEach(b => { b.classList.toggle("on", b.dataset.nav === view); b.setAttribute("aria-current", b.dataset.nav === view ? "page" : "false"); });
  const minePending = (S.attention || []).filter(row => row.mine).length;
  $("#attention-count").textContent = minePending || "";
  const name = {team: "Mesa del equipo", mine: "Mis historias", attention: "Necesita atención", activity: "Actividad", people: "Equipo", merges: "Fusiones", knowledge: "Biblioteca del equipo"}[view];
  $("#pagetitle").textContent = name; $("#crumb").textContent = view === "team" ? "Equipo" : name;
  const keep = document.activeElement && document.activeElement.id === "search" ? document.activeElement.selectionStart : null;
  if (view === "attention") { window.RelevoAttention.mount($("#board"), S.attention || []); return; }
  if (view === "knowledge") {
    if (!$("#library-view")) $("#board").innerHTML = '<div id="library-view"></div>';
    window.RelevoKnowledge?.mount($("#library-view"), S);
    return;
  }
  if (view === "activity") { $("#board").innerHTML = '<div class="panel panel-pad"><h2>Historial del equipo</h2>' + events(S.events) + "</div>"; return; }
  if (view === "people") { $("#board").innerHTML = people(); return; }
  if (view === "merges") { $("#board").innerHTML = merges(); return; }
  const scope = S.cards.filter(c => view !== "mine" || c.assigned_here);
  const filtered = scope.filter(c => (!bucket || c.flow.status === bucket) && (!ownerF || same(ownerF, c.effective.owner)) &&
    [c.effective.title, c.effective.ticket, c.effective.repo, c.effective.owner].join(" ").toLowerCase().includes(query.toLowerCase()))
    .sort((a, b) => ORDER.indexOf(a.flow.status) - ORDER.indexOf(b.flow.status) || b.updated - a.updated);
  if (!filtered.some(c => c.id === selected)) selected = filtered[0] ? filtered[0].id : "";
  const owners = [...new Set(S.cards.map(c => c.effective.owner))].sort();
  const stats = Object.keys(statusClass).map(s => `<button class="stat ${s === bucket ? "active" : ""}" data-bucket="${s}" aria-pressed="${s === bucket}"><span>${s}${s === "Por preparar" || s === "En curso" ? "" : "s"}</span><b>${scope.filter(c => c.flow.status === s).length}</b></button>`).join("");
  const list = filtered.map(c => `<button class="card ${c.id === selected ? "current" : ""}" data-card="${c.id}"><span class="row-head"><span class="id">${esc(c.effective.ticket || "Sin ticket")}</span>${badge(c.flow.status)}</span><strong>${esc(c.effective.title)}</strong><span class="meta">${esc(c.effective.owner)} · ${esc(c.effective.component)}${c.drift.length ? ` · <span style="color:#8a5a10">${c.drift.length} aviso${c.drift.length > 1 ? "s" : ""}</span>` : ""}</span></button>`).join("");
  $("#board").innerHTML = `<div class="stats" aria-label="Filtrar por estado">${stats}</div><div class="workgrid"><section class="panel panel-pad"><div class="section-head"><h3>Historias</h3><small>${filtered.length} de ${scope.length}</small></div><div class="filters"><input id="search" aria-label="Buscar historia" placeholder="Buscar historia o ticket" value="${esc(query)}">${view === "team" ? `<select aria-label="Filtrar por responsable" id="owner"><option value="">Todo el equipo</option>${owners.map(o => `<option ${same(o, ownerF) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>` : ""}</div><div class="list">${list || '<p class="empty">No hay historias con estos filtros.</p>'}</div></section><section class="panel detail" id="detail">${selected ? detail(getCard(selected)) : '<p class="empty">Aún no hay historias. Ábrelas desde el planning o con «Nueva historia».</p>'}</section></div>`;
  if (keep !== null) { const s = $("#search"); s.focus(); s.setSelectionRange(keep, keep); }
  const docs = document.querySelector("[data-knowledge-card]");
  if (docs && selected) window.RelevoKnowledge?.context(docs, getCard(selected).effective.repo || "", selected);
  const delivery = document.querySelector("[data-delivery-panel]");
  if (delivery && selected) window.relevoDelivery?.(selected, delivery);
}
function events(list) {
  return list.length ? list.map(e => `<div class="event"><b>${esc(e.author)}</b> · ${esc(e.text)}<small>${e.ticket !== undefined ? esc(e.ticket || e.title) + " · " : ""}${when(e.ts)} · revisión ${e.rev}</small></div>`).join("") : '<p class="empty">Aún no hay actividad.</p>';
}
function people() {
  return `<div class="panel panel-pad"><table class="tbl"><thead><tr><th>PERSONA</th><th>ÚLTIMA ACTIVIDAD</th><th>HISTORIAS ABIERTAS</th><th>BLOQUEADAS</th></tr></thead><tbody>${S.people.map(p => `<tr class="clickable" data-person="${esc(p.name)}"><td><b>${esc(p.name)}</b>${same(p.name, me()) ? ' <span class="chip">tú</span>' : ""}</td><td>${ago(p.last)}</td><td>${p.cards}</td><td>${p.blocked || ""}</td></tr>`).join("")}</tbody></table><p class="sub" style="margin-top:14px">Carpeta del equipo: <span class="mono">${esc(S.me.team)}</span>. Quien abra Larry's Hoard apuntando a esta carpeta aparece aquí.${S.shared ? " También se puede entrar con la invitación de «Este puesto»." : ""}</p></div>`;
}
function detail(c) {
  const r = c.effective, f = c.flow, git = c.observed.git || {}, scan = c.observed.scan || {};
  const open = c.steps.filter(s => ["pending", "manual", "failed"].includes(s.state));
  const mine = c.notices.filter(n => same(n.for, me()) && Date.now() / 1000 - n.ts < 86400);
  let content = "";
  if (tab === "Cadena") content = chainView(c);
  else if (tab === "Ruta") {
    const first = f.steps.findIndex(s => !s.done);
    content = f.steps.map((s, i) => `<div class="step ${s.done ? "completed" : ""}"><i aria-hidden="true">${s.done ? "✓" : i === first ? "•" : ""}</i><div>${esc(s.label)}${s.done ? originChip(s.origin) : ""}<small>${s.done ? (s.origin === "observado" ? "Comprobado en este puesto" : "Registrado") : esc(s.hint)}</small></div></div>`).join("");
    if (git.exists) content += `<p class="sub" style="margin-top:12px">${esc(git.branch)} · ${git.ahead} commit${git.ahead === 1 ? "" : "s"} sobre ${esc(P.branch.base)}${git.behind ? ` · ${git.behind} por detrás` : ""}${git.unpushed ? ` · ${git.unpushed} sin subir` : ""}${git.dirty ? " · cambios sin commitear" : ""}</p>` + (git.commits || []).map(k => `<div class="commit">${esc(k.sha)} ${esc(k.subject)}</div>`).join("");
    else if (f.branchHint && !r.branch) content += `<p class="meta" style="margin-top:10px">Rama según el patrón del equipo · <code>${esc(f.branchHint)}</code></p>`;
  } else if (tab === "Pendiente") {
    content = c.steps.filter(s => s.state !== "discarded").slice().reverse().map(outStep).join("") || '<p class="empty">Nada que escribir fuera. «Poner al día» calcula lo que falta en el planning, la rama, la PR y el ticket.</p>';
  } else if (tab === "Análisis") {
    content = scanView(c, scan);
  } else if (tab === "Ficha") {
    const j = c.observed.ticket || {};
    const shots = (c.captures || []).slice(-6).map(k => `<a href="/evidence/${encodeURIComponent(c.id.replace(/[^\w.-]/g, "_"))}/${encodeURIComponent(k.file)}" target="_blank" rel="noopener" title="${esc(k.url)}"><img class="shot" loading="lazy" src="/evidence/${encodeURIComponent(c.id.replace(/[^\w.-]/g, "_"))}/${encodeURIComponent(k.file)}" alt="${esc(k.title)}"></a>`).join("");
    content = (shots ? `<div class="shots">${shots}</div>` : "") + (j.found ? `<p class="sub">Jira (exportación): <b>${esc(j.status)}</b> · asignada a ${esc(j.owner || "nadie")}</p>` : "") + '<dl class="detail-list">' + Object.entries(P.fields).filter(([k]) => r[k]).map(([k, label]) => `<dt>${esc(label)}</dt><dd>${esc(r[k])}${originChip((c.sources[k] || {}).origin)}</dd>`).join("") + "</dl>";
  } else if (tab === "Guías") {
    content = '<div class="card-guides" data-knowledge-card></div>';
  } else if (tab === "Medición") {
    const m = c.measurement || {turns:[], interventions:[]};
    const counted = m.turns.filter(t => Number.isFinite(t.input_tokens));
    const total = (list,key) => list.reduce((n,row) => n + row[key],0).toLocaleString("es-ES");
    content = `<dl class="detail-list"><dt>Turnos de motor medidos</dt><dd>${m.turns.length}</dd><dt>Tiempo de motor</dt><dd>${total(m.turns,"seconds")} s</dd><dt>Tokens de entrada informados</dt><dd>${counted.length ? total(counted,"input_tokens")+" · "+counted.length+" de "+m.turns.length+" turnos" : "Sin dato"}</dd><dt>Intervención manual anotada</dt><dd>${m.interventions.length ? total(m.interventions,"minutes")+" min" : "Sin anotaciones"}</dd></dl>` +
      m.turns.filter(t=>t.repo_instructions).map(t=>{
        const source = t.repo_instructions;
        const files = source.files.map(f=>`<li><code>${esc(f.path)}</code> · ${esc(f.status)}${f.bytes == null ? "" : " · "+esc(f.bytes)+" bytes"}</li>`).join("");
        return `<details><summary>Reglas del repositorio · ${esc(t.station)} · ${esc(t.engine)}</summary><p class="sub">${esc(source.base)} ${source.commit ? `· <code>${esc(source.commit)}</code>` : ""} · ${esc(source.status)}</p>${files ? `<ul>${files}</ul>` : ""}</details>`;
      }).join("") +
      m.interventions.map(i=>`<p class="sub">${esc(i.author)} · ${esc(i.minutes)} min · ${esc(i.note)}</p>`).join("") +
      btn("workTime","Anotar intervención","secondary");
  } else content = events(c.history.slice().reverse());
  const drift = c.drift.length ? `<div class="drift"><b>NO CUADRA</b><ul>${c.drift.map(d => `<li>${esc(d.text)}</li>`).join("")}</ul></div>` : "";
  const tabs = [["Cadena", c.chain.running ? '<b>en marcha</b>' : ""], ["Ruta", ""], ["Pendiente", open.length ? `<b>${open.length}</b>` : ""], ["Análisis", (scan.blocking || []).length ? `<b class="warn">${scan.blocking.length}</b>` : ""], ["Guías", ""], ["Ficha", ""], ["Medición", ""], ["Historial", ""]];
  const repos = c.dependency_plan ? c.dependency_plan.steps.map(step => step.repo).join(" → ") : r.repo || "Repositorio por confirmar";
  const waitingForTransfer = c.chain.recovery?.state === "offered" && c.chain.recovery.mine;
  const reviewButton = c.dependency_plan ? "" : `<button type="button" class="primary" data-review-id="${esc(c.id)}"${waitingForTransfer ? ' disabled title="Recibe primero la rama y sus cambios"' : ""}>Revisar cambios</button>`;
  return `<div class="row-head"><span class="id">${esc(r.ticket || "Sin ticket")}</span>${badge(f.status)}</div><h2>${esc(r.title)}</h2><div class="meta">${esc(r.owner)} · ${esc(repos)} · rev. ${c.rev}${c.planning.row ? " · planning, fila " + ((c.observed.planning || {}).row || c.planning.row) : ""}</div>` +
    mine.map(n => `<div class="notice-me">${esc(n.text)}</div>`).join("") +
    `<div class="next"><div class="overline">SIGUIENTE PASO</div><p>${esc(f.action)}</p></div>${drift}<div class="detail-actions">${reviewButton}${btn("plan", "Poner al día")}${btn("edit", "Actualizar ficha")}${btn("handoff", "Preparar relevo")}${btn("texts", "Textos")}${btn("capture", "Captura", "quiet")}${btn("observe", "Leer ahora", "quiet")}</div><div class="tabs" aria-label="Detalle">${tabs.map(([t, n]) => `<button class="${t === tab ? "on" : ""}" data-tab="${t}">${t}${n}</button>`).join("")}</div>${content}`;
}
function outStep(s) {
  const done = ["applied", "done"].includes(s.state);
  const mode = s.mode === "manual" ? '<span class="chip hand">a mano</span>' : '<span class="chip live">lo hace Larry&#39;s Hoard</span>';
  const state = {pending: "Pendiente", manual: "Pendiente de hacer a mano", failed: "No se pudo", applied: "Hecho", done: "Hecho a mano"}[s.state];
  let actions = "";
  if (!done) actions = (s.mode === "manual" ? btn("copyStep", "Copiar texto", "primary", `data-step="${s.id}"`) + btn("stepDone", "Marcar hecho", "secondary", `data-step="${s.id}"`) : btn("stepApply", s.state === "failed" ? "Reintentar" : "Aplicar", "primary", `data-step="${s.id}"`)) + btn("stepDiscard", "Descartar", "quiet", `data-step="${s.id}"`);
  return `<div class="out ${done ? "ok" : s.state === "failed" ? "bad" : ""}"><h4>${esc(s.title)}${mode}</h4><pre data-preview="${s.id}">${esc(s.preview)}</pre><div class="state">${state}${s.detail ? " · " + esc(s.detail) : ""}</div>${actions ? `<div class="actions">${actions}</div>` : ""}</div>`;
}
function scanView(c, scan) {
  if (!scan.summary) return `<p class="empty">Sin informe leído en este puesto. Larry's Hoard busca ${esc(P.scans.reports.join(", "))} en el repositorio enlazado y compara con la base.</p>`;
  const find = f => `<div class="find"><span class="sev ${f.severity}">${SEV[f.severity] || esc(f.severity)}</span><div><b>${esc(f.title)}</b></div><small>${esc(f.tool)} · ${esc(f.rule)}${f.file ? " · " + esc(f.file) + (f.line ? ":" + f.line : "") : ""}${f.package ? " · " + esc(f.package) : ""}${f.fix ? " · " + esc(f.fix) : ""}</small></div>`;
  const blocking = new Set((scan.blocking || []).map(f => f.id));
  const rest = (scan.new || []).filter(f => !blocking.has(f.id));
  return `<p style="font-size:14px;margin:6px 0 10px">${esc(scan.summary)}</p>` +
    ((scan.blocking || []).length ? `<div class="overline" style="margin-top:12px">BLOQUEAN LA PROMOCIÓN</div>${scan.blocking.map(find).join("")}` : "") +
    (rest.length ? `<div class="overline" style="margin-top:14px">OTROS HALLAZGOS NUEVOS</div>${rest.map(find).join("")}` : "") +
    `<p class="sub" style="margin-top:12px">${scan.inherited} heredado${scan.inherited === 1 ? "" : "s"} de la base, que no cuenta${scan.inherited === 1 ? "" : "n"} contra esta rama · informes: ${esc((scan.files || []).join(", ") || "ninguno")} · leído por ${esc(scan.by)} ${when(scan.ts)}</p>` +
    (!scan.has_base ? `<div class="actions">${btn("baseline", "Usar el informe actual como base")}</div>` : "");
}

// ---------------------------------------------------------------- dialogs
function field(k, r, c) {
  const options = P.options[k], value = r[k] ?? (options ? options[0] : "");
  const long = P.long_fields.includes(k) || k === "blocker";
  let input;
  if (options) input = `<select name="${k}">${options.map(o => `<option value="${esc(o)}" ${o === value ? "selected" : ""}>${esc(o || "Por comprobar")}</option>`).join("")}</select>`;
  else if (long) input = `<textarea name="${k}" maxlength="${P.long_fields.includes(k) ? 1800 : 320}">${esc(value)}</textarea>`;
  else input = `<input name="${k}" maxlength="320" value="${esc(value)}" ${["title", "owner"].includes(k) ? "required" : ""}>`;
  const seen = c && c.sources[k] && c.sources[k].origin === "observado" && c.effective[k] ? `<span class="hint">leído en este puesto: ${esc(c.effective[k])}</span>` : "";
  return `<label class="field ${WIDE.includes(k) ? "wide" : ""}">${esc(P.fields[k])}${input}${seen}</label>`;
}
function edit(c) {
  original = c ? structuredClone(c) : null;
  const r = c ? c.record : {owner: me()};
  const group = ([title, keys], open) => `<details class="details-group" ${open ? "open" : ""}><summary>${title}</summary><div class="formgrid">${keys.map(k => field(k, r, c)).join("")}</div></details>`;
  show(c ? "Actualizar ficha" : "Nueva historia", `<form id="editForm"><div class="formgrid">${MAIN.map(k => field(k, r, c)).join("")}</div>${group(GROUPS[0], !!(c && c.record.ticket))}${group(GROUPS[1], r.kind === "Vulnerabilidad")}${group(GROUPS[2], !!(c && (c.record.blocker || c.record.handoff)))}<p class="sub">Lo que Larry's Hoard lee de git, del informe y del planning no hace falta escribirlo: manda sobre lo tecleado y se avisa si no coincide.</p><div id="conflict"></div><div class="actions"><button class="primary" id="save">Guardar ficha</button>${btn("close", "Cancelar")}</div></form>`);
}
const readDraft = () => Object.fromEntries(new FormData($("#editForm")));
async function save() {
  const draft = readDraft();
  try {
    let card;
    if (original) {
      const changes = Object.fromEntries(Object.keys(P.fields).filter(k => k in draft && draft[k].trim() !== original.record[k]).map(k => [k, draft[k]]));
      card = await api("cards/" + original.id, {rev: original.rev, changes});
    } else card = await api("cards", {record: draft});
    put(card); selected = card.id; bucket = ""; query = ""; ownerF = "";
    if (view === "mine" && !same(card.record.owner, me())) view = "team";
    $("#dialog").close(); render(); toast("Ficha guardada."); refresh(true);
  } catch (e) {
    if (e.status !== 409 || !original) { message(e.message); return; }
    const fresh = e.data.card; put(fresh);
    $("#conflict").innerHTML = `<div class="conflict"><b>Otra persona cambió lo mismo</b><p>Tu borrador sigue aquí. Elige qué valor queda en cada campo.</p>${e.data.fields.map(k => `<label>${esc(P.fields[k])} <select data-resolve="${k}"><option value="remote">Valor del equipo · ${esc(fresh.record[k] || "vacío")}</option><option value="mine">Mi valor · ${esc(draft[k] || "vacío")}</option></select></label>`).join("")}${btn("merge", "Combinar y revisar")}</div>`;
    $("#conflict").dataset.fresh = fresh.id; $("#save").disabled = true; $("#conflict").scrollIntoView({block: "center"}); message(e.message);
  }
}
function merge() {
  const fresh = getCard($("#conflict").dataset.fresh), form = $("#editForm");
  document.querySelectorAll("[data-resolve]").forEach(sel => { if (sel.value === "remote") form.elements[sel.dataset.resolve].value = fresh.record[sel.dataset.resolve]; });
  // fields I did not touch take the team's current value; then the card is re-based on the fresh revision
  Object.keys(P.fields).forEach(k => { if (form.elements[k] && form.elements[k].value.trim() === original.record[k]) form.elements[k].value = fresh.record[k]; });
  original = structuredClone(fresh); $("#conflict").innerHTML = ""; $("#save").disabled = false; message("Valores combinados. Revisa y guarda.");
}
async function textsDialog(mode = "Relevo") {
  const c = getCard(selected);
  if (!textsCache || textsCache.id !== c.id || textsCache.rev !== c.rev) textsCache = {id: c.id, rev: c.rev, t: await api(`cards/${c.id}/texts`)};
  const t = textsCache.t;
  const v = {Relevo: t.handoff, PR: t.pr_title + "\n\n" + t.pr_body, Ticket: t.ticket_comment, "Rama y commit": `git switch -c ${t.branch} ${P.branch.base}\n\n${t.commit}`, "Asistente": t.agent}[mode];
  show("Textos de la historia", `<div class="actions">${["Relevo", "PR", "Ticket", "Rama y commit", "Asistente"].map(m => btn("texts", m, m === mode ? "primary" : "secondary", `data-mode="${m}"`)).join("")}</div><pre class="output" id="output">${esc(v)}</pre><div class="meta">${v.length} caracteres · generado desde la revisión ${c.rev}, sin modelo${mode === "Asistente" ? " · frase corta para teclear en el asistente de código del otro equipo" : ""}</div><div class="actions">${btn("copy", "Copiar texto", "primary")}</div>`);
}
async function handoffDialog() {
  const c = getCard(selected), t = await api(`cards/${c.id}/texts`);
  const others = S.people.map(p => p.name).filter(n => !same(n, c.record.owner));
  show("Preparar relevo", `<form id="handoffForm"><div class="formgrid"><label class="field">Pasa a<input name="to" list="peopleList" required placeholder="Nombre como aparece en el planning"><datalist id="peopleList">${others.map(o => `<option value="${esc(o)}">`).join("")}</datalist></label><label class="field wide">Nota para quien la recibe<textarea name="note" maxlength="1800">${esc(c.record.handoff)}</textarea></label></div><div class="overline" style="margin-top:8px">LO QUE RECIBE</div><pre class="output" id="output">${esc(t.handoff)}</pre><div class="actions"><button class="primary">Pasar la historia</button>${btn("copy", "Copiar texto")}${btn("close", "Cancelar", "quiet")}</div></form>`);
}
async function dailyDialog(person) {
  const d = await api("daily?person=" + encodeURIComponent(person || me()));
  show("Daily de " + d.person, `<div class="filters"><select id="dailyPerson" aria-label="Persona">${S.people.map(p => `<option ${same(p.name, d.person) ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></div><pre class="output" id="output">${esc(d.text)}</pre><div class="meta">Últimas 24 horas, sacado del registro del equipo, sin modelo.</div><div class="actions">${btn("copy", "Copiar daily", "primary")}</div>`);
}
async function planningDialog() {
  const p = await api("planning");
  if (p.error) { show("Planning", `<div class="alert">${esc(p.error)}</div><div class="actions">${btn("station", "Abrir «Este puesto»", "primary")}</div>`); return; }
  const tag = {import: "", card: '<span class="chip live">con ficha</span>', skip: '<span class="chip hand">revisar</span>'};
  const rows = p.rows.map(r => `<label class="check"><input type="checkbox" name="row" value="${r.row}" ${r.state === "import" ? "checked" : "disabled"}><span><b>${esc(r.title)}</b>${tag[r.state]}<small>Fila ${r.row} · ${esc(r.ticket || "sin ticket")} · ${esc(r.reason)}</small></span></label>`).join("");
  show("Planning", `<p>Filas de <b>${esc(p.sheet)}</b> donde el responsable es <b>${esc(me())}</b>.</p><p class="sub mono">${esc(p.path)}${p.locked_by ? " · abierto por " + esc(p.locked_by) : ""}</p><form id="planningForm">${rows || '<p class="empty">No hay filas a tu nombre.</p>'}<div class="actions"><button class="primary" ${p.rows.some(r => r.state === "import") ? "" : "disabled"}>Abrir fichas de las filas marcadas</button>${btn("close", "Cerrar")}</div></form>`, true);
}
async function stationDialog() {
  const m = S.me, names = [...new Set([...S.cards.map(c => c.effective.repo).filter(Boolean), ...Object.keys(m.repos), ...Object.keys(P.repositories || {})])].sort();
  const E = await api("engines");
  const has = k => m.has_tokens[k] ? "guardado · escribe para cambiarlo" : "sin configurar";
  show("Este puesto", `<form id="stationForm"><p class="sub">Esto se guarda solo en este ordenador y no se comparte: rutas, motor y credenciales.</p>
<div class="overline">MOTOR QUE HACE EL TRABAJO</div><div class="formgrid" style="margin-top:8px"><label class="field">Motor<select name="engine"><option value="">El del equipo (${esc(P.chain.engine || "ninguno")})</option>${E.engines.map(e => `<option value="${esc(e.name)}" ${m.engine === e.name ? "selected" : ""} ${e.available ? "" : "disabled"}>${esc(e.label)}${e.available ? "" : (e.name === "copilot-vscode" ? " · editor sin conectar" : " · no disponible aquí")}</option>`).join("")}</select><span class="hint">En uso: ${esc(E.current || "ninguno")}</span></label><label class="field">Modelo (opcional)<input name="model" value="${esc(m.model)}" placeholder="El que tenga el motor por defecto"></label></div>
<details class="details-group"><summary>Conectar los modelos de mi VS Code</summary><p>En Extensiones, abre el menú (…) y elige «Instalar desde VSIX». Abre el checkout y ejecuta <b>Larry's Hoard: Conectar modelo de GitHub Copilot</b> desde la paleta. Elige el modelo de tu cuenta. Al volver a abrir este puesto podrás seleccionar el motor de VS Code.</p><a class="secondary" download="relevo-copilot.vsix" href="/relevo-copilot.vsix">Descargar extensión VSIX</a></details><div class="overline" style="margin-top:14px">CONEXIONES</div><div class="formgrid" style="margin-top:8px"><label class="field">Token de Jira<input name="tk_jira" type="password" autocomplete="off" placeholder="${has("jira")}"></label><label class="field">Usuario de Jira (solo en la nube)<input name="tk_jira_user" autocomplete="off" placeholder="${has("jira_user")}"></label><label class="field wide">Token de la forja (GitHub)<input name="tk_forge" type="password" autocomplete="off" placeholder="${has("forge")}"></label></div><p class="sub">Jira: ${esc(P.jira.url || "sin dirección en el perfil")} · Forja: ${esc(P.forge.api || "sin dirección en el perfil")}</p>
<div class="overline" style="margin-top:14px">PLANNING</div><div class="formgrid" style="margin-top:8px"><label class="field wide">Excel del planning<input name="planning" value="${esc(m.planning)}" placeholder="C:\\…\\Planning.xlsx"></label><label class="field wide">Cómo se escribe en el planning<select name="planning_mode"><option value="file" ${m.planning_mode === "file" ? "selected" : ""}>Larry's Hoard escribe la celda en el fichero</option><option value="browser" ${m.planning_mode === "browser" ? "selected" : ""}>Larry's Hoard lo escribe en la hoja en línea con el navegador del puesto</option><option value="manual" ${m.planning_mode === "manual" ? "selected" : ""}>A mano (el fichero es una exportación de una hoja en línea)</option></select></label><label class="field wide">Exportación de Jira en CSV (si no hay token)<input name="jira_export" value="${esc(m.jira_export)}"></label></div>
<div class="overline" style="margin-top:14px">REPOSITORIOS EN ESTE PUESTO</div><div class="formgrid" style="margin-top:8px">${names.map(n => `<label class="field wide">${esc(n)}<input name="repo:${esc(n)}" value="${esc(m.repos[n] || "")}" placeholder="Carpeta del checkout (vacío si no lo tienes aquí)"></label>`).join("") || '<p class="sub wide">Aparecerán aquí los repositorios de las historias.</p>'}</div>${S.shared ? `<div class="overline" style="margin-top:14px">INVITACIÓN PARA EL EQUIPO</div><pre class="output" id="output">${esc(S.invite)}</pre><div class="actions">${btn("copy", "Copiar invitación")}</div>` : ""}<div class="actions"><button class="primary">Guardar</button>${btn("jiraPull", "Traer lo mío de Jira")}${btn("close", "Cancelar")}</div></form>`, true);
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch { const t = document.createElement("textarea"); t.value = text; document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove(); }
  ($("#dialog").open ? message : toast)("Copiado.");
}

// ---------------------------------------------------------------- events
document.addEventListener("click", ev => {
  const el = ev.target.closest("[data-nav],[data-tool],[data-bucket],[data-card],[data-tab],[data-action],[data-person]");
  if (!el || !S) return;
  const d = el.dataset, cid = selected;
  if (d.nav) {
    view = d.nav; bucket = "";
    if (view === "attention") history.replaceState(null, "", "#attention");
    else if (location.hash === "#attention") history.replaceState(null, "", location.pathname + location.search);
    if (view !== "knowledge" && location.hash.startsWith("#knowledge")) history.replaceState(null, "", location.pathname + location.search);
    render(); if (view === "merges") loadMerges();
  }
  else if (d.tool) Promise.resolve(({planning: planningDialog, daily: () => dailyDialog(), station: stationDialog, new: () => edit(null)}[d.tool])()).catch(e => toast(e.message));
  else if (d.bucket) { bucket = bucket === d.bucket ? "" : d.bucket; render(); }
  else if (d.card) { selected = d.card; render(); if (matchMedia("(max-width:650px)").matches) $("#detail").scrollIntoView(); }
  else if (d.tab) { tab = d.tab; render(); }
  else if (d.person) { ownerF = d.person; view = "team"; render(); }
  else if (d.action === "close") $("#dialog").close();
  else if (d.action === "edit") edit(getCard(cid));
  else if (d.action === "merge") merge();
  else if (d.action === "texts") textsDialog(d.mode).catch(e => toast(e.message));
  else if (d.action === "handoff") handoffDialog().catch(e => toast(e.message));
  else if (d.action === "station") stationDialog().catch(e => toast(e.message));
  else if (d.action === "copy") copyText($("#output").textContent);
  else if (d.action === "copyStep") copyText(document.querySelector(`[data-preview="${d.step}"]`).textContent);
  else if (d.action === "chain") chain(d.until || "final", d.confirm || "");
  else if (d.action === "chainStop") chainDo({action: "stop"});
  else if (d.action === "chainReset") chainDo({action: "reset"});
  else if (d.action === "offerWork") offerWork().catch(e => toast(e.message));
  else if (d.action === "workTime") {
    show("Anotar intervención", `<form id="manualTime" data-cid="${esc(cid)}" data-key="${crypto.randomUUID()}"><label class="field">Minutos empleados<input name="minutes" type="number" min="0.1" max="1440" step="0.1" required></label><label class="field">Qué revisaste o corregiste<input name="note" required maxlength="320"></label><div class="actions"><button class="primary">Guardar tiempo</button></div></form>`);
  }
  else if (d.action === "recoverWork") {
    const cid = selected;
    act(() => api(`cards/${cid}/recovery`, {action:d.operation}), d.operation === "accept" ? "Trabajo recibido. Comprueba la ficha antes de continuar." : "Recuperación solicitada.");
  }
  else if (d.action === "approve") act(async () => { M = await api("merges/review", {repo: d.repo, number: Number(d.number), event: "APPROVE"}); }, "PR aprobada.");
  else if (d.action === "jiraPull") act(async () => { const r = await api("jira/pull", {}); toast(`${r.created.length} ficha(s) nuevas de ${r.seen} asignadas en Jira.`); await refresh(true); });
  else if (d.action === "plan") { tab = "Pendiente"; act(() => api(`cards/${cid}/plan`, {})); }
  else if (d.action === "observe") act(() => api(`cards/${cid}/observe`, {}), "Leído de este puesto.");
  else if (d.action === "baseline") act(() => api(`cards/${cid}/baseline`, {}), "Base del análisis fijada.");
  else if (d.action === "stepApply") act(() => api(`steps/${encodeURIComponent(d.step)}/apply`, {}));
  else if (d.action === "stepDone") act(() => api(`steps/${encodeURIComponent(d.step)}/done`, {}));
  else if (d.action === "stepDiscard") act(() => api(`steps/${encodeURIComponent(d.step)}/discard`, {}));
});
document.addEventListener("input", ev => { if (ev.target.id === "search") { query = ev.target.value; render(); } });
document.addEventListener("change", ev => {
  if (ev.target.id === "owner") { ownerF = ev.target.value; render(); }
  if (ev.target.id === "dailyPerson") dailyDialog(ev.target.value);
});
document.addEventListener("submit", ev => {
  ev.preventDefault();
  const id = ev.target.id, data = Object.fromEntries(new FormData(ev.target));
  if (id === "editForm") save();
  else if (id === "manualTime") {
    const form=ev.target;
    act(async () => {
      const card=await api(`cards/${form.dataset.cid}/intervention`, {key:form.dataset.key, minutes:Number(data.minutes), note:data.note});
      $("#dialog").close(); return card;
    }, "Intervención registrada.");
  }
  else if (id === "transferForm") {
    const cid = ev.target.dataset.cid;
    act(async () => {
      const card = await api(`cards/${cid}/recovery`, {action:"offer", destination:data.destination});
      $("#dialog").close(); return card;
    }, "Trabajo listo para el puesto receptor.");
  }
  else if (id === "handoffForm") { const c = getCard(selected); act(async () => { const card = await api(`cards/${c.id}/handoff`, {rev: c.rev, to: data.to, note: data.note}); $("#dialog").close(); return card; }, "Historia pasada a " + data.to + "."); }
  else if (id === "planningForm") { const rows = [...new FormData(ev.target).getAll("row")].map(Number); act(async () => { const r = await api("planning/import", {rows}); $("#dialog").close(); view = "mine"; if (r.created[0]) selected = r.created[0]; await refresh(true); }, "Fichas abiertas desde el planning."); }
  else if (id === "stationForm") { const repos = {}; Object.entries(data).forEach(([k, v]) => { if (k.startsWith("repo:") && v.trim()) repos[k.slice(5)] = v.trim(); }); act(async () => { await api("me", {planning: data.planning.trim(), planning_mode: data.planning_mode, jira_export: data.jira_export.trim(), repos, engine: data.engine, model: data.model.trim(), tokens: {jira: data.tk_jira, jira_user: data.tk_jira_user, forge: data.tk_forge}}); $("#dialog").close(); await refresh(true); }, "Puesto guardado."); }
});
document.addEventListener("DOMContentLoaded", async () => {
  try { P = await api("profile"); } catch (e) { toast(e.message); }
  await refresh(true);
  if (S && !S.shared) {
    try { await api("recovery/stations", {}); } catch (e) { toast(e.message); }
  }
  setInterval(refresh, 3000);
  setInterval(pollChain, 1200);
  setInterval(() => { if (view === "merges") loadMerges(); }, 5000);
});

// ---------------------------------------------------------------- the chain
const ICON = {ok: "✓", running: "…", waiting: "⏸", failed: "✕", todo: "", skipped: "–"};
async function offerWork() {
  const cid = selected;
  const roster = await api("recovery/stations", {});
  const others = Object.entries(roster.stations).filter(([station]) => station !== roster.station);
  if (!others.length) {
    show("Entregar trabajo", "<p>Abre la mesa del equipo en el ordenador receptor para que aparezca aquí.</p>"); return;
  }
  const choices = others.map(([station, name]) => `<option value="${esc(station)}">${esc(name)} · ${esc(station.slice(0, 6))}</option>`).join("");
  show("Entregar trabajo", `<form id="transferForm" data-cid="${esc(cid)}"><p>Se copiarán la rama de la ficha y sus cambios revisables a la carpeta del equipo. El puesto elegido podrá recibirlos y continuar la revisión.</p><label class="field">Puesto receptor<select name="destination">${choices}</select></label><div class="actions"><button class="primary">Preparar traslado</button></div></form>`);
}
function chainView(c) {
  const ch = c.chain, last = ch.steps[ch.steps.length - 1];
  if (c.dependency_plan) {
    const plan=c.dependency_plan;
    const items=plan.steps.map(step => `<li><strong>${esc(step.repo)}</strong> · PR a <code>${esc(step.first_pr_base)}</code>${step.depends_on ? " · Depende de "+esc(step.depends_on) : ""}<p>${esc(step.check)}</p></li>`).join("");
    return `<section><h3>Entrega coordinada</h3><p>Secuencia de trabajo para ${esc(plan.parent_ticket || "esta ficha")}.</p><ol>${items}</ol><p class="sub">${esc(plan.sources.join(" · "))}</p><div data-delivery-panel></div></section>`;
  }
  const rec = ch.recovery || {}, operation = (name,label) => btn("recoverWork",label,"primary",`data-operation="${name}"`);
  const warning = {
    interrupted:"La ejecución anterior se interrumpió. Se comprobarán los efectos del último paso antes de continuar.",
    takeover:"El puesto anterior se interrumpió. Se verificará el último paso y, si hay una publicación pendiente, su commit en origin.",
    other:"El puesto de " + (rec.actor || "otra persona") + " conserva la ejecución. Desde allí se pueden entregar la rama y sus cambios.",
    offered:"Traslado preparado para " + (rec.to || "") + ".",
    running:!rec.mine && !ch.running ? "En ejecución en el puesto de " + rec.actor + "." : ""
  }[rec.state] || "";
  const hops = (P.components[c.effective.component] || {}).promotion || [];
  const strip = ch.stations.map(s => `<span class="st ${s.state}" title="${esc(s.detail || "")}">${ICON[s.state] || ""} ${esc(s.label)}</span>`).join("");
  const gate = last && last.state === "waiting" && last.detail.startsWith("Parada");
  let buttons;
  if (ch.running) buttons = btn("chainStop", "Parar", "secondary");
  else if (rec.state === "offered") buttons = rec.mine ? operation("accept","Recibir trabajo") : "";
  else if (rec.state === "takeover") buttons = operation("take","Retomar en este puesto");
  else if (rec.state === "interrupted") buttons = rec.mine ? operation("resume","Recuperar ejecución") + btn("offerWork","Entregar trabajo","secondary") : "";
  else if (ch.closed || rec.state === "other" || rec.state === "running") buttons = "";
  else if (c.delivery_child) buttons = `<button type="button" class="secondary" data-card="${esc(c.delivery_child.parent)}">Abrir entrega coordinada</button>`;
  else buttons = (gate ? btn("chain", "Continuar: " + esc(ch.stations.find(s => s.id === last.station).label.toLowerCase()), "primary", `data-confirm="${last.station}"`) : btn("chain", ch.steps.length ? "Seguir" : "Ponte a ello", "primary")) +
    btn("chain", "Solo un paso", "secondary", 'data-until="paso"') + btn("chain", "Hasta la PR", "secondary", 'data-until="pr"') + (ch.steps.length ? btn("chainReset", "Empezar la cadena de cero", "quiet") : "");
  if (rec.state === "idle" && (rec.mine || last?.by === S.me.name) && !ch.closed) buttons += btn("offerWork","Entregar trabajo","secondary");
  if (warning) buttons = `<p class="notice-me" role="status">${esc(warning)}</p>` + buttons;
  const prs = Object.entries(ch.prs).map(([hop, pr]) => `<a href="${esc(pr.url)}" target="_blank" rel="noopener">PR #${pr.number} → ${esc(pr.base)}</a>${pr.merged ? " (fusionada)" : ""}`).join(" · ");
  const lines = chainLog[c.id] && chainLog[c.id].length ? chainLog[c.id] : ch.steps.filter(s => s.state !== "running").map(s => `${when(s.ts)} ${ICON[s.state] || ""} ${s.station}${s.hop ? " (promoción)" : ""}: ${s.detail || s.state}${s.seconds != null ? ` · ${s.seconds} s` : ""}`);
  const status = ch.running ? "En marcha" : ch.closed ? "Terminada" : last ? {waiting: "En espera", failed: "Parada por un fallo", ok: "Parada"}[last.state] || "" : "Sin empezar";
  return `<div class="strip">${strip}</div><p class="sub">${status}${last && !ch.running && last.state !== "ok" ? " · " + esc(last.detail) : ""}${ch.hop && hops.length ? ` · promoción ${Math.min(ch.hop + 1, hops.length)} de ${hops.length}` : ""}</p>${buttons ? `<div class="actions">${buttons}</div>` : ""}${prs ? `<p class="sub">${prs}</p>` : ""}<pre class="pre log" id="chainLog">${esc(lines.join("\n")) || "Aquí verás lo que va haciendo: ticket, rama, trabajo del motor, comprobaciones, commit, PR, checks y fusión."}</pre>`;
}
async function chainDo(body) {
  const cid = selected;
  try { const r = await api(`cards/${cid}/chain`, body); chainLog[cid] = r.log; put(r.card); wasRunning[cid] = r.running; tab = "Cadena"; render(); }
  catch (e) { toast(e.message); }
}
function chain(until, confirm) { chainDo({action: "start", until, confirm, reviewChanges:true}); }
async function pollChain() {
  const c = selected && getCard(selected);
  if (!c || !["team", "mine"].includes(view) || $("#dialog").open) return;
  if (!c.chain.running && !wasRunning[c.id]) return;
  try {
    const r = await api(`cards/${c.id}/chain`);
    chainLog[c.id] = r.log; put(r.card); wasRunning[c.id] = r.running;
    if (tab === "Cadena") { const y = $("#chainLog") ? $("#chainLog").scrollTop : 0, bottom = $("#chainLog") && $("#chainLog").scrollHeight - y - $("#chainLog").clientHeight < 30; render(); const el = $("#chainLog"); if (el) el.scrollTop = bottom ? el.scrollHeight : y; }
  } catch (e) { /* next tick */ }
}
async function loadMerges() { try { M = await api("merges"); if (view === "merges") render(); } catch (e) { toast(e.message); } }
function merges() {
  if (!M) return '<div class="panel panel-pad"><p class="empty">Cargando las PR del equipo…</p></div>';
  if (!M.connected) return '<div class="panel panel-pad"><p class="empty">Este puesto no tiene conexión con la forja. Pon la dirección en el perfil del equipo y tu token en «Este puesto».</p></div>';
  const ck = {success: '<span class="chip live">en verde</span>', failure: '<span class="chip" style="background:#f3d3c2;color:#7a2e12">fallidos</span>', pending: '<span class="chip hand">en marcha</span>', error: '<span class="chip hand">error</span>'};
  const rows = M.prs.map(p => `<tr><td><b>${esc(p.repo)} #${p.number}</b><br><span class="sub">${esc(p.branch)} → ${esc(p.base)}</span></td><td>${esc(p.title)}${p.card ? `<br><a href="#" data-card="${p.card}" data-goto="1" class="sub">${esc(p.ticket || "ver ficha")}</a>` : ""}</td><td>${esc(p.author)}</td><td>${ck[p.checks] || esc(p.checks)}</td><td>${p.approved.map(esc).join(", ") || "—"}</td><td><b>${esc(p.waits)}</b></td><td>${!p.mine && !p.approved.some(a => same(a, me())) ? btn("approve", "Aprobar", "primary", `data-repo="${esc(p.repo)}" data-number="${p.number}"`) : ""} <a href="${esc(p.url)}" target="_blank" rel="noopener">abrir</a></td></tr>`).join("");
  return `<div class="panel panel-pad"><table class="tbl"><thead><tr><th>PR</th><th>HISTORIA</th><th>AUTOR</th><th>CHECKS</th><th>APROBADA POR</th><th>ESPERA</th><th></th></tr></thead><tbody>${rows || '<tr><td colspan="7" class="empty">No hay PR abiertas.</td></tr>'}</tbody></table>${M.errors.map(e => `<div class="alert">${esc(e)}</div>`).join("")}<p class="sub" style="margin-top:12px">Las PR propias las fusiona su cadena cuando tienen aprobación y checks en verde; la promoción a la siguiente rama se abre sola.</p></div>`;
}
document.addEventListener("click", ev => { const a = ev.target.closest("[data-goto]"); if (a) { ev.preventDefault(); selected = a.dataset.card; view = "team"; bucket = ""; ownerF = ""; query = ""; tab = "Cadena"; render(); } });
