"use strict";
(() => {
  const finder = document.getElementById("finder");
  const field = document.getElementById("finder-input");
  const results = document.getElementById("finder-results");
  const status = document.getElementById("finder-status");
  const menu = document.getElementById("nav-toggle");
  const actions = [
    ["Mi jornada", "Encargos de hoy", () => { go("team"); $("#jornada-command").focus(); }],
    ["Necesita atención", "Revisiones, traslados y recuperaciones", () => go("attention")],
    ["Biblioteca del equipo", "Enlaces y notas", () => go("knowledge")],
    ["Reglas del equipo", "Instrucciones y comprobaciones", () => window.RelevoRules.open("team")],
    ["Configurar puesto", "Asistente de puesta en marcha", () => location.assign("/setup.html")],
    ["Fusiones", "Pull requests, checks y aprobaciones", () => go("merges")],
    ["Conexiones", "Git, Jira, forja, motor y navegador de este puesto", () => window.RelevoGuide.open({kind:"setting", open:{where:"connect"}})],
    ["Este puesto", "Planning, repositorios, motor y credenciales", () => window.RelevoGuide.open({kind:"setting", open:{where:"station"}})],
    ["Documentación", "Qué hace Larry's Hoard y cómo se usa", () => window.RelevoGuide.docs()],
  ];
  const labels = {story:"Historia", rule:"Regla", document:"Biblioteca", setting:"Ajuste", doc:"Documentación"};
  let generation = 0, timer;

  function go(next) {
    view = next; bucket = ""; query = ""; ownerF = "";
    if (next !== "knowledge" && location.hash.startsWith("#knowledge")) history.replaceState(null, "", location.pathname + location.search);
    render();
    if (view === "merges") loadMerges();
  }
  function collapseMenu() { menu.setAttribute("aria-expanded", "false"); }
  menu.onclick = () => menu.setAttribute("aria-expanded", String(menu.getAttribute("aria-expanded") !== "true"));
  document.getElementById("sidebar-links").addEventListener("click", e => {
    if (e.target.closest("button,a")) collapseMenu();
  });

  function option(label, detail, kind, run) {
    const row = document.createElement("button");
    row.type = "button"; row.className = "finder-result";
    const content = document.createElement("span");
    const title = document.createElement("strong");
    title.textContent = label;
    const subtitle = document.createElement("small");
    subtitle.textContent = detail;
    content.append(title, subtitle);
    const type = document.createElement("span");
    type.className = "finder-kind"; type.textContent = kind;
    row.append(content, type);
    row.onclick = async () => {
      finder.close();
      try { await run(); } catch (error) { toast(error.message); }
    };
    return row;
  }
  function openResult(hit) {
    if (hit.kind === "setting" || hit.kind === "doc") return window.RelevoGuide.open(hit);
    if (hit.kind === "rule") return window.RelevoRules.open(hit.id);
    if (hit.kind === "document") {
      go("knowledge"); return window.RelevoKnowledge.open(hit.id);
    }
    selected = hit.id; tab = "Cadena"; go("team");
    $("#detail")?.scrollIntoView({block:"nearest"});
  }
  function plain(value) {
    return value.toLocaleLowerCase("es").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }
  async function lookup(request) {
    const term = field.value.trim();
    const words = plain(term).split(/\s+/);
    const shortcuts = actions.filter(([name, detail]) => words.every(word => plain(name + " " + detail).includes(word)));
    const rows = shortcuts.map(([name, detail, run]) => option(name, detail, "Acción", run));
    let total = 0, failed = "";
    if (term) {
      try {
        const data = await api("search?q=" + encodeURIComponent(term));
        total = data.total;
        rows.push(...data.items.map(hit => option(hit.title, hit.detail, labels[hit.kind], () => openResult(hit))));
      } catch (error) { failed = error.message; }
    }
    if (request !== generation || !finder.open) return;
    results.replaceChildren(...rows);
    status.textContent = failed || (!term ? "Accesos rápidos" : !rows.length ? "Sin resultados. Prueba otro término." :
      (total > 35 ? "Primeros 35 resultados" : "Resultados") + (shortcuts.length ? " y accesos rápidos" : ""));
  }
  function schedule(immediate) {
    clearTimeout(timer);
    const request = ++generation;
    results.replaceChildren(); status.textContent = "Buscando…";
    if (immediate) lookup(request); else timer = setTimeout(() => lookup(request), 120);
  }
  function openFinder() {
    if (!S || $("#dialog").open) return;
    collapseMenu(); finder.showModal(); field.value = ""; field.focus(); schedule(true);
  }
  $("#open-search").onclick = openFinder;
  $("#finder-close").onclick = () => finder.close();
  finder.addEventListener("close", () => { ++generation; clearTimeout(timer); });
  field.addEventListener("input", () => schedule(false));
  finder.addEventListener("keydown", event => {
    const rows = [...results.querySelectorAll("button")];
    if (!rows.length) return;
    const index = rows.indexOf(document.activeElement);
    if (event.key === "Enter" && document.activeElement === field) {
      event.preventDefault(); rows[0].click();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      rows[(index < 0 ? (step > 0 ? 0 : rows.length - 1) : (index + step + rows.length) % rows.length)].focus();
    }
  });
  document.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k" && !$("#dialog").open) {
      event.preventDefault(); if (finder.open) field.focus(); else openFinder();
    }
  });
})();
