"use strict";
// Analysis reports of the linked checkouts, grouped so that one story fixes one thing.
(() => {
  const sev = {critical: "Crítica", high: "Alta", medium: "Media", low: "Baja", info: "Informativa"};
  async function open(note) {
    const data = await api("vulns");
    const body = data.repos.map(r => {
      if (!r.linked) return "";
      const rows = r.groups.map(g => `<label class="vuln ${esc(g.severity)}"><input type="checkbox" name="${esc(r.repo)}" value="${esc(g.key)}" ${g.card ? "disabled" : ["critical", "high"].includes(g.severity) ? "checked" : ""}>
<span><b>${esc(g.title)}</b><small>${esc(sev[g.severity] || g.severity)} · ${esc(g.kind)}${g.package && g.kind === "dependencia" ? " · " + esc(g.package) + (g.version ? " " + esc(g.version) : "") : ""}${g.rules.length ? " · " + esc(g.rules.slice(0, 4).join(", ")) : ""}</small></span>
${g.card ? `<button type="button" class="quiet" data-vuln-card="${esc(g.card)}">${esc(g.ticket || "Ver historia")}</button>` : ""}</label>`).join("");
      const srv = data.server.url && r.server.project ? `<p class="sub">Servidor de análisis: proyecto <code>${esc(r.server.project)}</code>${r.server.fetched ? " · traído " + new Date(r.server.fetched * 1000).toLocaleString("es") : " · sin traer todavía"} <button type="button" class="quiet" data-vuln-fetch="${esc(r.repo)}" ${data.server.token ? "" : "disabled"}>Traer del servidor</button></p>` : "";
      return `<div class="overline gap">${esc(r.repo.toUpperCase())}</div>${srv}${rows || `<p class="sub">${r.files.length ? "El informe no trae avisos." : "No hay informes de análisis en este checkout (se buscan en las rutas del perfil)."}</p>`}${r.errors.map(e => `<p class="sub">No se pudo leer ${esc(e)}</p>`).join("")}`;
    }).join("");
    const any = data.repos.some(r => r.groups.some(g => !g.card));
    show("Historias desde el informe de análisis", `<p class="sub">Un aviso repetido es un solo arreglo: los de una misma dependencia se cierran con una actualización y los de código se agrupan por regla. Marca los grupos y se abre una historia de vulnerabilidad por cada uno, a tu nombre.</p><div id="vulnNote" class="alert" ${note ? "" : "hidden"}>${esc(note || "")}</div>
${data.server.url && !data.server.token ? `<form id="vulnToken" class="conn"><span class="dot off"></span><div><b>Token del servidor de análisis</b><p class="sub">Se guarda en el almacén de credenciales de este puesto. Con él, «Traer del servidor» baja los avisos abiertos de cada proyecto.</p><input name="token" type="password" autocomplete="off" class="wide"></div><div class="conn-actions"><button class="secondary">Guardar</button></div></form>` : ""}<form id="vulnForm">${body || '<p class="sub">Enlaza primero tus repositorios en Conexiones.</p>'}<div class="actions gap"><button class="primary" ${any ? "" : "disabled"}>Abrir historias</button>${btn("close", "Cerrar")}</div></form>`, true);
  }
  document.addEventListener("click", ev => {
    if (ev.target.closest('[data-action="vulns"]')) { open().catch(e => toast(e.message)); return; }
    const f = ev.target.closest("[data-vuln-fetch]");
    if (f) {
      f.disabled = true; f.textContent = "Trayendo…";
      api("vulns/fetch", {repo: f.dataset.vulnFetch}).then(r => open(`${r.count} avisos abiertos traídos de ${r.repo}.`)).catch(e => { open(e.message); });
      return;
    }
    const c = ev.target.closest("[data-vuln-card]");
    if (c) { selected = c.dataset.vulnCard; view = "team"; tab = "Ruta"; $("#dialog").close(); render(); $("#detail")?.scrollIntoView({block: "nearest"}); }
  });
  document.addEventListener("submit", async ev => {
    if (ev.target.id === "vulnToken") {
      ev.preventDefault(); ev.stopImmediatePropagation();
      const token = new FormData(ev.target).get("token").trim();
      if (token) { await api("me", {tokens: {sonar: token}}); await open("Token guardado."); }
      return;
    }
    if (ev.target.id !== "vulnForm") return;
    ev.preventDefault(); ev.stopImmediatePropagation();
    const byRepo = {};
    ev.target.querySelectorAll("input[type=checkbox]:checked:not(:disabled)").forEach(i => (byRepo[i.name] = byRepo[i.name] || []).push(i.value));
    let made = 0;
    try {
      for (const [repo, keys] of Object.entries(byRepo)) made += (await api("vulns/open", {repo, keys})).created.length;
      await refresh(true); await open(made ? `${made} ${made === 1 ? "historia abierta" : "historias abiertas"}. Están en la mesa, listas para arrancar su cadena.` : "No había nada marcado.");
    } catch (e) { const n = $("#vulnNote"); n.hidden = false; n.textContent = e.message; }
  }, true);
})();
