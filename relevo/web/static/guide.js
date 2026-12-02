"use strict";
// What the finder opens for a setting (the exact place where it is changed) and for documentation (a reader inside the app).
window.RelevoGuide = (() => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  async function until(find, tries = 40) {
    for (let i = 0; i < tries; i++) { const el = find(); if (el) return el; await wait(100); }
    return null;
  }
  function point(el) {
    if (!el) return;
    const group = el.closest("details"); if (group) group.open = true;
    el.scrollIntoView({block: "center"});
    el.classList.add("guide-here"); setTimeout(() => el.classList.remove("guide-here"), 2600);
    if (el.matches("input,select,textarea")) el.focus();
  }

  // Minimal Markdown → DOM. Everything is text nodes: nothing from a document is ever parsed as HTML.
  function inline(parent, text) {
    const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/);
    for (const p of parts) {
      if (!p) continue;
      let el;
      if (p.startsWith("`")) { el = document.createElement("code"); el.textContent = p.slice(1, -1); }
      else if (p.startsWith("**")) { el = document.createElement("b"); el.textContent = p.slice(2, -2); }
      else if (p.startsWith("[")) {
        const m = p.match(/\[([^\]]+)\]\(([^)]+)\)/);
        if (/^https?:\/\//.test(m[2])) { el = document.createElement("a"); el.href = m[2]; el.target = "_blank"; el.rel = "noopener"; el.textContent = m[1]; }
        else el = document.createTextNode(m[1]);
      } else el = document.createTextNode(p);
      parent.append(el);
    }
  }
  function markdown(text) {
    const box = document.createElement("div"); box.className = "guide-doc";
    const lines = text.split("\n"); let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (line.startsWith("```")) {
        const code = []; i++;
        while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
        i++; const pre = document.createElement("pre"); pre.textContent = code.join("\n"); box.append(pre); continue;
      }
      if (/^\s*\|/.test(line)) {
        const rows = [];
        while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++]);
        const table = document.createElement("table");
        rows.filter(r => !/^\s*\|[\s:|-]+\|\s*$/.test(r)).forEach((r, n) => {
          const tr = document.createElement("tr");
          r.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).forEach(c => { const td = document.createElement(n ? "td" : "th"); inline(td, c.trim().replace(/\\\|/g, "|")); tr.append(td); });
          table.append(tr);
        });
        box.append(table); continue;
      }
      const item = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)/);
      if (item) {
        const list = document.createElement(/^\s*\d+\./.test(line) ? "ol" : "ul");
        while (i < lines.length) {
          const m = lines[i].match(/^\s*(?:[-*]|\d+\.)\s+(.*)/); if (!m) break;
          const li = document.createElement("li"); inline(li, m[1]); list.append(li); i++;
        }
        box.append(list); continue;
      }
      const head = line.match(/^(#{1,6})\s+(.*)/);
      if (head) { const h = document.createElement("h4"); inline(h, head[2]); box.append(h); i++; continue; }
      if (!line.trim()) { i++; continue; }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^(```|\s*\||\s*(?:[-*]|\d+\.)\s|#{1,6}\s)/.test(lines[i])) para.push(lines[i++]);
      const p = document.createElement("p"); inline(p, para.join(" ")); box.append(p);
    }
    return box;
  }

  async function doc(id) {
    const d = await api("guide/doc?id=" + encodeURIComponent(id));
    show(d.doc + " · " + d.title, `<div class="guide-reader"><nav id="guideNav" aria-label="Secciones"></nav><div id="guideBody"></div></div>`, true);
    const nav = $("#guideNav");
    if (d.books) {
      const books = document.createElement("select");
      books.setAttribute("aria-label","Manual de Larry's Hoard");
      for (const book of d.books) books.add(new Option(book.label,book.file));
      books.value = d.file;
      books.onchange = () => doc(books.value).catch(e => toast(e.message));
      nav.append(books);
    }
    for (const s of d.siblings) {
      const b = document.createElement("button"); b.type = "button"; b.textContent = s.title;
      if (s.id === d.id) b.setAttribute("aria-current", "true");
      b.onclick = () => doc(s.id).catch(e => toast(e.message));
      nav.append(b);
    }
    $("#guideBody").append(markdown(d.markdown));
  }
  function openLinkedGuide() {
    if (location.hash.startsWith("#guia/")) {
      try { doc(decodeURIComponent(location.hash.slice(6))).catch(e => toast(e.message)); }
      catch (e) { toast("La dirección del manual no es válida."); }
    }
  }
  document.addEventListener("DOMContentLoaded",openLinkedGuide);
  window.addEventListener("hashchange",openLinkedGuide);
  async function docs() {
    const all = (await api("guide/docs")).items;
    if (!all.length) return toast("Este paquete no trae la documentación.");
    return doc(all[0].id);
  }
  async function profileKey(key) {
    const d = await api("guide/setting?key=" + encodeURIComponent(key));
    show(d.title, `<p class="sub">Clave del perfil del equipo: <code>${esc(d.key)}</code></p><div class="overline">VALOR ACTUAL</div><pre id="guideValue" class="guide-value"></pre><p class="sub">${d.file ? "Se cambia en el fichero del equipo: <code>" + esc(d.file) + "</code>. Vale para todos los puestos en cuanto se guarda." : "El equipo todavía no tiene perfil propio: se crea desde «Configurar puesto» y queda en la carpeta del equipo."}</p>`);
    $("#guideValue").textContent = d.value === undefined || d.value === null || d.value === "" ? "(sin definir)" : JSON.stringify(d.value, null, 2);
  }

  async function open(hit) {
    if (hit.kind === "doc") return doc(hit.id);
    const o = hit.open || {};
    if (o.where === "setup") return location.assign("/setup.html");
    if (o.where === "vulns") return document.querySelector('[data-action="vulns"]').click();
    if (o.where === "metrics") return document.querySelector('[data-action="metrics"]').click();
    if (o.where === "rules") return window.RelevoRules.open("team");
    if (o.where === "profile") return profileKey(o.key);
    if (o.where === "connect") {
      document.querySelector('[data-action="connect"]').click();
      if (o.section) point(await until(() => document.querySelector(`#dialog [data-section="${o.section}"]`), 150));
      return;
    }
    if (o.where === "station") {
      document.querySelector('[data-tool="station"]').click();
      if (o.field) point(await until(() => document.querySelector(`#stationForm [name="${o.field}"], #stationForm [name^="${o.field}"]`)));
    }
  }
  return {open, doc, docs, markdown};
})();
