"use strict";
(() => {
  const fragment = new URLSearchParams(location.hash.slice(1));
  const supplied = fragment.get("join");
  if (location.hash) history.replaceState(null,"",location.pathname);
  if (supplied) sessionStorage.setItem("relevo.reader",supplied);
  const key = sessionStorage.getItem("relevo.reader");
  const cards = document.getElementById("cards"), status = document.getElementById("status");
  const search = document.getElementById("search");
  let records = [], stamp = "";
  function draw() {
    cards.replaceChildren();
    const q = search.value.trim().toLocaleLowerCase("es");
    const list = records.filter(row => [row.status,...Object.values(row.record)].join(" ").toLocaleLowerCase("es").includes(q));
    status.textContent = list.length === 1 ? "1 historia" : list.length + " historias";
    for (const row of list) {
      const article = document.createElement("article"), r=row.record;
      const title=document.createElement("h2"), owner=document.createElement("p"), detail=document.createElement("p");
      title.textContent=[r.ticket,r.title].filter(Boolean).join(" · ");
      owner.textContent=[r.owner,row.status,r.repo,r.component].filter(Boolean).join(" · ");
      detail.textContent=[r.branch && "Rama " + r.branch,r.base && "Base " + r.base,r.pr].filter(Boolean).join(" · ");
      article.append(title,owner); if(detail.textContent)article.append(detail); cards.append(article);
    }
  }
  let loading = false;
  async function refresh() {
    if (!key) {status.textContent="Abre la invitación de lectura completa que te ha compartido el anfitrión."; return;}
    if (loading) return;
    loading=true;
    try {
      const res=await fetch("/api/state?stamp="+encodeURIComponent(stamp),{headers:{"X-Relevo-Key":key},cache:"no-store"});
      if (!res.ok) throw Error(res.status===401 ? "La invitación de lectura ha caducado. Pide una nueva al anfitrión." : "No se pudo consultar la mesa.");
      const data=await res.json();
      if(!data.unchanged){records=data.cards;stamp=data.stamp;document.getElementById("team").textContent=data.team;draw();}
    } catch (e) {status.textContent=e.message;}
    finally {loading=false;}
  }
  search.addEventListener("input",draw);
  refresh(); if(key)setInterval(refresh,5000);
})();
