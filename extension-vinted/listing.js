// No background requests while browsing. Fetch only on an explicit click.
(() => {
  let current = "", host;
  const euros = new Intl.NumberFormat("fr-FR", {style:"currency",currency:"EUR"});
  const money = n => euros.format(n);
  function mount() {
    const id = location.pathname.match(/^\/items\/([1-9]\d{0,17})(?:[-/]|$)/)?.[1] || "";
    if (id === current && (!id || host?.isConnected)) return;
    current = id;
    host?.remove();
    if (!id) return;
    const node = host = document.createElement("div");
    const root = node.attachShadow({mode:"closed"});
    root.innerHTML = `<style>
      :host{all:initial;position:fixed;right:16px;bottom:18px;z-index:2147483600;font:14px/1.45 Inter,system-ui,sans-serif;color:#182132}
      button,a{font:inherit;font-weight:600;cursor:pointer;border:none;border-radius:9px;padding:10px 14px;background:#4e46a3;color:white;text-decoration:none}
      button:hover,a:hover{background:#3d3584}
      section{background:white;border:1px solid #e1e5eb;border-radius:14px;box-shadow:0 6px 24px #1821321c;width:min(316px,calc(100vw - 32px));box-sizing:border-box;padding:16px;max-height:70vh;overflow:auto;overflow-wrap:anywhere}
      header{display:flex;align-items:center;justify-content:space-between;color:#4e46a3}
      header button{background:#eeecfa;color:#4e46a3;padding:4px 10px}
      header button:hover{color:white}
      p{margin:10px 0;color:#536078}strong{display:block;font-size:18px;margin-top:8px}
      a{display:block;text-align:center;margin-top:12px}summary{cursor:pointer;color:#4e46a3}
      small{display:block;margin:7px 0;color:#536078}
    </style><button id="open">Vinted Tracker</button><section hidden>
    <header><b>Vinted Tracker</b><button aria-label="Fermer">×</button></header>
    <div role="status"></div></section>`;
    document.body.append(node);
    const open=root.querySelector("#open"),panel=root.querySelector("section"),out=root.querySelector("[role=status]");
    const close=root.querySelector("header button");
    close.onclick=()=>{panel.hidden=true;open.hidden=false;open.focus()};
    root.addEventListener("keydown",ev=>{if(ev.key==="Escape")close.click()});
    const add=(tag,text,parent=out)=>{
      const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;
    };
    open.onclick=async()=>{
      if(open.disabled)return;
      open.disabled=true;open.hidden=true;panel.hidden=false;close.focus();
      out.textContent="Recherche de ventes comparables…";
      try {
        const data=await chrome.runtime.sendMessage({type:"listing",id});
        if(!node.isConnected)return;
        if(!data || data.unavailable)throw Error();
        out.replaceChildren();
        const a=data.advice;
        if(data.status && data.status!=="active")add("p","Cette annonce n’était plus active au dernier relevé.");
        if(data.warning){
          add("strong","Catégorie à vérifier");
          add("p",data.warning+". Estimation suspendue. Vérifie la photo avant de faire une offre.");
        } else if(a?.gain!=null){
          add("strong","Revente estimée "+money(a.resale));
          add("p","Marge brute "+money(a.gain)+" · "+a.roi+" %");
          add("strong",a.cap>0?"Offre max. "+money(a.cap):"Objectif non atteint");
          add("small","Scénario prudent · revente à "+money(a.floor)+" → marge brute "+money(a.downside)+".");
          add("small","Prix au dernier relevé "+money(data.price)+". Protection incluse, livraison "+(a.shipping?money(a.shipping):"non déduite")+", hors boost. Vérifie le prix actuel.");
          add("small","Suivi "+a.quality+" · plafond basé sur le quart inférieur des prix et ton coefficient.");
        } else add("p",data.title?"Estimation indisponible. Il faut un prix en euros et au moins trois ventes comparables.":"Annonce absente du suivi local. Aucune estimation disponible.");
        if(data.examples?.length){
          const details=add("details","");
          add("summary",data.count+" ventes comparables",details);
          add("small","Derniers prix affichés avant vente, jusqu’à cinq exemples.",details);
          for(const s of data.examples)add("p",[s.title,s.size,s.condition,s.sold_at?.slice(0,10),money(s.price)].filter(Boolean).join(" · "),details);
        }
        const draft=new URLSearchParams({stock:"1",name:(data.title||document.querySelector("h1")?.textContent?.trim()||"Article Vinted "+id).slice(0,200),
          brand:data.brand||"",category:data.category||"",note:"https://www.vinted.fr/items/"+id});
        const link=add("a","Préparer l’ajout au stock");
        link.href="http://localhost:8765/dashboard?tab=stock#"+draft;
        link.target="_blank";link.rel="noopener noreferrer";
      } catch {
        out.textContent="Ouvre Vinted Tracker sur ton Mac, puis ferme et rouvre ce panneau.";
      } finally {open.disabled=false}
    };
  }
  mount();
  setInterval(()=>{if(!document.hidden)mount()},1000);
  document.addEventListener("visibilitychange",mount);
})();
