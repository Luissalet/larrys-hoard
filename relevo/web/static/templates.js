"use strict";
(() => {
  const byId = id => document.getElementById(id);
  const form = byId("editor"), picker = byId("choose");
  const field = name => form.elements.namedItem(name);
  const labels = {title:"Título", details:"Descripción", owner:"Responsable", ticket:"Ticket",
    assigned_on:"Fecha de asignación", repo:"Repositorio", component:"Componente"};
  const required = ["title", "owner", "ticket"];
  const empty = {label:"", base:"main", prefix:"", integrations:[],
    components:[{name:"", promotion:["main"], merge_first:""}],
    planning:{sheet:"", header_row:1, columns:{}}};
  let state, selected, dirty = false, busy = false;

  function input(parent, title, name, value, mandatory) {
    const label = document.createElement("label");
    label.textContent = title;
    const el = document.createElement("input");
    el.name = name;
    el.required = Boolean(mandatory);
    el.value = value || "";
    label.append(el);
    parent.append(label);
    return el;
  }
  function component(item) {
    const row = document.createElement("fieldset");
    const legend = document.createElement("legend");
    legend.textContent = "Componente";
    row.append(legend);
    input(row, "Nombre del componente", "componentName", item.name, true);
    input(row, "Destinos de las PR, separados por comas", "promotion", item.promotion.join(", "), true);
    input(row, "Rama que se incorpora antes de la primera PR (opcional)", "merge", item.merge_first);
    const remove = document.createElement("button");
    remove.textContent = "Quitar componente";
    remove.type = "button";
    remove.onclick = () => { row.remove(); edited(); };
    row.append(remove); byId("components").append(row);
  }
  function render(key) {
    selected = state.items.find(t => t.id === key);
    const t = selected || empty;
    picker.replaceChildren(new Option("Nueva plantilla", ""));
    state.items.forEach(item => picker.add(new Option(item.label, item.id)));
    picker.value = selected?.id || "";
    for (const k of ["label", "base", "prefix"]) field(k).value = t[k];
    field("integrations").value = t.integrations.join(", ");
    field("sheet").value = t.planning.sheet;
    field("header").value = t.planning.header_row;
    byId("components").replaceChildren();
    t.components.forEach(component);
    byId("columns").replaceChildren();
    for (const [k, label] of Object.entries(labels))
      input(byId("columns"), label, "col-" + k, t.planning.columns[k], required.includes(k));
    const active = state.items.find(item => item.id === state.active);
    byId("active").textContent = active ? "Plantilla en uso: " + active.label : "Este puesto usa el perfil del equipo.";
    byId("use").hidden = !selected || state.active === key;
    byId("reset").hidden = !active;
    byId("use").disabled = false;
    dirty = false;
    form.hidden = false;
  }
  const split = text => text.split(",").map(s => s.trim()).filter(Boolean);
  function payload() {
    return {label:field("label").value, base:field("base").value, prefix:field("prefix").value,
      integrations:split(field("integrations").value),
      components:Array.from(byId("components").children, row => ({
        name:row.querySelector('[name="componentName"]').value,
        promotion:split(row.querySelector('[name="promotion"]').value),
        merge_first:row.querySelector('[name="merge"]').value})),
      planning:{sheet:field("sheet").value, header_row:Number(field("header").value),
        columns:Object.fromEntries(Object.keys(labels).map(k => [k,field("col-" + k).value]))}};
  }
  async function request(body) {
    const opts = {cache:"no-store"};
    if (body) Object.assign(opts, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
    const res = await fetch("/api/templates", opts), data = await res.json();
    if (!res.ok) throw Error(data.error || "No se pudo acceder a las plantillas.");
    return data;
  }
  function edited() { dirty = true; byId("use").disabled = true; }
  async function submit(action, reset = false) {
    if (busy) return;
    if (reset && dirty && !window.confirm("¿Descartar los cambios pendientes y volver al perfil del equipo?")) return;
    const previous = selected?.id || "";
    if (action === "save" && !byId("components").children.length) {
      byId("feedback").textContent = "Añade un componente."; return;
    }
    busy = true; form.inert = true; picker.disabled = true;
    try {
      state = await request({action, id:reset ? "" : previous, rev:reset ? 0 : selected?.rev || 0,
        ...(action === "save" ? {template:payload()} : {})});
      render(state.id || previous);
      byId("feedback").textContent = action === "save" ? "Plantilla guardada en este puesto." :
        reset ? "Perfil del equipo restaurado." : "Plantilla aplicada en este puesto.";
    } catch (e) { byId("feedback").textContent = e.message; }
    finally { busy = false; form.inert = false; picker.disabled = false; }
  }
  picker.onchange = () => {
    if (dirty && !window.confirm("¿Descartar los cambios pendientes?")) { picker.value = selected?.id || ""; return; }
    byId("feedback").textContent = ""; render(picker.value);
  };
  form.addEventListener("input", edited);
  form.onsubmit = e => { e.preventDefault(); submit("save"); };
  byId("add").onclick = () => { component(empty.components[0]); edited(); };
  byId("use").onclick = () => submit("activate");
  byId("reset").onclick = () => submit("activate", true);
  request().then(data => { state = data; render(state.active); }).catch(e => { byId("feedback").textContent = e.message; });
})();
