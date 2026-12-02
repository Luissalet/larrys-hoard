"use strict";

window.RelevoKnowledge = (() => {
  const html = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const button = (key, label, cls = "secondary") => `<button type="button" class="${cls}" data-k="${key}">${html(label)}</button>`;
  const opts = (values, current = "") => values.map(v => `<option value="${html(v)}" ${v === current ? "selected" : ""}>${html(v)}</option>`).join("");
  const query = {q:"", category:"", tag:"", archived:"false"};
  let holder, shell, state, active = "", current, documents = [], editing = false, request = 0, detailRequest = 0, stamp, timer;

  function open(id) {
    if (!id) return;
    active = id;
    editing = false;
    history.replaceState(null, "", location.pathname + location.search + "#knowledge/" + encodeURIComponent(id));
    if (!shell?.isConnected) document.querySelector('[data-nav="knowledge"]')?.click();
    if (shell?.isConnected) {
      showDoc(id);
      if (matchMedia("(max-width:650px)").matches) pane().scrollIntoView({block:"start"});
    }
  }
  function note(message) { shell.querySelector(".k-status").textContent = message; }
  const pane = () => shell.querySelector(".k-detail");

  function mount(root, snapshot) {
    if (!root) return;
    state = snapshot;
    const fresh = holder !== root || !shell || !root.contains(shell);
    if (fresh) {
      holder = root;
      shell = document.createElement("section");
      shell.className = "knowledge";
      shell.dataset.kbRoot = "";
      shell.innerHTML = `<div class="k-bar"><label>Buscar documentación<input type="search" data-f="q" placeholder="Título, texto, etiqueta o ticket"></label><label>Categoría<select data-f="category"></select></label><label>Etiqueta<select data-f="tag"></select></label><label>Estado<select data-f="archived"><option value="false">Activos</option><option value="true">Archivados</option></select></label>${button("new","Añadir documento","primary")}</div><p class="k-status" role="status"></p><div class="k-columns"><div class="panel k-list" aria-label="Resultados"></div><article class="panel k-detail"></article></div>`;
      root.replaceChildren(shell);
      shell.querySelector('[data-f="q"]').value = query.q;
      shell.querySelector('[data-f="archived"]').value = query.archived;
      function filterChanged() {
        if (!editing) {
          active = ""; current = null; ++detailRequest;
          if (location.hash.startsWith("#knowledge/")) history.replaceState(null, "", location.pathname + location.search + "#knowledge");
        }
      }
      shell.addEventListener("input", e => {
        if (e.target.dataset.f !== "q") return;
        filterChanged();
        query.q = e.target.value; clearTimeout(timer); timer = setTimeout(load, 120);
      });
      shell.addEventListener("change", e => {
        if (!e.target.dataset.f || e.target.dataset.f === "q") return;
        filterChanged();
        query[e.target.dataset.f] = e.target.value; load();
      });
      shell.addEventListener("click", handleClick);
      shell.addEventListener("submit", saveForm);
      editing = false;
      const deep = location.hash.match(/^#knowledge\/(doc-[a-f0-9]+)$/);
      active = deep ? deep[1] : "";
      current = null;
      if (active) showDoc(active);
    }
    if (fresh || snapshot.stamp !== stamp) {
      stamp = snapshot.stamp; load();
    }
  }

  async function load() {
    const version = ++request;
    try {
      const response = await api("knowledge?" + new URLSearchParams(query));
      if (version !== request || !shell?.isConnected) return;
      documents = response.items;
      for (const [key, items] of [["category",response.categories],["tag",response.tags]]) {
        const select = shell.querySelector(`[data-f="${key}"]`);
        select.innerHTML = `<option value="">Todas</option>` + opts(items,query[key]);
      }
      shell.querySelector(".k-list").innerHTML = documents.map(d =>
        `<button type="button" data-doc="${html(d.id)}" aria-current="${d.id === active}"><strong>${html(d.title)}</strong><small>${html([d.category,d.repo].filter(Boolean).join(" · "))}</small>${d.excerpt ? `<span>${html(d.excerpt)}</span>` : ""}</button>`).join("") || '<p class="empty">No hay documentos que coincidan con estos filtros.</p>';
      if (editing) return;
      if (!active && documents.length) { active = documents[0].id; await showDoc(active); }
      else if (active) await showDoc(active);
      else pane().innerHTML = '<p class="empty">Selecciona un documento o añade uno a la biblioteca.</p>';
    } catch (e) { if (version === request) note(e.message); }
  }

  async function showDoc(id) {
    const version = ++detailRequest;
    try {
      const doc = await api("knowledge/" + encodeURIComponent(id));
      if (version !== detailRequest || id !== active || editing || !shell?.isConnected) return;
      current = doc;
      const card = state.cards.find(c => c.id === doc.card);
      const linked = [doc.repo, card ? (card.effective.ticket || card.effective.title) : doc.card].filter(Boolean);
      pane().innerHTML = `<button type="button" data-k="list" class="quiet k-back">Volver a resultados</button><div class="k-head"><div><small>${html(doc.category || "Documento")}${doc.archived ? " · Archivado" : ""}</small><h2>${html(doc.title)}</h2></div>${button("edit","Editar")}</div>
      ${linked.length ? `<p class="k-meta">${html(linked.join(" · "))}</p>` : ""}
      ${doc.tags.length ? `<div class="k-tags">${doc.tags.map(t => `<span>${html(t)}</span>`).join("")}</div>` : ""}
      ${doc.engine_context ? '<p class="k-meta">Extracto habilitado para el motor.</p>' : ""}
      ${doc.body ? `<div class="k-body">${html(doc.body)}</div>` : ""}
      ${doc.url ? `<p><a href="${html(doc.url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">Abrir enlace ↗</a><small class="k-url">${html(doc.url)}</small></p>` : ""}
      ${doc.conflicts.map((c,i) => `<div class="alert"><strong>Edición simultánea de ${html(c.author)}</strong><p>${html(Object.entries(c.proposed).map(([key,v]) => key + ": " + String(v)).join("\n"))}</p><button type="button" data-resolve="${i}">Revisar propuesta</button><button type="button" data-dismiss="${i}">Mantener versión actual</button></div>`).join("")}
      <footer class="k-foot"><small>Actualizado por ${html(doc.author)} · ${html(new Date(doc.updated * 1000).toLocaleDateString("es-ES"))}</small>${button("archive",doc.archived ? "Restaurar" : "Archivar")}</footer>`;
      for (const b of shell.querySelectorAll("[data-doc]")) b.setAttribute("aria-current",String(b.dataset.doc === id));
    } catch (e) { if (version === detailRequest) note(e.message); }
  }

  function form(doc = {}, resolve = "") {
    ++detailRequest; editing = true;
    const repos = [...new Set([...Object.keys(state.me?.repos || {}),...state.cards.map(c => c.effective.repo).filter(Boolean)])].sort();
    const cards = state.cards.map(c => `<option value="${html(c.id)}" ${c.id === doc.card ? "selected" : ""}>${html([c.effective.ticket,c.effective.title].filter(Boolean).join(" · "))}</option>`).join("");
    pane().innerHTML = `<h2>${doc.id ? "Editar documento" : "Añadir documento"}</h2><form class="k-form" data-id="${html(doc.id || "")}" data-rev="${html(doc.rev || "")}" data-resolve="${html(resolve)}">
    <label>Título<input name="title" required maxlength="180" value="${html(doc.title)}"></label>
    <label>Nota o documentación<textarea rows="6" name="body" maxlength="16000">${html(doc.body)}</textarea></label>
    <label>Enlace de referencia<input type="url" name="url" placeholder="https://…" maxlength="2000" value="${html(doc.url)}"></label>
    <div class="k-form-cols"><label>Categoría<input name="category" maxlength="60" value="${html(doc.category)}"></label><label>Etiquetas, separadas por comas<input name="tags" value="${html((doc.tags || []).join(", "))}"></label><label>Repositorio<input name="repo" list="k-repo-list" value="${html(doc.repo)}"><datalist id="k-repo-list">${opts(repos)}</datalist></label><label>Ficha<select name="card"><option value="">Sin ficha vinculada</option>${cards}</select></label></div>
    <label class="k-permission"><input type="checkbox" name="engine_context" ${doc.engine_context ? "checked" : ""}>Incluir un extracto en el encargo del motor</label>
    <small class="k-permission-help">Vincula un repositorio o una ficha y escribe la nota que podrá leer el motor.</small>
    <div><button type="submit" class="primary">Guardar documento</button> ${button("cancel","Cancelar")}</div></form>`;
    const editor = pane().querySelector(".k-form");
    editor.original = doc.id ? current : null;
    const permission = editor.elements.engine_context;
    function updatePermission() {
      const eligible = Boolean(editor.elements.body.value.trim() && (editor.elements.repo.value.trim() || editor.elements.card.value));
      permission.disabled = !eligible;
      if (!eligible) permission.checked = false;
    }
    editor.addEventListener("input", updatePermission);
    editor.addEventListener("change", updatePermission);
    updatePermission();
    editor.querySelector('[name="title"]').focus();
  }

  async function saveForm(e) {
    if (!e.target.matches(".k-form")) return;
    e.preventDefault();
    const f = e.target, values = Object.fromEntries(new FormData(f));
    values.engine_context = f.elements.engine_context.checked;
    values.tags = values.tags.split(",").map(t => t.trim()).filter(Boolean);
    if (f.dataset.id) {
      for (const field of Object.keys(values)) {
        if (JSON.stringify(values[field]) === JSON.stringify(f.original[field])) delete values[field];
      }
      values.rev = Number(f.dataset.rev);
    }
    if (f.dataset.resolve) values.resolve = f.dataset.resolve;
    const submit = f.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      const updated = await api("knowledge" + (f.dataset.id ? "/" + encodeURIComponent(f.dataset.id) : ""), values);
      active = updated.id; editing = false; note("Documento guardado."); await load();
    } catch (err) {
      note(err.message);
      if (err.status === 409 && err.data?.card) {
        const latest = err.data.card;
        f.querySelector(".k-revision")?.remove();
        const revision = document.createElement("div");
        revision.className = "alert k-revision";
        const changed = Object.keys(values).filter(k => k !== "rev" && k !== "resolve" && JSON.stringify(latest[k]) !== JSON.stringify(f.original[k]));
        const fields = {body:"Nota", title:"Título", url:"Enlace", repo:"Repositorio", category:"Categoría", tags:"Etiquetas", card:"Ficha"};
        revision.textContent = changed.length ? "Versión guardada por el equipo:" : "El equipo ha cambiado otros campos. Puedes guardar los tuyos.";
        for (const k of changed) {
          const line = document.createElement("p");
          line.textContent = (fields[k] || k) + ": " + String(latest[k]); revision.append(line);
        }
        const retry = document.createElement("button");
        retry.type = "button"; retry.textContent = "Guardar mis cambios sobre esta versión";
        retry.onclick = () => { f.dataset.rev = String(latest.rev); revision.remove(); f.requestSubmit(); };
        revision.append(retry); f.insertBefore(revision, submit.parentElement);
      }
    }
    finally { submit.disabled = false; }
  }

  async function handleClick(e) {
    const el = e.target.closest("button");
    if (!el) return;
    try {
      if (el.dataset.doc) { open(el.dataset.doc); return; }
      if (el.dataset.k === "list") {
        const target = shell.querySelector('[data-doc][aria-current="true"]') || shell.querySelector('[data-f="q"]');
        target.focus(); target.scrollIntoView({block:"center"}); return;
      }
      if (el.dataset.k === "new") { form(); pane().querySelector('[name="title"]').focus(); return; }
      if (el.dataset.k === "edit") { form(current); return; }
      if (el.dataset.k === "cancel") { editing = false; await load(); return; }
      if (el.dataset.resolve !== undefined) {
        const conflict = current.conflicts[Number(el.dataset.resolve)];
        form({...current,...conflict.proposed},conflict.id); return;
      }
      if (el.dataset.dismiss !== undefined) {
        await api("knowledge/" + current.id,{rev:current.rev,resolve:current.conflicts[Number(el.dataset.dismiss)].id});
        await load(); return;
      }
      if (el.dataset.k === "archive") {
        await api("knowledge/" + current.id,{rev:current.rev,archived:!current.archived});
        active = ""; current = null; history.replaceState(null,"",location.pathname + location.search + "#knowledge"); await load();
      }
    } catch (err) { note(err.message); }
  }

  async function context(element, repo, card) {
    if (!element) return;
    const key = [repo,card,state?.stamp].join("|");
    element.dataset.kKey = key;
    try {
      const {items} = await api("knowledge/context?" + new URLSearchParams({repo:repo || "",card:card || ""}));
      if (!element.isConnected || element.dataset.kKey !== key) return;
      element.replaceChildren();
      if (!items.length) return;
      const heading = document.createElement("h3"); heading.textContent = "Documentación relacionada"; element.append(heading);
      for (const item of items) {
        const link = document.createElement("a"); link.href = "#knowledge/" + encodeURIComponent(item.id); link.textContent = item.title;
        link.onclick = e => { e.preventDefault(); open(item.id); }; element.append(link);
      }
    } catch (err) { if (element.isConnected) element.textContent = err.message; }
  }
  return {mount,open,context};
})();
