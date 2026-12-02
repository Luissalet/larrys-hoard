"use strict";
// Team figures from the shared log. Plain bars, no library.
(() => {
  const hours = h => h === null || h === undefined ? "—" : h < 1 ? Math.round(h * 60) + " min" : h < 48 ? h.toLocaleString("es", {maximumFractionDigits: 1}) + " h" : (h / 24).toLocaleString("es", {maximumFractionDigits: 1}) + " días";
  const pct = v => v === null || v === undefined ? "—" : v + " %";
  const tile = (value, label, hint) => `<div class="metric"><b>${esc(value)}</b><span>${esc(label)}</span><small>${esc(hint)}</small></div>`;

  async function open(days = 30) {
    const m = await api("metrics?days=" + days);
    const top = Math.max(1, ...m.weeks.map(w => Math.max(w.opened, w.done)));
    const weeks = m.weeks.map(w => `<div class="week" title="Semana del ${esc(w.label)}: ${w.opened} abiertas, ${w.done} cerradas"><div class="bars"><i class="opened h${Math.round(10 * w.opened / top)}"></i><i class="done h${Math.round(10 * w.done / top)}"></i></div><span>${esc(w.label)}</span></div>`).join("");
    const people = m.people.map(p => `<tr><td>${esc(p.name)}</td><td>${p.stories}</td><td>${p.done}</td><td>${hours(p.lead_hours)}</td><td>${hours(p.to_pr_hours)}</td><td>${hours(p.review_hours)}</td><td>${p.fixes ?? "—"}</td></tr>`).join("");
    const waiting = m.waiting.map(w => `<li><button type="button" class="linkish" data-metric-card="${esc(w.id)}">${esc(w.ticket || "sin ticket")} · ${esc(w.title)}</button> <span class="sub">${esc(w.owner)} · ${hours(w.hours)} esperando en «${esc(w.station)}». ${esc(w.detail)}</span></li>`).join("");
    const failed = m.failed.map(([station, n]) => `<li>${esc(station)}: ${n}</li>`).join("");
    const flaky = (m.flaky || []).map(([cmd, n]) => `<li><code>${esc(cmd)}</code>: falló y pasó al repetirlo ${n} ${n === 1 ? "vez" : "veces"}</li>`).join("");
    show("Métricas del equipo", `<form id="metricsForm" class="metrics-range"><label>Periodo <select name="days">${[7, 30, 90, 365].map(d => `<option value="${d}" ${d === m.days ? "selected" : ""}>${d === 365 ? "Último año" : "Últimos " + d + " días"}</option>`).join("")}</select></label></form>
<div class="metrics">
${tile(m.team.done + " de " + m.team.stories, "Historias cerradas", "de las que han tenido actividad en el periodo")}
${tile(hours(m.team.lead_hours), "Tiempo de ciclo", "mediana desde que se abre la ficha hasta el cierre")}
${tile(hours(m.team.to_pr_hours), "Hasta la primera PR", "mediana desde que arranca la cadena")}
${tile(hours(m.team.review_hours), "Espera de revisión", "mediana desde la PR hasta la fusión")}
${tile(pct(m.first_pass), "Pasan a la primera", "historias con PR que no necesitaron vuelta de arreglo")}
${tile(pct(m.automation), "Papeleo con un botón", m.outside_writes.applied + " escrituras automáticas, " + m.outside_writes.by_hand + " a mano")}
${tile(m.engine_minutes + " min", "Trabajo del motor", "tiempo de las estaciones que ejecuta el modelo")}
${tile(m.human_minutes + " min", "Intervención anotada", "minutos que las personas han registrado en las fichas")}
</div>
<div class="overline gap">ABIERTAS Y CERRADAS POR SEMANA</div><div class="weeks">${weeks}</div><p class="sub"><i class="key opened"></i> abiertas <i class="key done"></i> cerradas</p>
<div class="overline gap">POR PERSONA</div><table class="metrics-table"><tr><th>Persona</th><th>Historias</th><th>Cerradas</th><th>Ciclo</th><th>Hasta PR</th><th>Revisión</th><th>Arreglos por historia</th></tr>${people || '<tr><td colspan="7">Sin actividad en el periodo.</td></tr>'}</table>
${waiting ? `<div class="overline gap">LO QUE MÁS TIEMPO LLEVA ESPERANDO</div><ul class="metrics-list">${waiting}</ul>` : ""}
${failed ? `<div class="overline gap">DÓNDE SE PARA LA CADENA</div><ul class="metrics-list">${failed}</ul>` : ""}
${flaky ? `<div class="overline gap">PRUEBAS INESTABLES</div><ul class="metrics-list">${flaky}</ul>` : ""}
<p class="sub gap">${esc(m.note)}</p>`, true);
  }

  document.addEventListener("click", ev => {
    if (ev.target.closest('[data-action="metrics"]')) { open().catch(e => toast(e.message)); return; }
    const c = ev.target.closest("[data-metric-card]");
    if (c) { selected = c.dataset.metricCard; view = "team"; tab = "Cadena"; $("#dialog").close(); render(); $("#detail")?.scrollIntoView({block: "nearest"}); }
  });
  document.addEventListener("change", ev => {
    if (ev.target.closest("#metricsForm")) open(Number(ev.target.value)).catch(e => toast(e.message));
  });
})();
