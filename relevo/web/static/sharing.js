"use strict";
(() => {
  const launch = document.getElementById("share-team");
  if (!launch) return;
  function copyField(field, confirmation) {
    field.select();
    if (!navigator.clipboard) { message("Pulsa Ctrl+C para copiar la invitación seleccionada."); return; }
    navigator.clipboard.writeText(field.value).then(() => message(confirmation),
        () => message("Pulsa Ctrl+C para copiar la invitación seleccionada."));
  }
  async function sharing() {
    try {
      const info = await api("sharing");
      const hosting = info.enabled
        ? `<h3>Invitar a consultar la mesa</h3><label class="field">Invitación de lectura<input id="share-read" readonly value="${esc(info.read_url)}"></label><div class="actions"><button class="secondary" id="share-read-copy">Copiar enlace de lectura</button></div>
          <h3>Autorizar otro puesto</h3><p>Un puesto vinculado puede leer y escribir eventos del equipo con el nombre que configure localmente. Comparte esta invitación sólo con puestos de confianza.</p><button class="secondary" id="share-reveal">Mostrar invitación de sincronización</button>
          <div id="share-credential" hidden><label class="field">Invitación de sincronización<input id="share-sync" readonly></label><button class="secondary" id="share-sync-copy">Copiar para otro puesto</button></div>`
        : '<p>Para invitar a consultar tu mesa, abre <b>Compartir en red.cmd</b> en el ordenador anfitrión.</p>';
      show("Compartir equipo", hosting + `<h3>Vincular este puesto</h3><p>Abre tu propio Larry's Hoard con tu nombre y el perfil del equipo. Pega aquí la invitación de sincronización del anfitrión.</p>
        ${info.peer ? `<p>Conectado a <b>${esc(info.peer)}</b></p><button class="secondary" id="share-disconnect">Desvincular este puesto</button>` : ""}
        <form id="peer-form"><label class="field">Invitación del anfitrión<input id="peer-invite" type="password" required autocomplete="off" spellcheck="false" placeholder="http://…/#sync=…"></label>
        <div class="actions"><button class="primary" type="submit">Vincular puesto</button></div></form>`);
      const get = id => document.getElementById(id);
      if (info.enabled) {
        get("share-read-copy").onclick = () => copyField(get("share-read"),"Invitación de lectura copiada.");
        get("share-reveal").onclick = async () => {
          try {
            const response = await api("sharing/sync-invite",{});
            get("share-sync").value = response.invitation;
            get("share-credential").hidden = false;
            get("share-reveal").hidden = true;
          } catch (e) { message(e.message); }
        };
        get("share-sync-copy").onclick = () => copyField(get("share-sync"),"Invitación de sincronización copiada.");
      }
      get("peer-form").onsubmit = async e => {
        e.preventDefault();
        const form=e.currentTarget, button=form.querySelector("button");
        button.disabled=true;
        try {
          await api("sharing/connect",{invitation:get("peer-invite").value.trim()});
          await sharing();message("Puesto vinculado. Los eventos se sincronizan en segundo plano.");
        } catch (err) { message(err.message); }
        finally {button.disabled=false;}
      };
      if (info.peer) get("share-disconnect").onclick=async () => {
        try {await api("sharing/disconnect",{}); await sharing(); message("Puesto desvinculado.");}
        catch (err) {message(err.message);}
      };
    } catch(e) {toast(e.message);}
  }
  launch.onclick = sharing;
})();
