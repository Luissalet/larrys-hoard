"use strict";

(() => {
  const labels = {library: "Librería", consumer: "Consumidor"};
  const requests = new Set();

  function control(action, role, text) {
    return `<button type="button" class="secondary" data-delivery="${action}" data-role="${role}">${esc(text)}</button>`;
  }

  function step(row, release, shared) {
    const {role, repo, base, ticket, id, pr} = row;
    const state = pr ? `Primera PR #${pr.number} hacia ${pr.base}` : row.running ? "Ejecución en curso" :
      row.reason || (row.ready ? "Ticket verificado. Listo para empezar." : "Pendiente de preparar");
    const controls = [];
    if (pr && /^https?:\/\//i.test(pr.url || "")) controls.push(`<a href="${esc(pr.url)}" target="_blank" rel="noopener">Abrir PR #${esc(pr.number)}</a>`);
    if (id) controls.push(`<button type="button" class="secondary" data-card="${esc(id)}" data-goto="1">Abrir ficha</button>`);
    if (!shared && id && !pr) {
      if (!row.bound) {
        controls.push(control("bind", role, "Vincular ticket Jira"));
        if (!ticket) controls.push(control("create_ticket", role, "Crear ticket de esta ficha"));
      }
      if (row.ready) controls.push(control("start", role, "Iniciar hasta la primera PR"));
    }
    if (!shared && role === "library" && pr && !release) controls.push(control("publish", role, "Registrar versión publicada"));
    return `<article class="event"><strong>${esc(labels[role])} · ${esc(repo)}</strong>
      <p>${esc(ticket || "Sin ticket de trabajo")} · Base ${esc(base)}</p><p>${esc(state)}</p>
      <div class="actions">${controls.join(" ")}</div></article>`;
  }

  function form(parent, action, role, run) {
    const binding = action === "bind";
    const fields = binding ?
      '<label>Ticket de trabajo en Jira<input name="ticket" required maxlength="100" placeholder="EQUIPO-123" autocomplete="off"></label>' :
      '<label>Versión exacta publicada<input name="version" required maxlength="96" placeholder="1.4.2" autocomplete="off"></label><label>Referencia de publicación<input name="evidence" required minlength="4" maxlength="460" placeholder="URL o referencia del artefacto en el registro"></label>';
    show(binding ? `Vincular ticket del paso · ${labels[role]}` : "Confirmar la publicación", `<form id="delivery-form" class="form">
      <p>${binding ? "Indica el ticket propio de este repositorio. Larry's Hoard comprobará en Jira el ID, el estado y la persona asignada." :
        "Larry's Hoard comprobará en la forja la fusión de la PR revisada. Confirma en el registro de artefactos que esta versión ya está publicada para el consumidor."}</p>
      ${fields}<div class="actions"><button class="primary">${binding ? "Verificar ticket" : "Comprobar PR y guardar versión"}</button></div></form>`);
    const el = document.getElementById("delivery-form");
    el.querySelector("input").focus();
    el.onsubmit = async event => {
      event.preventDefault();
      const values = Object.fromEntries(new FormData(el));
      if (await run(parent, {action, role, ...values})) $("#dialog").close();
    };
  }

  async function run(cid, body) {
    if (requests.has(cid)) return false;
    requests.add(cid);
    try {
      await api(`cards/${encodeURIComponent(cid)}/delivery`, body);
      await refresh(true);
      return true;
    } catch (e) {
      ($("#dialog").open ? message : toast)(e.message);
      return false;
    } finally {
      requests.delete(cid);
    }
  }

  window.relevoDelivery = async (cid, container) => {
    try {
      const item = await api(`cards/${encodeURIComponent(cid)}/delivery`);
      if (!container.isConnected) return;
      const release = item.release;
      let markup = "";
      if (!item.prepared) {
        markup = item.ticket ? "<p>Prepara una ficha por repositorio. Cada paso llevará su propio ticket de Jira.</p>" :
          "<p>Añade primero el ticket del encargo a la ficha padre.</p>";
        if (!S.shared && item.ticket) markup += control("prepare", "", "Preparar dos fichas enlazadas");
      } else {
        markup = item.steps.map(row => step(row, release, S.shared)).join("");
        if (release) markup += `<p><strong>${esc(release.repo)} ${esc(release.version)}</strong>
          · Publicación declarada por ${esc(release.by)} · Fusión comprobada en PR #${esc(release.pr)} (${esc(release.merge_sha.slice(0, 10))})</p>
          <p class="sub">${esc(release.evidence)}</p>`;
      }
      container.innerHTML = markup;
      container.onclick = event => {
        const button = event.target.closest("[data-delivery]");
        if (!button || !container.contains(button)) return;
        const {delivery, role} = button.dataset;
        if (["bind", "publish"].includes(delivery)) form(cid, delivery, role, run);
        else run(cid, {action: delivery, role});
      };
    } catch (e) {
      container.textContent = e.message;
    }
  };
})();
