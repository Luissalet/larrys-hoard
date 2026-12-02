"use strict";
(() => {
  const labels={instructions:"Instrucciones para el motor",max_fix:"Intentos de corrección",
    approvals:"Aprobaciones necesarias para fusionar",pause_push:"Parar antes de subir la rama",
    pause_merge:"Parar antes de fusionar",review:"Pedir revisión del diff al modelo",merge_freeze:"Congelación de fusiones"};
  const booleanKeys=["pause_push","pause_merge","review"];
  let data,scope,local,resolveIds=[],saving=false;
  function el(tag,text,cls){
    const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;
  }
  function button(name,fn,cls="secondary"){
    const b=el("button",name,cls);b.type="button";b.onclick=fn;return b;
  }
  function item(){return data.scopes.find(s=>s.id===scope);}
  function windowText(v) {
    if (!v || !v.start || !v.end) return "Faltan el inicio o el fin";
    if (!Number.isFinite(Date.parse(v.start)) || !Number.isFinite(Date.parse(v.end))) return "Verifica las fechas de la ventana";
    const fmt = new Intl.DateTimeFormat("es-ES",{dateStyle:"short",timeStyle:"long"});
    return fmt.format(new Date(v.start)) + " – " + fmt.format(new Date(v.end));
  }
  function display(v){return v && typeof v==="object" ? windowText(v) : v===null?"Heredar":v===true?"Sí":v===false?"No":String(v|| (v===0?"0":"Sin instrucciones"));}
  const changed = (a,b) => JSON.stringify(a) !== JSON.stringify(b);
  function selectOption(select,value,label){
    const opt=el("option",label);opt.value=value;select.append(opt);
  }
  function dirty(){const base=item().values;return Object.keys(labels).some(k=>changed(base[k],local[k]))||resolveIds.length>0;}
  function effective(base,values){
    const out={...base};
    Object.entries(values).forEach(([k,v])=>{
      if(k==="instructions") out[k]=[base[k],v].filter(Boolean).join("\n\n");
      else if(k==="merge_freeze") out[k]=[...(base[k]||[]), ...(v ? [v] : [])];
      else if(v!==null) out[k]=v;
    });
    return out;
  }
  function start(id){
    scope=data.scopes.some(s=>s.id===id)?id:"team";
    local={...item().values};resolveIds=[];draw();
  }
  async function open(id="team"){
    try {data=await api("rules");show("Reglas del equipo","",true);start(id);}
    catch(e){toast(e.message);}
  }
  function preview(target){
    const effectiveValues=effective(item().inherited,local);
    target.replaceChildren(el("h3","Próximo turno del motor"));
    const text=el("pre",effectiveValues.instructions||"Se aplicarán las instrucciones del perfil del componente.","rule-text");
    const count=Object.entries(effectiveValues).filter(([k])=>k!=="instructions" && k!=="merge_freeze").map(([k,v])=>labels[k]+" · "+display(v));
    target.append(text,el("p",count.join("  /  "),"sub"));
    for(const window of effectiveValues.merge_freeze) target.append(el("p","Congelación · "+windowText(window),"sub"));
  }
  function freezeFields(peek){
    const field=el("fieldset",undefined,"rule-freeze");
    field.append(el("legend",labels.merge_freeze));
    const zone=Intl.DateTimeFormat().resolvedOptions().timeZone;
    field.append(el("p","Larry's Hoard espera para fusionar durante esta ventana. Introduce las horas en UTC. La vista previa usa la zona de tu puesto ("+zone+"). Las ventanas de equipo y repositorio se suman.","sub"));
    const grid=el("div",undefined,"rule-grid");
    const inputs={};
    for(const [key,title] of [["start","Inicio (UTC)"],["end","Fin (UTC)"]]){
      const label=el("label",title), input=el("input");
      input.type="datetime-local";input.step="any";input.name="freeze_"+key;
      input.value=(local.merge_freeze?.[key] || "").replace(/Z$/,"");
      inputs[key]=input;label.append(input);grid.append(label);
    }
    field.append(grid);
    const clear=button("Quitar ventana de este ámbito",()=>{
      inputs.start.value=inputs.end.value=""; readWindow();
    },"quiet");
    function readWindow(){
      const start=inputs.start.value, end=inputs.end.value;
      inputs.start.required=!!end; inputs.end.required=!!start;
      const utc=value=>value ? value + (value.length===16 ? ":00Z" : "Z") : "";
      local.merge_freeze=start||end ? {start:utc(start),end:utc(end)} : null;
      inputs.end.setCustomValidity(start && end && Date.parse(utc(start)) >= Date.parse(utc(end)) ? "El fin debe ser posterior al inicio." : "");
      clear.disabled=!local.merge_freeze;preview(peek);
    }
    clear.disabled=!local.merge_freeze;field.append(clear);
    inputs.start.oninput=inputs.end.oninput=readWindow;
    return field;
  }
  function draw(){
    const host=$("#dialogBody");host.replaceChildren();message("");
    const current=item();
    const group=el("div",undefined,"rule-scope"),label=el("label","Ámbito");
    const select=el("select");select.setAttribute("aria-label","Ámbito de las reglas");
    for(const s of data.scopes) selectOption(select,s.id,s.label);
    select.value=scope;
    select.onchange=()=>{
      if(dirty()&&!window.confirm("¿Descartar este borrador al cambiar de ámbito?")){select.value=scope;return;}
      start(select.value);
    };
    label.append(select);group.append(label);
    const meta=current.author?"Última edición · "+current.author+" · "+new Date(current.time*1000).toLocaleString():"Se aplican los valores heredados";
    group.append(el("span",meta,"sub"));host.append(group);
    const form=el("form",undefined,"rule-form");
    const textLabel=el("label",labels.instructions);
    const input=el("textarea");input.rows=5;input.maxLength=4000;input.value=local.instructions;
    input.name="instructions";input.placeholder="Ejemplo: cubre en las pruebas los importes negativos y el redondeo.";
    textLabel.append(input);form.append(textLabel);
    const peek=el("section",undefined,"rule-preview");
    input.oninput=()=>{local.instructions=input.value;preview(peek);};
    const grid=el("div",undefined,"rule-grid");
    for(const k of Object.keys(labels).filter(k=>k!=="instructions" && k!=="merge_freeze")){
      const field=el("label",labels[k]);const control=el("select");control.name=k;
      selectOption(control,"","Heredar · "+display(current.inherited[k]));
      if(booleanKeys.includes(k)){selectOption(control,"true","Sí");selectOption(control,"false","No");}
      else {const max=k==="max_fix"?10:20;for(let n=0;n<=max;n++)selectOption(control,String(n),String(n));}
      control.value=local[k]===null?"":String(local[k]);
      control.onchange=()=>{local[k]=control.value===""?null:(booleanKeys.includes(k)?control.value==="true":Number(control.value));preview(peek);};
      field.append(control);grid.append(field);
    }
    form.append(grid,freezeFields(peek));
    const actions=el("div",undefined,"actions"),save=el("button","Guardar reglas","primary");
    save.type="submit";actions.append(save);form.append(actions);
    form.onsubmit=async(e)=>{
      e.preventDefault();if(saving)return;saving=true;save.disabled=true;select.disabled=true;
      const savedScope=scope;
      const draft={...local},base={...current.values};
      try {
        data=await api("rules",{scope,revision:current.revision,values:draft,resolve:resolveIds});
        start(savedScope);message("Reglas guardadas para el equipo.");
      } catch(error){
        if(error.status===409&&error.data?.current){
          data=error.data.current;
          const fresh=item();local={...fresh.values};resolveIds=[];
          for(const k of Object.keys(labels))if(changed(draft[k],base[k]))local[k]=draft[k];
          draw();
          const compare=el("div",undefined,"rule-conflict");
          compare.append(el("h3","Otra persona ha editado estas reglas"));
          for(const k of Object.keys(labels).filter(k=>changed(fresh.values[k],base[k]))){
            compare.append(el("p",labels[k]+" · Equipo: "+display(fresh.values[k])+" · Borrador: "+display(local[k])));
          }
          compare.append(button("Usar versión del equipo",()=>start(scope)));
          $("#dialogBody").prepend(compare);
          message("Tu borrador sigue en el formulario. Revísalo antes de guardar.");
        } else message(error.message);
      } finally {saving=false;save.disabled=false;select.disabled=false;}
    };
    host.append(form);
    for(const change of current.conflicts){
      if(resolveIds.includes(change.id))continue;
      const box=el("section",undefined,"rule-conflict");
      box.append(el("h3","Propuesta concurrente de "+change.author));
      for(const [k,v] of Object.entries(change.changes))box.append(el("p",labels[k]+" · "+display(v)));
      box.append(button("Incorporar propuesta al borrador",()=>{Object.assign(local,change.changes);resolveIds.push(change.id);draw();}),
        button("Conservar versión vigente",()=>{resolveIds.push(change.id);draw();},"quiet"));
      host.append(box);
    }
    preview(peek);host.append(peek);
  }
  window.RelevoRules={open};
  document.addEventListener("click",e=>{const b=e.target.closest("[data-open-rules]");if(b)open(b.dataset.openRules||"team");});
})();

