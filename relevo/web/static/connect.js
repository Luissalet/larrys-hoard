"use strict";
// Conexiones: what this workstation already has, and one button for each thing that is missing.
(() => {
  const dot = ok => `<span class="dot ${ok ? "on" : "off"}" aria-hidden="true"></span>`;
  const row = (ok, title, detail, actions = "") => `<div class="conn">${dot(ok)}<div><b>${esc(title)}</b><p class="sub">${detail}</p></div><div class="conn-actions">${actions}</div></div>`;
  const act = (what, label, cls = "secondary", extra = "") => `<button type="button" class="${cls}" data-connect="${what}" ${extra}>${label}</button>`;
  let C = null;

  async function load(note) {
    C = await api("connect");
    const e = C.engines, ed = e.editor, f = C.forge, j = C.jira, b = C.browser;
    const linked = C.repos.filter(r => r.path).length;
    const repoRows = C.repos.map(r => `<div class="conn-repo">${dot(!!r.path)}<span><b>${esc(r.name)}</b> ${r.forge ? `<span class="sub">${esc(r.forge)}</span>` : ""}</span><span class="mono sub">${esc(r.path || "sin enlazar en este puesto")}</span></div>`).join("");
    const engines = e.list.filter(x => x.available).map(x => esc(x.label)).join(", ") || "ninguno";
    show("Conexiones", `<p class="sub">Larry's Hoard mira lo que este puesto ya tiene y solo pide lo que falta. Nada de esto sale del ordenador.</p><div id="connNote" class="alert" ${note ? "" : "hidden"}>${esc(note || "")}</div>
<div class="overline" data-section="git">GIT Y REPOSITORIOS</div>
${row(!!C.git.version, "Git " + (C.git.version || "no encontrado"), esc(C.git.name ? `${C.git.name} · ${C.git.email}` : "Sin nombre ni correo configurados en git"), act("test", "Probar", "secondary", 'data-what="git"'))}
<form id="scanForm" class="conn" data-section="repos"><span class="dot ${linked ? "on" : "off"}"></span><div><b>${linked} de ${C.repos.length} repositorios enlazados</b><p class="sub">Indica la carpeta donde tienes tus checkouts y Larry's Hoard los enlaza por el nombre de su remoto.</p><input name="root" value="${esc(C.scan_root)}" placeholder="C:\\repos" class="wide"></div><div class="conn-actions"><button class="primary">Buscar y enlazar</button></div></form>${repoRows}
<div class="overline gap" data-section="forge">FORJA (PULL REQUESTS)</div>
${row(f.connected, f.api ? "Forja " + esc(f.host) : "Forja sin configurar", f.connected ? (f.source.startsWith("guardado") ? "Token guardado en este puesto." : `Credencial tomada de ${esc(f.source)}: no hay que escribir nada.`) : f.api ? `Este puesto no tiene credencial para ${esc(f.host)}. Crea un token (se abre la página ya rellenada) y pégalo en «Este puesto».` : "Se deduce de los remotos al enlazar los repositorios.", (f.token_page && !f.connected ? `<a class="secondary" target="_blank" rel="noopener" href="${esc(f.token_page)}">Crear token</a>` : "") + act("test", "Probar", "secondary", 'data-what="forge"'))}
<div class="overline gap" data-section="jira">JIRA</div>
${row(j.connected || j.browser_session, j.url ? "Jira " + esc(j.url.replace(/^https?:\/\//, "")) : "Jira sin dirección en el perfil", j.connected ? `Token guardado en este puesto${j.project ? " · proyecto " + esc(j.project) : ""}.` : j.browser_session ? "Sesión del navegador vinculada para consultar Jira." : j.url ? "Crea un token personal en tu perfil de Jira y pégalo en «Este puesto». Sin token, Larry's Hoard trabaja con una exportación CSV o con el navegador." : "Pide a quien lleve el perfil del equipo que ponga la dirección.", (j.token_page && !j.connected ? `<a class="secondary" target="_blank" rel="noopener" href="${esc(j.token_page)}">Crear token</a>` : "") + (j.url && !j.connected && b.installed ? (j.browser_session ? act("jira-browser-off", "Desvincular sesión") : act("jira-browser", "Usar sesión del navegador")) : "") + act("test", "Probar", "secondary", 'data-what="jira"'))}
<div class="overline gap" data-section="engine">MOTOR (EL MODELO QUE HACE EL TRABAJO)</div>
${row(!!e.current, e.current ? "En uso: " + esc(e.label) : "Ningún motor en uso", "Disponibles aquí: " + engines + ". Se elige en «Este puesto».", act("test", "Probar", "secondary", 'data-what="engine"'))}
${row(ed.installed && ed.copilot && ed.bridge, ed.installed ? "VS Code " + esc(ed.version) : "VS Code no encontrado", ed.installed ? (ed.copilot ? "Copilot instalado. " : "Sin la extensión de Copilot. ") + (ed.bridge ? "Extensión de Larry's Hoard instalada: en la paleta, «Larry's Hoard: Conectar modelo»." : "Falta la extensión de Larry's Hoard, que presta los modelos de tu cuenta del editor.") : "Con VS Code y Copilot, Larry's Hoard usa los modelos de tu cuenta sin más credenciales.", ed.installed && !ed.bridge ? act("vsix", "Instalar la extensión", "primary") : "")}
<div class="overline gap" data-section="browser">NAVEGADOR (PARA LO QUE NO TIENE API)</div>
${row(b.installed && b.channels.length > 0, b.installed ? "Playwright " + esc(b.version) : "Playwright sin instalar", (b.channels.length ? "Usa el " + b.channels.map(c => c === "msedge" ? "Edge" : "Chrome").join(" o el ") + " de este puesto con un perfil propio: inicias sesión una vez y se conserva." : "No se encuentra Edge ni Chrome.") + " Sirve para capturas de evidencia y para recetas de pasos (por ejemplo, escribir el ID en el planning en línea).", (b.installed ? "" : act("browser-install", "Instalar", "primary")) + act("test", "Probar", "secondary", 'data-what="browser"'))}
<form id="openForm" class="conn"><span class="dot ${b.installed ? "on" : "off"}"></span><div><b>Iniciar sesión en una web desde el navegador de Larry's Hoard</b><input name="url" placeholder="https://…" class="wide"></div><div class="conn-actions"><button class="secondary" ${b.installed ? "" : "disabled"}>Abrir</button></div></form>
<div class="conn" data-section="diag"><span class="dot on"></span><div><b>Diagnóstico</b><p class="sub">Un texto con el resultado de todas las comprobaciones, sin credenciales ni rutas personales, para pegárselo a quien te ayude.</p><textarea id="diagText" readonly rows="8" hidden class="wide mono"></textarea></div><div class="conn-actions"><button type="button" class="secondary" data-diag>Generar y copiar</button></div></div>
<p class="sub gap">Credenciales: ${esc(C.tokens_where)} · Red: ${C.network.proxy ? "proxy del sistema " + esc(C.network.proxy) : "sin proxy"} · certificados del ${esc(C.network.certificates)} · Python ${esc(C.python)}</p>`, true);
  }
  const say = t => { const n = $("#connNote"); if (n) { n.hidden = false; n.textContent = t; n.scrollIntoView({block: "nearest"}); } };

  document.addEventListener("click", async ev => {
    const open = ev.target.closest('[data-action="connect"]');
    if (open) { load().catch(e => toast(e.message)); return; }
    const cap = ev.target.closest('[data-action="capture"]');
    if (cap) {
      show("Captura de evidencia", `<form id="captureForm"><p class="sub">Larry's Hoard abre la página en el navegador del puesto, sin ventana, y guarda la imagen con la ficha para todo el equipo.</p><label class="field">Dirección de la página<input name="url" required placeholder="http://localhost:3000/ o la página del despliegue de pruebas"></label><div class="actions"><button class="primary">Capturar</button>${btn("close", "Cancelar")}</div></form>`);
      return;
    }
    const dg = ev.target.closest("[data-diag]");
    if (dg) {
      dg.disabled = true; dg.textContent = "Comprobando…";
      try {
        const r = await api("connect/diagnostic", {}); const t = $("#diagText");
        t.hidden = false; t.value = r.text; t.select();
        try { await navigator.clipboard.writeText(r.text); dg.textContent = "Copiado"; } catch (e) { dg.textContent = "Selecciónalo y copia"; }
      } catch (e) { say(e.message); dg.textContent = "Generar y copiar"; }
      dg.disabled = false; return;
    }
    const b = ev.target.closest("[data-connect]");
    if (!b) return;
    b.disabled = true; say("Probando…");
    try {
      const what = b.dataset.connect;
      const r = what === "test" ? await api("connect/test", {what: b.dataset.what}) : await api("connect/" + what, {});
      await load((r.ok === false ? "No: " : "Sí: ") + r.detail);
    } catch (e) { say(e.message); b.disabled = false; }
  });
  document.addEventListener("submit", async ev => {
    const id = ev.target.id;
    if (!["scanForm", "openForm", "captureForm"].includes(id)) return;
    ev.preventDefault(); ev.stopImmediatePropagation();
    const data = Object.fromEntries(new FormData(ev.target));
    try {
      if (id === "scanForm") {
        const r = await api("connect/scan", {root: data.root});
        let note = `${r.found.length} checkout(s) encontrados; enlazados: ${r.linked.join(", ") || "ninguno nuevo"}.`;
        if (r.proposal) { await api("connect/forge", r.proposal); P = await api("profile"); note += ` Forja deducida de los remotos y guardada en el perfil del equipo: ${r.proposal.api}.`; }
        if (r.manual_hosts?.length) note += " Las PR de " + r.manual_hosts.join(", ") + " se gestionan en su propia forja.";
        await refresh(true); await load(note);
      } else if (id === "openForm") {
        const r = await api("browser/open", {url: data.url}); say(r.detail);
      } else {
        message("Capturando…");
        const card = await api(`cards/${selected}/capture`, {url: data.url});
        put(card); tab = "Ficha"; $("#dialog").close(); render(); toast("Captura guardada en la ficha.");
      }
    } catch (e) { ($("#connNote") ? say : message)(e.message); }
  }, true);
})();
