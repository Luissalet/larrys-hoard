"use strict";
(() => {
  const byId = id => document.getElementById(id);
  const form = byId("setup-form"), picker = byId("picker");
  let pickerInput, pickerKind, listing, listingId = 0, filterTimer;
  const fields = ["name", "jira_id", "team", "planning", "planning_mode", "jira_export", "engine", "model"];
  const notice = msg => { byId("feedback").textContent = msg; };
  async function api(url, body) {
    const options = {cache: "no-store"};
    if (body !== undefined) Object.assign(options, {method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(body)});
    const response = await fetch("/api/" + url, options);
    const data = await response.json();
    if (!response.ok) throw Error(data.error || "No se pudo leer el puesto.");
    return data;
  }
  function make(tag, text) {
    const el = document.createElement(tag); if (text !== undefined) el.textContent = text;
    return el;
  }
  function button(text, action) {
    const el = make("button", text); el.type = "button"; el.addEventListener("click", action); return el;
  }
  function repo(alias = "", path = "") {
    const row = make("div"); row.className = "repo";
    const first = make("label", "Nombre en el equipo"), second = make("label", "Carpeta del checkout");
    const name = make("input"), dir = make("input"), group = make("span");
    group.className = "field-path"; name.dataset.alias = ""; dir.dataset.checkout = "";
    name.value = alias; dir.value = path; name.required = true; dir.required = true;
    group.append(dir, button("Explorar", () => openPicker(dir, "folder")));
    first.append(name); second.append(group); row.append(first, second, button("Quitar de la lista", () => row.remove()));
    byId("repos").append(row);
  }
  function payload() {
    const out = Object.fromEntries(fields.map(key => [key, form.elements[key].value.trim()]));
    for (const key of ["planning_aliases", "jira_aliases"]) out[key] = form.elements[key].value.split(/\r?\n/).map(v => v.trim()).filter(Boolean);
    const entries = Array.from(byId("repos").children).map(row => [row.querySelector("[data-alias]").value.trim(), row.querySelector("[data-checkout]").value.trim()]);
    if (new Set(entries.map(r => r[0])).size !== entries.length) throw Error("Hay dos repositorios con el mismo nombre.");
    out.repos = Object.fromEntries(entries);
    return out;
  }
  function join(parent, name) {
    return parent + (/[\\/]$/.test(parent) ? "" : parent.includes("\\") ? "\\" : "/") + name;
  }
  async function list(path = "", filter = "") {
    const seq = ++listingId;
    try {
      const result = await api("setup/browse", {kind: pickerKind, path, filter});
      if (seq !== listingId) return;
      listing = result; byId("folder").value = result.folder; byId("entries").replaceChildren();
      byId("drives").replaceChildren(new Option("Elegir…", ""), ...result.roots.map(p => new Option(p, p)));
      byId("pick-note").textContent = result.more ? "Se muestran los primeros 200. Filtra por el nombre." : result.entries.length ? "" : "Sin coincidencias.";
      for (const e of result.entries) byId("entries").append(button((e.directory ? "▸ " : "") + e.name, () => {
        const selected = join(result.folder, e.name);
        if (e.directory) { byId("filter").value = ""; list(selected); }
        else { pickerInput.value = selected; picker.close(); }
      }));
    } catch (err) { if (seq === listingId) byId("pick-note").textContent = err.message; }
  }
  function openPicker(input, kind) {
    pickerInput = input; pickerKind = kind; listing = null; byId("folder").value = input.value;
    byId("entries").replaceChildren(); byId("filter").value = ""; byId("pick-note").textContent = "";
    byId("choose").hidden = kind !== "folder"; picker.showModal(); list(input.value);
  }
  byId("go").onclick = () => list(byId("folder").value);
  byId("up").onclick = () => { if (listing) { byId("filter").value = ""; list(listing.parent); } };
  byId("drives").onchange = e => { if (e.target.value) list(e.target.value); };
  byId("filter").oninput = () => { clearTimeout(filterTimer); filterTimer = setTimeout(() => list(byId("folder").value, byId("filter").value), 180); };
  byId("choose").onclick = () => { if (listing) { pickerInput.value = listing.folder; picker.close(); } };
  byId("cancel").onclick = () => picker.close();
  document.querySelectorAll("[data-browse]").forEach(b => {
    b.onclick = () => openPicker(form.elements[b.dataset.browse], {team:"folder", planning:"planning", jira_export:"jira"}[b.dataset.browse]);
  });
  byId("add-repo").onclick = () => repo();
  async function fill() {
    const data = await api("setup");
    byId("team-profile").hidden = Boolean(data.first_run);
    form.elements.name.required = !data.name_configured;
    if (data.name_configured) form.elements.name.placeholder = "Conservar el nombre guardado";
    if (data.team_configured) form.elements.team.placeholder = "Conservar la carpeta configurada";
    const engines = form.elements.engine;
    engines.add(new Option("Según el perfil del equipo", ""));
    for (const item of data.engines) engines.add(new Option(item.label, item.id));
    if (data.settings.engine && !Array.from(engines.options).some(x => x.value === data.settings.engine)) {
      engines.add(new Option(data.settings.engine, data.settings.engine));
    }
    for (const key of fields) form.elements[key].value = data.settings[key] || "";
    for (const key of ["planning_aliases", "jira_aliases"]) form.elements[key].value = (data.settings[key] || []).join("\n");
    Object.entries(data.settings.repos).forEach(([key, value]) => repo(key, value));
  }
  byId("diagnose").onclick = async e => {
    if (!form.reportValidity()) return;
    const btn = e.currentTarget; btn.disabled = true; notice("Comprobando el puesto…");
    try {
      const answer = await api("setup/check", payload());
      const ul = byId("results").querySelector("ul"); ul.replaceChildren();
      for (const check of answer.checks) {
        const li = make("li");
        li.append(make("b", check.label), make("span", " · " + ({ok:"Comprobado", attention:"Revisar", info:"Información"}[check.state]) + " · " + check.detail));
        ul.append(li);
      }
      byId("results").hidden = false; notice("Diagnóstico terminado.");
    } catch (err) { notice(err.message); } finally { btn.disabled = false; }
  };
  form.onsubmit = async e => {
    e.preventDefault();
    const submit = form.querySelector('[type="submit"]'); submit.disabled = true;
    try {
      const result = await api("setup/save", payload());
      if (result.opening) {
        notice("Preferencias guardadas. Abriendo el tablero…");
        for (let i = 0; i < 40; i++) {
          await new Promise(r => setTimeout(r, 300));
          try { await api("me"); location.assign("/"); return; } catch (_) { /* entre los dos servidores */ }
        }
      }
      byId("done").hidden = false;
      notice(result.restart ? "Guardado. Cierra la ventana del servidor y vuelve a abrir Larry's Hoard para activar el nombre y la carpeta del equipo." : "Puesto guardado.");
    } catch (err) { notice(err.message); } finally { submit.disabled = false; }
  };
  fill().catch(e => { notice(e.message); form.querySelectorAll("input,select,button").forEach(el => { el.disabled = true; }); });
})();
