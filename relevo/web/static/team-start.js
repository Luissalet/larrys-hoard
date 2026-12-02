"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const form = $("team-form");
  const field = name => form.elements.namedItem(name);
  const labels = {
    title: "Título de la historia", details: "Descripción", owner: "Responsable",
    ticket: "ID Jira", assigned_on: "Fecha de asignación", repo: "Repositorio (opcional)",
    component: "Componente (opcional)"
  };
  let state;
  function make(tag, content) {
    const el = document.createElement(tag);
    if (content !== undefined) el.textContent = content;
    return el;
  }
  function control(parent, label, el) {
    const wrap = make("label", label);
    wrap.append(el);
    parent.append(wrap);
    return el;
  }
  function input(placeholder) {
    const el = make("input");
    el.placeholder = placeholder || "";
    return el;
  }
  function option(select, key, label) { select.add(new Option(label, key)); }
  function flow() { return state.templates[field("template").value]; }
  function preview() {
    const f = flow();
    const seq = Object.entries(f.components).map(([name, rules]) =>
      name + " → " + rules.promotion.map(b => b === "@integration" ? "integración verificada" : b).join(" → "));
    $("flow-preview").textContent = "Rama " + field("prefix").value + "EQUIPO-123 desde " + f.base + ". " + seq.join(". ") + ".";
  }
  function columns() {
    const f = flow();
    for (const [key, label] of Object.entries(labels)) {
      let el = field("col-" + key);
      if (!el) {
        el = input("");
        el.name = "col-" + key;
        el.maxLength = 100;
        el.required = ["title", "owner", "ticket"].includes(key);
        control($("columns"), label, el);
      }
      // A template change only replaces defaults the person has not edited.
      if (!el.dataset.edited) el.value = f.columns[key] || "";
      el.oninput = () => { el.dataset.edited = "true"; };
    }
  }
  function renderRoute(alias) {
    const row = make("div");
    row.className = "route"; row.dataset.repo = alias;
    row.append(make("h2", alias));
    const pair = make("div"); pair.className = "pair"; row.append(pair);
    const component = control(pair, "Componente", make("select"));
    component.className = "component";
    const keywords = control(pair, "Palabras clave, separadas por comas", input("Ej. pagos, cartera digital"));
    keywords.className = "keywords";
    const git = make("div"); git.className = "pair"; row.append(git);
    const integration = control(git, "Rama de integración", make("select"));
    integration.className = "integration";
    const slug = control(git, "Repositorio GitHub (opcional)", input("organización/repositorio"));
    slug.className = "slug";
    function update() {
      const active = Boolean(component.value);
      keywords.disabled = !active;
      slug.disabled = !active || !field("forge").value.trim();
      const hasIntegration = flow().components[component.value]?.merge_first === "@integration";
      integration.parentElement.hidden = !hasIntegration;
      integration.disabled = !hasIntegration;
    }
    function refit() {
      const old = component.value;
      component.replaceChildren(); option(component, "", "Omitir este repositorio");
      for (const name of Object.keys(flow().components)) option(component, name, name);
      if (Object.hasOwn(flow().components, old)) component.value = old;
      integration.replaceChildren(); option(integration, "", "Detectar con Git");
      for (const name of flow().integrations) option(integration, name, name);
      update();
    }
    component.addEventListener("change", update);
    field("forge").addEventListener("input", update);
    field("template").addEventListener("change", refit);
    refit(); $("routes").append(row);
  }
  async function request(body) {
    const opts = {cache: "no-store"};
    if (body) Object.assign(opts, {method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(body)});
    const res = await fetch("/api/team-start", opts);
    const data = await res.json();
    if (!res.ok) throw Object.assign(Error(data.error || "No se pudo abrir el perfil."), {status: res.status});
    return data;
  }
  function showExisting(message) {
    $("status").textContent = message;
    form.hidden = true;
    $("finish").hidden = false;
  }
  function start(data) {
    state = data;
    $("destination").hidden = false;
    $("folder").textContent = data.folder;
    if (data.exists) return showExisting("Perfil activo de " + data.team + (data.external ? " en una ubicación configurada para este puesto." : "."));
    $("status").textContent = "Define una vez el flujo de ramas, las columnas y los repositorios que usará el equipo.";
    for (const [id, f] of Object.entries(data.templates)) option(field("template"), id, f.label);
    field("template").addEventListener("change", () => { columns(); preview(); });
    field("prefix").addEventListener("input", preview);
    $("book-info").textContent = data.planningLinked ? "Se usará el libro registrado en cada puesto." : "Puedes vincular el libro de este puesto en «Mi puesto».";
    $("route-info").textContent = data.repos.length
      ? "Elige un componente para cada alias que quieras compartir. Se comparan las expresiones literales con el título y la descripción de cada encargo."
      : "Puedes compartir el perfil sin repositorios. Para definir el encaminamiento ahora, registra los checkouts en «Mi puesto» y vuelve aquí.";
    data.repos.forEach(renderRoute);
    columns(); preview(); form.hidden = false;
  }
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const submit = form.querySelector("[type=submit]");
    if (submit.disabled) return;
    submit.disabled = true;
    $("feedback").textContent = "";
    const rows = Array.from($("routes").children);
    const routes = rows.filter(row => row.querySelector(".component").value).map(row => {
      const el = cls => row.querySelector("." + cls);
      return {repo: row.dataset.repo, component: el("component").value,
        keywords: el("keywords").value.split(",").map(s => s.trim()).filter(Boolean),
        integration: el("integration").disabled ? "" : el("integration").value,
        slug: el("slug").disabled ? "" : el("slug").value.trim()};
    });
    try {
      const data = await request({
        team: field("team").value, template: field("template").value, branch_prefix: field("prefix").value,
        planning: {sheet: field("sheet").value, header_row: Number(field("header").value),
          columns: Object.fromEntries(Object.keys(labels).map(key => [key, field("col-" + key).value]))},
        jira: {url: field("jira").value, project: field("project").value},
        forge: {api: field("forge").value}, routes
      });
      showExisting("Perfil de " + data.team + " creado. Los puestos conectados a esta carpeta lo cargarán al sincronizar.");
    } catch (err) {
      if (err.status === 409) showExisting("Otro puesto ya ha creado el perfil del equipo.");
      else $("feedback").textContent = err.message;
    } finally { submit.disabled = false; }
  });
  request().then(start).catch(err => { $("status").textContent = err.message; });
})();
