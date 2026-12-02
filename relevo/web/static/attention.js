"use strict";
(() => {
  let scope = "mine";
  const actions = {diff:"Revisar diff", recovery:"Ver recuperación", transfer:"Ver traslado",
    delivery:"Abrir entrega", merges:"Comprobar aprobaciones", analysis:"Abrir análisis", card:"Abrir ficha"};

  function mount(host, items) {
    const mine = items.filter(row => row.mine);
    const list = scope === "mine" ? mine : items;
    const controls = [["mine", "Mi puesto", mine.length], ["team", "Todo el equipo", items.length]]
      .map(([key, label, count]) => `<button type="button" data-attention-scope="${key}" aria-pressed="${scope === key}">${label} <span>${count}</span></button>`).join("");
    const rows = list.map(row => `<li class="attention-row">
      <div class="attention-summary"><div class="attention-meta"><strong>${esc(row.kind)}</strong><span>${esc(row.who)}</span></div>
      <h2>${esc(row.title)}</h2><p>${esc(row.reason)}</p><small>${[row.ticket, row.repo].filter(Boolean).map(esc).join(" · ")}</small></div>
      <button class="secondary" type="button" data-attention-open="${esc(row.id)}">${actions[row.action]}</button></li>`).join("");
    host.innerHTML = `<section class="panel attention-list"><div class="attention-scopes" role="group" aria-label="Alcance de la bandeja">${controls}</div>
      ${rows ? `<ul>${rows}</ul>` : `<p class="attention-empty">${scope === "mine" ? "Tu puesto no tiene decisiones pendientes." : "El equipo no tiene decisiones pendientes."}</p>`}
      </section>`;
  }

  document.addEventListener("click", event => {
    const el = event.target.closest("[data-attention-scope], [data-attention-open]");
    if (!el || !S || S.shared || view !== "attention") return;
    if (el.dataset.attentionScope) {
      scope = el.dataset.attentionScope;
      render();
      document.querySelector(`[data-attention-scope="${scope}"]`).focus();
      return;
    }
    const row = S.attention.find(item => item.id === el.dataset.attentionOpen);
    if (!row) return;
    if (row.action === "merges") {
      document.querySelector('[data-nav="merges"]').click();
      return;
    }
    view = "team"; selected = row.target; bucket = ownerF = query = "";
    tab = row.action === "analysis" ? "Análisis" : "Cadena";
    history.pushState(null, "", "#story/" + encodeURIComponent(selected));
    render();
    const detail = document.querySelector("#detail");
    if (row.action === "diff") detail?.querySelector("[data-review-id]")?.click();
    else {
      const control = row.action === "transfer" ? '[data-operation="accept"]' :
        row.action === "recovery" ? '[data-operation="resume"],[data-operation="take"]' :
        row.action === "delivery" ? "[data-delivery-panel]" : "h2";
      const target = detail?.querySelector(control) || detail;
      if (target) { if (target.tabIndex < 0) target.tabIndex = -1; target.focus(); }
    }
  });
  window.RelevoAttention = {mount};
})();
