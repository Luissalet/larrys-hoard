"use strict";
(() => {
  const states = {
    branch: "Diff acumulado de la rama de trabajo frente a la base de la primera PR.",
    pending: "Decide qué cambios pasarán al commit.",
    approved: "Selección aplicada. La cadena continuará con los cambios conservados.",
    committed: "Esta selección ya tiene un commit.",
    discarded: "Propuesta descartada. La cadena está detenida.",
    diverged: "El commit tiene cambios que no figuraban en la aprobación. La cadena está detenida antes de publicar.",
    empty: "El motor todavía no ha entregado cambios para esta ficha en este puesto.",
    stale: "El worktree ha cambiado desde esta propuesta. Las decisiones están desactivadas para proteger la edición actual."
  };
  let cardId, current, layout="unified", focusFile="", generation=0;
  const node = (tag, text, cls) => {
    const n=document.createElement(tag);
    if (text!==undefined) n.textContent=text;
    if (cls) n.className=cls;
    return n;
  };
  function button(label, fn, cls="secondary") {
    const b=node("button",label,cls); b.type="button"; b.onclick=fn; return b;
  }
  function picks(target) {
    const out=node("div",undefined,"rv-actions");
    out.append(button("Conservar",()=>post("keep",target)),button("Descartar",()=>post("discard",target),"quiet"));
    return out;
  }
  function feedbackForm(target, label) {
    document.getElementById("rv-feedback")?.remove();
    const host = $("#dialogBody"), form = node("form", undefined, "rv-feedback");
    form.id = "rv-feedback";
    const caption = node("label", "Corrección para " + label);
    const text = node("textarea");
    text.required = true; text.maxLength = 1500; text.rows = 3; text.id = "rv-comment";
    caption.htmlFor = text.id;
    const sample = (S.me.engine || P.chain.engine) === "demo" &&
      current.files.some(file => ["tests/test_count.py", "tests/test_codes.py", "tests/test_batch.py"].includes(file.path)) ?
      "Trata también el lote vacío" : "";
    if (sample) text.placeholder = sample;
    const actions = node("div", undefined, "rv-actions");
    const send = node("button", "Enviar corrección", "primary"); send.type = "submit";
    actions.append(send, button("Cancelar", () => form.remove(), "quiet"));
    form.append(caption, text);
    if (sample) form.append(button("Usar petición de ejemplo", () => { text.value = sample; text.focus(); }, "quiet"));
    form.append(node("small", "El motor devolverá un nuevo diff. Se conservarán las decisiones sobre fragmentos idénticos."), actions);
    host.prepend(form);
    text.focus();
    form.onsubmit = async (event) => {
      event.preventDefault();
      if (!text.value.trim()) { text.focus(); return; }
      const request = ++generation, id = cardId;
      const revision = current.revision, head = current.head, comment = text.value.trim();
      const visible = () => request === generation && $("#dialog").open && $("#dialogTitle").textContent === "Revisar cambios";
      for (const control of host.querySelectorAll("button,textarea,select")) control.disabled = true;
      message("El motor está preparando la corrección…");
      try {
        const result = await api("cards/" + encodeURIComponent(id) + "/changes",
          {action:"request_changes", target, revision, head, comment});
        if (visible()) { current = result; draw(); message("Corrección recibida. Revisa los fragmentos pendientes."); }
        refresh(true);
      } catch (error) {
        if (!visible()) return;
        if (error.status === 409) {
          try { current = await api("cards/" + encodeURIComponent(id) + "/changes"); } catch { /* keep previous proposal */ }
        }
        if (!visible()) return;
        draw();
        if (current.revision === revision && current.status === "pending" && !current.readonly_reason) {
          feedbackForm(target, label);
          document.getElementById("rv-comment").value = comment;
        }
        message(error.message);
      }
    };
  }
  async function load(id,source="proposal") {
    const request=++generation;
    cardId=id; focusFile="";
    show("Revisar cambios","",true);
    try {
      const snapshot=await api("cards/"+encodeURIComponent(id)+"/changes?source="+source);
      if(request!==generation || !$("#dialog").open || $("#dialogTitle").textContent!=="Revisar cambios")return;
      current=snapshot; draw();
      if(current.running && current.status==="pending")setTimeout(()=>{
        if(request===generation && $("#dialog").open && $("#dialogTitle").textContent==="Revisar cambios")load(id,source);
      },900);
    }
    catch(e){$("#dialogBody").append(button("Volver a la propuesta",()=>load(id)));message(e.message);}
  }
  async function post(action,target) {
    ++generation;
    const controls=$("#dialogBody").querySelectorAll("button");
    for (const b of controls)b.disabled=true;
    const scroll=$("#dialog").scrollTop;
    try {
      current=await api("cards/"+encodeURIComponent(cardId)+"/changes",{action,target,revision:current.revision}); draw();
      $("#dialog").scrollTop=scroll;
      if(action==="apply")refresh(true);
    } catch(e) {
      const detail=e.message;
      if(e.status===409) {
        try { current=await api("cards/"+encodeURIComponent(cardId)+"/changes"); } catch { /* retain last visible version */ }
      }
      draw(); message(detail);
    }
  }
  function codeView(text) {
    const div=node("div",undefined,"rv-code"+(layout==="split"?" split":""));
    if(layout==="split"){
      const headings=node("div",undefined,"rv-pair rv-sides");
      headings.append(node("span","Antes"),node("span","Propuesta"));
      div.append(headings);
    }
    const rows=text.replace(/\n$/,"").split("\n");
    let old=0, next=0, left=[],right=[];
    const side=(entry)=>{
      const span=node("span",undefined,"rv-cell "+(entry?.cls||"rv-gap"));
      span.append(node("span",entry?.num??"","rv-num"),node("code",entry?.line??""));
      return span;
    };
    const flush=()=>{
      for(let i=0;i<Math.max(left.length,right.length);i++){
        const line=node("div",undefined,"rv-pair");line.append(side(left[i]),side(right[i]));div.append(line);
      }
      left=[];right=[];
    };
    for(const line of rows) {
      const h=/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
      if(h){flush();old=Number(h[1]);next=Number(h[2]);div.append(node("div",line,"rv-coordinates"));continue;}
      const minus=line.startsWith("-"),plus=line.startsWith("+"),normal=line.startsWith(" ");
      if(layout==="split"){
        if(minus){left.push({num:old++,line,cls:"rv-del"});continue;}
        if(plus){right.push({num:next++,line,cls:"rv-add"});continue;}
        flush();
        const p=node("div",undefined,"rv-pair");
        p.append(side({num:normal?old++:"",line}),side({num:normal?next++:"",line}));div.append(p);
      } else {
        const row=node("div",undefined,"rv-line "+(minus?"rv-del":plus?"rv-add":""));
        row.append(node("span",minus||normal?String(old++):"","rv-num"),node("span",plus||normal?String(next++):"","rv-num"),node("code",line));
        div.append(row);
      }
    }
    flush();return div;
  }
  function draw() {
    const host=$("#dialogBody");host.replaceChildren();message("");
    const switcher=node("div",undefined,"rv-toolbar");
    switcher.append(button("Propuesta del motor",()=>load(cardId)),button("Diff de rama",()=>load(cardId,"branch")));host.append(switcher);
    const active=current.status==="pending" && !current.running && !current.readonly_reason;
    host.append(node("p",current.readonly_reason || (current.status==="pending" && current.running?"El motor está terminando el turno. La revisión se habilitará en esta ventana.":states[current.status]||current.status)));
    if(!current.files.length){
      host.append(button("Actualizar",()=>load(cardId)));return;
    }
    const all=current.files.flatMap(f=>f.hunks);
    const remaining=all.filter(h=>!h.choice).length;
    const bar=node("div",undefined,"rv-toolbar");
    bar.append(node("span",current.files.length+" archivos · "+remaining+" fragmentos pendientes · "+current.head.slice(0,8),"mono"));
    if(active) {
      bar.append(button("Conservar todo",()=>post("keep","all")),button("Descartar todo",()=>post("discard","all"),"quiet"));
      bar.append(button("Pedir cambios", () => feedbackForm("all", "la propuesta")));
    }
    host.append(bar);
    const tools=node("div",undefined,"rv-toolbar");
    tools.append(button(layout==="split"?"Vista unificada":"Vista en paralelo",()=>{layout=layout==="split"?"unified":"split";draw();}));
    const fileSelect=node("select");fileSelect.setAttribute("aria-label","Archivo que se muestra");
    for(const [value,label] of [["","Todos los archivos"],...current.files.map(f=>[f.id,f.path])]){
      const opt=node("option",label);opt.value=value;fileSelect.append(opt);
    }
    fileSelect.value=focusFile;fileSelect.onchange=()=>{focusFile=fileSelect.value;draw();};tools.append(fileSelect);host.append(tools);
    for(const file of current.files.filter(f=>!focusFile||f.id===focusFile)){
      const section=node("section",undefined,"rv-file");
      const head=node("div",undefined,"rv-fhead");
      const desc={new:"Nuevo",deleted:"Eliminado",modified:"Modificado"}[file.kind];
      head.append(node("h3",file.path),node("small",desc+(file.binary?" · Binario":"")));
      if(active)head.append(picks(file.id), button("Comentar archivo", () => feedbackForm(file.id, file.path), "quiet"));
      section.append(head);
      for(const h of file.hunks){
        const summary=node("div",undefined,"rv-hhead");
        summary.append(node("b",current.status==="branch"?"En la rama":h.choice==="keep"?"Conservado":h.choice==="discard"?"Descartado":"Pendiente",h.choice?"rv-"+h.choice:"rv-pending"));
        if(active&&!file.whole)summary.append(picks(h.id), button("Comentar fragmento", () => feedbackForm(h.id, file.path + " · " + h.text.split("\n", 1)[0]), "quiet"));
        section.append(summary);
        if(h.text)section.append(codeView(h.text));
        else section.append(node("p",file.binary?"Archivo binario. La decisión se aplica al archivo completo.":"Cambio de metadatos del archivo."));
        if(h.truncated)section.append(node("p","Vista previa recortada a 80 000 caracteres. Abre el worktree para inspeccionar el fragmento completo."));
      }
      host.append(section);
    }
    if(active){
      const foot=node("div",undefined,"rv-footer");
      const count=all.filter(h=>h.choice==="keep").length;
      const apply=button(count?"Aplicar y continuar":"Aplicar selección",()=>post("apply"),"primary");
      apply.disabled=remaining>0;
      foot.append(node("span",count+" conservados · "+all.filter(h=>h.choice==="discard").length+" descartados"),apply);
      host.append(foot);
    }
  }
  document.addEventListener("click",event=>{
    const el=event.target.closest("[data-review-id]");
    if(el)load(el.dataset.reviewId);
  });
})();

