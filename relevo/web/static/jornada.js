"use strict";

(() => {
  const form = document.getElementById("jornada-form");
  const results = document.getElementById("jornada-results");
  const scope = document.getElementById("jornada-scope");
  function renderScope() {
    const teamQueue = Boolean(P?.jira?.daily_jql);
    document.getElementById("jornada-scope-info").textContent = scope.value === "daily" && teamQueue
      ? "Esta cola incluye las historias seleccionadas por la consulta diaria del equipo en Jira, aunque se asignaran antes, y las filas de planning asignadas hoy."
      : "Se incluyen asignaciones de hoy verificadas en Jira o con fecha de hoy en el planning o su exportación. Los encargos sin esa evidencia quedan fuera.";
  }
  scope.addEventListener("change", renderScope);
  form.addEventListener("input", () => results.replaceChildren());
  window.renderJornadaScope = renderScope;
  renderScope();
  const labels = {plan: "Desglose para revisión", ready: "Preparada", omitted: "Pendiente de aclarar", existing: "Ya encargada", started: "Enviada a la cadena"};
  async function send(command, preview = false, selectedKeys = null, selectedScope = scope.value) {
    for (const control of form.elements) control.disabled = true;
    results.textContent = "Consultando las asignaciones…";
    try {
      let response;
      if (selectedKeys) {
        response = {...await api("jornada/selection", {command, scope: selectedScope, selected: selectedKeys}), intent: "turno"};
      } else if (preview) {
        response = {...await api("jornada", {command: "Vista previa: " + command, scope: selectedScope}), intent: "turno"};
      } else {
        response = await api("say", {text: command, scope: selectedScope});
      }
      if (response.intent !== "turno") { results.textContent = response.reply; return; }
      results.replaceChildren();
      const summary = document.createElement("p");
      summary.textContent = (response.mode === "preview" ? "Consulta" : "Trabajo hasta la primera PR") +
        " · " + response.owner + " · " + response.items.length + (selectedKeys ? " seleccionadas" : " asignaciones del día") + " · " + response.date + ". " + response.excluded + " fuera del alcance.";
      results.append(summary);
      const filters = response.filters || {};
      if (filters.component || filters.assigned_by) {
        const chosen = document.createElement("p");
        chosen.textContent = [filters.component && "Componente: " + filters.component,
                              filters.assigned_by && "Asignada por: " + filters.assigned_by].filter(Boolean).join(" · ");
        results.append(chosen);
      }
      for (const warning of response.warnings) {
        const line = document.createElement("p");
        line.textContent = warning;
        results.append(line);
      }
      const chosenKeys = new Set();
      const launch = document.createElement("button");
      const updateLaunch = () => {
        launch.textContent = chosenKeys.size ? "Iniciar selección (" + chosenKeys.size + ")" : "Iniciar selección";
        launch.disabled = !chosenKeys.size;
      };
      for (const item of response.items) {
        const row = document.createElement("div");
        row.className = "row-result";
        const title = document.createElement("b");
        title.textContent = [item.ticket, item.title].filter(Boolean).join(" · ");
        const detail = document.createElement("small");
        detail.textContent = [labels[item.status], item.reason, ...item.sources, ...(item.evidence || [])].join(" · ");
        if (response.mode === "preview" && item.selection_key) {
          const label = document.createElement("label"), check = document.createElement("input");
          check.type = "checkbox";
          check.addEventListener("change", () => {
            if (check.checked) chosenKeys.add(item.selection_key);
            else chosenKeys.delete(item.selection_key);
            updateLaunch();
          });
          label.append(check, " ", title);
          row.append(label);
        } else {
          row.append(title);
        }
        row.append(detail);
        if (item.route?.repo) {
          const target = document.createElement("small");
          target.textContent = item.route.repo + " · " + item.route.component + " · Primera PR a " + item.first_pr_base;
          row.append(target);
        }
        if (item.plan) {
          const steps = document.createElement("ol");
          for (const step of item.plan.steps) {
            const line = document.createElement("li");
            line.textContent = step.repo + " · " + step.component + " · PR hacia " + step.first_pr_base +
              (step.depends_on ? " · Depende de " + step.depends_on : "") + ". " + step.check;
            steps.append(line);
          }
          const sources = document.createElement("small");
          sources.textContent = "Origen del desglose: " + item.plan.sources.join(" · ");
          row.append(steps, sources);
        }
        if (item.card) {
          const open = document.createElement("button");
          open.type = "button";
          open.className = "secondary";
          open.textContent = "Ver ficha";
          open.onclick = async () => { await refresh(true); view = "team"; bucket = ""; ownerF = ""; query = ""; selected = item.card; tab = "Cadena"; render(); };
          row.append(open);
        }
        results.append(row);
      }
      if (response.mode === "preview" && response.items.some(item => item.selection_key)) {
        launch.type = "button";
        launch.className = "primary";
        launch.onclick = () => send(command, false, [...chosenKeys], selectedScope);
        updateLaunch();
        results.append(launch);
      }
      if (response.filtered_items?.length) {
        const other = document.createElement("details"), label = document.createElement("summary");
        label.textContent = "Fuera de los filtros (" + response.filtered_items.length + ")"; other.append(label);
        for (const item of response.filtered_items) {
          const line = document.createElement("p");
          line.textContent = [item.ticket,item.title,item.reason].filter(Boolean).join(" · "); other.append(line);
        }
        results.append(other);
      }
      if (response.mode === "execute") await refresh(true);
    } catch (error) {
      results.textContent = error.message;
      if (selectedKeys && error.status === 409) {
        const retry = document.createElement("button");
        retry.type = "button"; retry.className = "secondary"; retry.textContent = "Actualizar consulta";
        retry.onclick = () => send(command, true, null, selectedScope);
        results.append(" ", retry);
      }
    }
    finally { for (const control of form.elements) control.disabled = false; }
  }
  form.addEventListener("submit", event => { event.preventDefault(); send(document.getElementById("jornada-command").value); });
  document.getElementById("jornada-preview").addEventListener("click", () => send(document.getElementById("jornada-command").value.trim() || "Consulta mi jornada", true));
})();
