"""Découverte de marques avec filtres locaux et exemples réels de la collecte."""
import json


def render(data):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return PAGE.replace("/*DATA*/", payload)


PAGE = r"""
<style>
#nf-auto{font-size:12px;color:var(--acc2);font-weight:550}
#nf-public-search{max-width:400px}
#nf-requests{margin:12px 0}
#nf-requests summary{cursor:pointer;color:var(--acc);font-weight:600}
#nf-requests p{margin:4px 0}
#finder .nf-tabs{gap:clamp(10px,2.4vw,25px)}
#finder .nf-tabs button{font-size:clamp(12px,2.8vw,14px)}
#finder .nf-intro{max-width:78ch;margin:0 0 14px;color:var(--mute)}
@media(max-width:740px){
 #finder .top{gap:5px;margin-bottom:8px}
 #finder .top .btn{display:none}
 #finder .nf-tools{grid-template-columns:1fr 1fr 40px}
 #finder .nf-tools #nf-text{grid-column:1/-1}
 #finder #nf-pins{grid-column:auto;font-size:0;padding:0}
 #finder #nf-pins:before{content:"☆";font-size:20px}
 #finder .nf-tools select{font-size:12px;padding:4px}
 #finder .nf-tabs{justify-content:space-between}
 #finder .nf-section{margin-top:12px}
}

#finder :is(input,select):focus{border-color:var(--acc);box-shadow:0 0 0 3px var(--bs)}
#finder [hidden]{display:none!important}
#finder h1{font-size:clamp(25px,3vw,34px);letter-spacing:-.04em}
#finder .top{margin-bottom:18px}
#finder .sub{max-width:76ch}
#finder button{cursor:pointer}
#finder .btn{font-size:13px;font-weight:600;min-height:36px}
#finder :is(select,input){width:100%;min-width:0;height:40px}
#finder .nf-tabs{display:flex;gap:24px;border-bottom:1px solid var(--line);margin-bottom:15px}
.nf-tabs button{font:inherit;font-weight:600;background:none;color:var(--mute);border:0;
  padding:10px 0;border-bottom:2px solid transparent;letter-spacing:-.01em}
.nf-tabs button[aria-pressed=true]{color:var(--acc);border-bottom-color:currentColor}
.nf-tools{display:grid;grid-template-columns:2fr 1fr 1.15fr auto;gap:10px}
#nf-pins[aria-pressed=true],#finder .nf-save[aria-pressed=true]{color:var(--acc);background:var(--bs)}
.nf-count{color:var(--mute);font-size:13px;margin:14px 0}
.nf-section{margin:23px 0 12px;display:flex;align-items:baseline;gap:6px 12px;flex-wrap:wrap}
.nf-section h2{font-size:18px;letter-spacing:-.02em}
.nf-section p{color:var(--mute);font-size:13px;margin:0}
.nf-line{background:white;border:1px solid var(--line);border-radius:8px;margin:9px 0;overflow:hidden}
.nf-main{display:grid;grid-template-columns:100px minmax(0,1.3fr) minmax(0,1.6fr) auto;gap:20px;align-items:center;padding:14px}
.nf-main .nf-photo{background:var(--card2);width:100%;height:118px;object-fit:cover;border-radius:4px;display:block}
.nf-name{display:flex;gap:6px;align-items:center;flex-wrap:wrap;line-height:1.2}
.nf-name h3{margin:0;font-size:19px;letter-spacing:-.02em;overflow-wrap:anywhere;font-weight:650}
#finder .nf-save{padding:3px 6px;background:transparent;color:var(--acc);font-size:19px;line-height:1;border:0;border-radius:4px}
.nf-what{margin:3px 0 6px;color:var(--ink);font-weight:550}
#finder .nf-category{height:30px;font-size:13px;padding:2px 6px;max-width:270px;margin:5px 0 7px}
.nf-small{color:var(--mute);font-size:12px;line-height:1.5}
.nf-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.nf-metrics b{display:block;font-weight:650;font-size:clamp(15px,1.45vw,22px);letter-spacing:-.025em;
  font-variant-numeric:tabular-nums;color:var(--acc);line-height:1.3;margin:0 0 4px}
.nf-metrics small{font-size:12px;color:var(--mute);display:block;max-width:16ch}
.nf-actions{display:grid;gap:7px;min-width:142px}
.nf-proof{border-top:1px solid var(--line);padding:16px 18px;background:var(--bg)}
.nf-proof p{font-size:13px;margin:0 0 10px}
.nf-proof a{color:var(--acc);font-weight:600}
.nf-examples{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(275px,100%),1fr));gap:8px;margin:12px 0}
.nf-examples a{display:flex;gap:10px;align-items:center;background:white;border:1px solid var(--line);
  border-radius:5px;text-decoration:none;padding:7px;font-size:13px;overflow-wrap:anywhere}
.nf-examples img{width:53px;height:64px;object-fit:cover;flex:none;border-radius:3px}
.nf-examples small{display:block;margin-top:3px;font-size:12px;color:var(--mute);font-weight:450}
#nf-related .nf-anchor{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
#nf-related select{width:min(330px,100%)}
.nf-near-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(290px,100%),1fr));gap:12px}
.nf-near{margin:0;border:1px solid var(--line);background:white;border-radius:8px;display:flex;flex-direction:column;gap:8px;padding:17px}
.nf-near h3{margin:0;font-size:18px}
.nf-near .btn{margin-top:auto;align-self:start}
.nf-near p{margin:0;font-size:13px;color:var(--mute)}
.nf-info{margin-top:24px;border-top:1px solid var(--line);padding-top:16px;color:var(--mute);font-size:13px;max-width:90ch}
.nf-info summary{font-weight:600;cursor:pointer;color:var(--acc)}
@media(max-width:1150px){
  .nf-main{grid-template-columns:90px minmax(0,1fr) minmax(0,1.55fr);gap:10px 16px}
  .nf-main .nf-photo{grid-row:span 2;height:125px}
  .nf-actions{grid-column:2/-1;display:flex;flex-wrap:wrap}
}
@media(max-width:740px){
  .nf-tools{grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px}
  .nf-tools #nf-text{grid-column:1/-1}
  #finder .nf-tabs{gap:16px;font-size:13px}
  #nf-pins{grid-column:1/-1}
  .nf-main{grid-template-columns:78px minmax(0,1fr);gap:14px;padding:12px}
  .nf-main .nf-photo{height:95px;grid-row:auto}
  .nf-name h3{font-size:17px}
  .nf-metrics,.nf-actions{grid-column:1/-1}
  .nf-actions .btn{flex:1;padding:7px}
  .nf-metrics b{font-size:17px}
  .nf-proof{padding:12px}
}
</style>
<div id="finder">
  <div class="top"><div>
    <h1>Marques de niche</h1>
    <p class="sub">Des marques hors de tes filtres, classées par pièce et par ventes observées. <a class="lk" href="/opportunities/sellers?vue=pieces">Comparer les prix de vente →</a></p>
  </div><div id="nf-auto"></div></div>
  <div class="nf-tabs">
    <button id="nf-home" aria-pressed="true">Sélection</button>
    <button id="nf-market" aria-pressed="false">À explorer</button>
    <button id="nf-similar" aria-pressed="false">Marques proches</button>
  </div>
  <section id="nf-main">
    <div class="nf-tools">
      <input id="nf-text" type="search" placeholder="Marque, pièce, modèle, public…" aria-label="Rechercher une niche">
      <select id="nf-kind" aria-label="Type de pièce"><option value="">Toutes les pièces</option></select>
      <select id="nf-stage" aria-label="Niveau de preuve">
        <option value="">Tous les résultats</option><option value="confirmed">Confirmées</option>
        <option value="early">Premières ventes</option><option value="interest">Intérêt à vérifier</option>
      </select>
      <button id="nf-pins" aria-label="Mes favoris" class="btn" aria-pressed="false">☆ Favoris</button>
    </div>
    <div id="nf-count" class="nf-count" role="status"></div>
    <div id="niche-results"></div>
  </section>
  <section id="nf-public" hidden>
    <p class="nf-intro">Le tracker repère ces marques dans les annonces publiques et les vérifie automatiquement à tour de rôle. « Analyser en priorité » fait passer une marque devant les autres.</p>
    <input id="nf-public-search" type="search" aria-label="Chercher parmi les pistes" placeholder="Une marque ou un type de pièce…">
    <div id="nf-requests"></div>
    <div class="nf-count" id="nf-public-count"></div>
    <div class="nf-near-grid" id="nf-public-grid"></div>
  </section>
  <section id="nf-related" hidden>
    <div class="nf-anchor"><label for="nf-reference"><b>Je connais déjà</b></label><select id="nf-reference"></select></div>
    <p class="nf-count" id="nf-why"></p>
    <div class="nf-near-grid" id="nf-others"></div>
  </section>
  <details class="nf-info"><summary>Comment lire les résultats</summary>
    <p>La sélection écarte les grandes marques, les marques déjà ciblées et les boutiques repérées. Une annonce compte une seule fois.
    Le suivi repose sur les annonces observées par le tracker. Vinted ne communique pas ici le prix négocié.</p>
    <p>Pour confirmer une niche, le tracker compare les annonces découvertes il y a 2 à 30 jours. Il faut au moins 20 annonces, 70 % de suivi vérifié et 5 ventes avec prix chez au moins 3 vendeurs. Au moins 15 % des annonces doivent être détectées vendues dans les 48 heures suivant leur première observation. Le classement favorise les taux solides sur de grands échantillons, les délais courts et les prix réguliers.</p>
    <p>Les premières ventes et les signaux d’intérêt portent sur 7 jours. Les favoris indiquent un intérêt et ne prouvent aucune vente. La date de départ des mesures est celle de la détection dans le tracker.</p>
    <p id="nf-pricing"></p>
  </details>
</div>
<script>
(()=>{
let {rows,sources,favorites,coef,shipping,minimum,outside,requests,updated,running,last,paused}=/*DATA*/;
const $=id=>document.getElementById('nf-'+id), list=document.getElementById('niche-results');
const fmt=new Intl.NumberFormat('fr-FR',{maximumFractionDigits:2});
const eur=n=>fmt.format(n)+' €';
const norm=s=>s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'');
const esc=s=>String(s??'').replace(/[<>"'&]/g,x=>({'<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;','&':'&amp;'}[x]));
const image=(url,cls='')=>url?'<img loading="lazy" alt="" class="'+cls+'" src="'+esc(url)+'">':'<span class="'+cls+'"></span>';
const duration=h=>h<1?Math.max(1,Math.round(h*60))+' min':fmt.format(Math.round(h*10)/10)+' h';
const key=r=>'discovery|'+r.brand_key+'|'+r.type+'|'+r.detail+'|'+r.sex;
const label=r=>[r.type,r.detail,r.sex==='public non précisé'?'':r.sex].filter(Boolean).join(' · ');
const saved=new Set(favorites);
let onlyFav=false;
const headings={
  confirmed:['Niches confirmées','Ventes détectées dans les 48 h. Le prix d’achat tient compte des frais de protection.'],
  early:['Premières ventes','Au moins deux vendeurs différents. Encore trop tôt pour conseiller un prix d’achat.'],
  interest:['Intérêt à vérifier','Annonces actives chez au moins six vendeurs. Les prix affichés ne prouvent aucune vente.']
};
$('pricing').textContent='Prix médian minimum de '+eur(minimum)+'. Le plafond d’achat part du quart inférieur des prix affichés avant vente. Il vise au moins ×'+fmt.format(coef)+' après protection acheteur'+(shipping?' et '+eur(shipping)+' de livraison.':', hors livraison.')+' Aucun plafond n’est conseillé sur une simple piste.';
function proof(r){
 const active=r.stage==='interest';
 const text=active?'Ces pièces ont reçu des favoris. Vérifie les prix pratiqués avant de cibler la marque.':
   (r.buy?'Plafond calculé à partir de '+eur(r.prudent)+' dans le bas de la fourchette. '+r.checked+' annonces vérifiées sur '+r.mature+'. ':
   'Les ventes sont récentes. Attends un échantillon plus complet pour estimer un plafond. ')+
   'Les montants correspondent au dernier prix affiché avant détection de la vente.';
 const items=r.examples.map(x=>'<a target="_blank" rel="noopener" href="https://www.vinted.fr/items/'+Number(x.id)+'">'+image(x.photo)+
   '<span>'+esc(x.title)+'<small>'+eur(x.price)+' · '+(active?fmt.format(x.favs||0)+' favoris':'vente détectée en '+duration(x.hours)+' · '+esc(x.sold_at.slice(0,10).split('-').reverse().join('/')) )+'</small></span></a>').join('');
 const vendors=active?[]:[...new Set(r.examples.map(x=>Number(x.seller_id)).filter(x=>Number.isSafeInteger(x)&&x>0))];
 const links=vendors.map((id,i)=>'<a href="/opportunities/seller?id='+id+'">Vendeur '+(i+1)+'</a>').join(' · ');
 const dims=(r.signals?.dimensions||[]).map(([field,value,n,p])=>esc(field)+' '+esc(value)+' · '+n+' ventes à '+eur(p)+' en médiane').join('<br>');
 const trend=r.signals?.trend;
 const change=trend==null?'Tendance indisponible faute de recul.':'Ventes en 48 h · '+(trend>0?'+':'')+trend+' points sur deux semaines successives (au moins 10 annonces et 70 % de suivi par semaine).';
 return '<div class="nf-proof" hidden><p>'+text+'</p><p>'+change+'</p>'+
   (links?'<p>Dressings des ventes présentées · '+links+'</p>':'')+
   (dims?'<p>'+dims+'</p>':'')+
   (r.buy?'<p>Score de rotation sur 100 fondé sur la borne basse du taux de vente, la vitesse et la dispersion des prix. Ce score ne représente pas une probabilité.</p>':'')+
   '<div class="nf-small">'+r.sellers+' vendeurs dans l’échantillon'+(r.supply?' · '+fmt.format(r.supply)+' annonces de la marque au dernier relevé':'')+
   (r.via.length?' · Repérée via '+esc(r.via.join(', ')):'')+'</div><div class="nf-examples">'+items+'</div>'+
   '<a target="_blank" rel="noopener" href="'+esc(r.vinted)+'">Voir la recherche sur Vinted ↗</a></div>';
}
function metric(value,title,ratio){
 const meter=ratio==null?'':'<div class="nf-meter" aria-hidden="true"><i style="width:'+Math.min(100,ratio*100)+'%"></i></div>';
 return '<div><b>'+value+'</b><small>'+title+'</small>'+meter+'</div>';
}
function card(indices,i){
 const r=rows[i], active=r.stage==='interest', pin=saved.has(key(r));
 const metrics=active?
   metric(fmt.format(r.favs),'Favoris en médiane')+metric(eur(r.price),'Prix affiché médian')+metric(r.sellers,'Vendeurs'):
   metric(r.sold+' sur '+r.closed,r.buy?'Vendues en 48 h · '+Math.round(r.rate*100)+' %':'Annonces vendues',r.closed?r.sold/r.closed:null)+
   metric(eur(r.price),'Prix médian avant vente')+(r.buy?metric(eur(r.buy),'Achat maximum'):metric(duration(r.days*24),'Délai médian'));
 const categories=indices.length<2?'<div class="nf-what">'+esc(label(r))+'</div>':
   '<select class="nf-category" aria-label="Autres pièces de '+esc(r.brand)+'">'+indices.map(k=>'<option value="'+k+'" '+(k===i?'selected':'')+'>'+esc(label(rows[k]))+'</option>').join('')+'</select>';
 return '<article class="nf-line" data-id="'+i+'"><div class="nf-main">'+image(r.photo,'nf-photo')+
  '<div><div class="nf-name"><h3>'+esc(r.brand)+'</h3><button class="nf-save" aria-label="Favori '+esc(r.name)+'" aria-pressed="'+pin+'">'+(pin?'★':'☆')+'</button></div>'+
  categories+'<div class="nf-small">'+(r.buy?'Score '+Math.round(r.score*100)+'/100 · '+(r.mature>=50&&r.checked>=.85*r.mature&&r.sold>=10?'Suivi étendu':'Suivi initial')+' · ':'')+(r.signals?.trend>=10?'En hausse +'+r.signals.trend+' pts · ':'')+(active?r.closed+' annonces actives':r.buy?'Délai médian de '+duration(r.days*24):r.sellers+' vendeurs observés')+'</div></div>'+
  '<div class="nf-metrics">'+metrics+'</div><div class="nf-actions"><a class="btn pri" href="'+esc(r.create)+'">Préparer un filtre</a>'+
  '<a class="btn nf-cat" href="/opportunities/categories?kind='+encodeURIComponent(r.type)+'" title="Comment se vend cette catégorie, et ses autres marques">Catégorie '+esc(r.type)+'</a>'+
  '<button class="btn nf-show" aria-expanded="false">'+(active?'Voir les pièces':'Voir les ventes')+'</button></div></div></article>';
}

const prefs=new Map();
let groups;
const index=new WeakMap();
let pageObserver;
function display(focusIndex){
 pageObserver?.disconnect();
 const words=norm($('text').value.trim()).split(/\s+/), kind=$('kind').value, level=$('stage').value;
 groups=new Map();
 rows.forEach((r,i)=>{
   if((level&&r.stage!==level)||(kind&&r.type!==kind)||(onlyFav&&!saved.has(key(r))))return;
   if(!index.has(r))index.set(r,norm([r.name,r.brand,r.type,r.detail,r.sex].join(' ')));
   const text=index.get(r);
   if(!words.every(w=>text.includes(w)))return;
   if(!groups.has(r.brand_key))groups.set(r.brand_key,[]);
   groups.get(r.brand_key).push(i);
 });
 const selection=Array.from(groups,([b,indices])=>indices.includes(prefs.get(b))?prefs.get(b):indices[0]).sort((a,b)=>a-b);
 $('count').textContent=groups.size+' marque'+(groups.size!==1?'s':'')+' · '+[...groups.values()].reduce((s,v)=>s+v.length,0)+' combinaisons marque et pièce';
 list.replaceChildren();
 if(!selection.length){
  list.innerHTML='<div class="empty">'+(level==='confirmed'?'Aucune niche ne remplit tous les seuils de confirmation pour le moment.':onlyFav?'Aucun favori dans cette sélection.':'Aucune marque pour ces critères.')+
    ' <button class="btn" id="nf-reset">Tout afficher</button></div>';
  return;
 }
 // Conserver toutes les données pour la recherche, monter les fiches à mesure du défilement.
 let cursor=0;
 function appendCards(end){
  let html='';
  while(cursor<Math.min(end,selection.length)){
   const i=selection[cursor], stage=rows[i].stage;
   if(!cursor||rows[selection[cursor-1]].stage!==stage){
    const [title,desc]=headings[stage];
    html+='<div class="nf-section"><h2>'+title+'</h2><p>'+desc+'</p></div>';
   }
   html+=card(groups.get(rows[i].brand_key),i);
   cursor++;
  }
  list.insertAdjacentHTML('beforeend',html);
  if(cursor<selection.length)pageObserver.observe(list.lastElementChild);
 }
 pageObserver=new IntersectionObserver((entries,observer)=>{
   if(observer!==pageObserver||!entries.some(e=>e.isIntersecting))return;
   observer.disconnect();appendCards(cursor+20);
 },{rootMargin:'800px'});
 appendCards(Math.max(20,selection.indexOf(focusIndex)+1));
}
function reset(){
 onlyFav=false;$('pins').setAttribute('aria-pressed','false');
 $('text').value=$('stage').value=$('kind').value='';prefs.clear();display();
}
$('text').oninput=display;
$('stage').onchange=$('kind').onchange=display;
$('pins').onclick=()=>{onlyFav=!onlyFav;$('pins').setAttribute('aria-pressed',String(onlyFav));display()};
list.onchange=ev=>{
 if(!ev.target.matches('.nf-category'))return;
 const i=+ev.target.value;
 prefs.set(rows[i].brand_key,i);
 display(i);
 list.querySelector('[data-id="'+i+'"] select').focus();
};
async function post(url,data){
 const res=await fetch(url,{method:'POST',body:new URLSearchParams(data)});
 const body=await res.json();
 if(!res.ok)throw Error(body.error||'Échec de la demande');
 return body;
}
list.onclick=async ev=>{
 const b=ev.target.closest('button');
 if(!b)return;
 if(b.id==='nf-reset'){reset();return;}
 const line=b.closest('article'),r=rows[+line.dataset.id];
 if(b.matches('.nf-show')){
  if(!line.querySelector('.nf-proof'))line.insertAdjacentHTML('beforeend',proof(r));
  const details=line.querySelector('.nf-proof');
  details.hidden=!details.hidden;
  b.setAttribute('aria-expanded',String(!details.hidden));
  b.textContent=details.hidden?(r.stage==='interest'?'Voir les pièces':'Voir les ventes'):'Masquer';
 }else if(b.matches('.nf-save')){
   b.disabled=true;
   try{
    const reply=await post('/api/favorites/toggle',{kind:'niche',key:key(r),label:r.name,
      data:JSON.stringify({href:'/opportunities/niches?marque='+encodeURIComponent(r.brand),sub:headings[r.stage][0]})});
    if(reply.on)saved.add(key(r));else saved.delete(key(r));
    b.setAttribute('aria-pressed',String(reply.on));b.textContent=reply.on?'★':'☆';
    if(onlyFav)display();
   }catch(_){$('count').textContent='Impossible de modifier ce favori. Réessaie.'}finally{b.disabled=false}
 }
};
function mode(related,market=false){
 if(related){fillReferences();showRelated();}
 if(market)drawOutside();
 $('public').hidden=!market;
 $('market').setAttribute('aria-pressed',String(market));
 $('main').hidden=related||market;$('related').hidden=!related;
 $('home').setAttribute('aria-pressed',String(!related&&!market));
 $('similar').setAttribute('aria-pressed',String(related));
}
$('home').onclick=()=>mode(false);
$('similar').onclick=()=>mode(true);
$('market').onclick=()=>mode(false,true);
function fillReferences(){
 const selected=$('reference').selectedOptions[0]?.text;
 $('reference').replaceChildren();
 $('reference').disabled=false;
 sources.forEach((s,i)=>$('reference').add(new Option(s.brand,i,false,s.brand===selected)));
}
function showRelated(){
 const src=sources[+$('reference').value];
 if(!src){
   $('why').textContent='Pas encore assez de dressings communs. La collecte continue.';
   $('reference').disabled=true;return;
 }
 $('why').textContent='Ces marques apparaissent avec '+src.brand+' chez au moins deux particuliers sur '+src.sellers+' dressings observés. Cette proximité aide à explorer un style. Elle ne prouve aucune vente.';
 $('others').innerHTML=src.others.map((o,i)=>{
   const match=rows.find(r=>r.brand_key===o.key);
   const desc=match?label(match)+' · '+headings[match.stage][0]:o.status==='observation'?'Suivi en cours · données insuffisantes':'Marque à vérifier';
   return '<article class="nf-near"><h3>'+esc(o.brand)+'</h3><p><b>'+o.shared+' dressings communs</b> sur '+o.sellers+' proposant '+esc(o.brand)+'</p><p>'+esc(desc)+'</p>'+
    (match?'<button class="btn" data-open="'+i+'">Voir les pièces</button>':
      o.status==='observation'?'<span class="nf-small">Vérification automatique des ventes</span>':
      '<button class="btn" data-ask="'+i+'" '+(o.queued?'disabled':'')+'>'+(o.queued?'Analyse programmée':'Analyser cette marque')+'</button>')+'</article>';
 }).join('');
}
$('reference').onchange=showRelated;
$('others').onclick=async ev=>{
 const b=ev.target.closest('button');if(!b)return;
 const src=sources[+$('reference').value];
 if(b.dataset.open!==undefined){
    reset();$('text').value=src.others[+b.dataset.open].brand;mode(false);display();window.scrollTo(0,0);return;
 }
 await ask(src.others[+b.dataset.ask],b);
};
async function ask(o,b){
 b.disabled=true;
 try{
   await post('/opportunities/niches/analyze',{key:o.key});
   sources.forEach(s=>s.others.forEach(v=>{if(v.key===o.key)v.queued=true}));
   outside.forEach(v=>{if(v.key===o.key)v.requested_at=true});
   requests=[{name:o.brand,status:'candidat'},...requests.filter(v=>v.name!==o.brand)];
   showRelated();drawOutside();
 }catch(err){b.disabled=false;b.textContent='Réessayer';b.parentNode.append(document.createTextNode(err.message))}
};
$('text').value=new URLSearchParams(location.search).get('marque')||'';
let piece=new URLSearchParams(location.search).get('piece')||'';
function drawOutside(){
 const state={candidat:'En attente',observation:'Ventes en cours de suivi',grand_public:'Offre trop large',confidentielle:'Offre trop faible',non_reference:'Marque non reconnue',boutique:'Trop peu de vendeurs indépendants',trop_bon_marche:'Prix trop bas'};
 const open=$('requests').querySelector('details')?.open;
 $('requests').innerHTML=requests.length?'<details '+(open?'open':'')+'><summary>Mes analyses prioritaires ('+requests.length+')</summary>'+requests.map(r=>'<p>'+esc(r.name)+' · '+(state[r.status]||'Écartée')+'</p>').join('')+'</details>':'';
 const words=norm($('public-search').value.trim()).split(/\s+/);
 const data=outside.map((o,i)=>({...o,i})).filter(o=>words.every(w=>norm(o.brand+' '+o.kind).includes(w)));
 $('public-count').textContent=data.length+' pistes · Prix demandés, ventes à vérifier';
 $('public-grid').innerHTML=data.map(o=>'<article class="nf-near"><h3>'+esc(o.brand)+'</h3><b>'+esc(o.kind)+' · '+eur(o.price)+' en médiane</b><p>'+o.listings+' annonces chez '+o.sellers+' vendeurs</p><button class="btn" data-i="'+o.i+'" '+(o.requested_at?'disabled':'')+'>'+(o.requested_at?'Analyse programmée':'Analyser en priorité')+'</button></article>').join('')||'<div class="empty">Aucune piste à afficher pour le moment.</div>';
}
$('public-search').oninput=drawOutside;
$('public-grid').onclick=ev=>{const b=ev.target.closest('button');if(b)ask(outside[+b.dataset.i],b)};
function repaint(){
 const hm=t=>new Date(t*1000).toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit'});
 $('auto').textContent=!running?'Analyse arrêtée':paused?'Analyse en continu · Vinted demande de ralentir, reprise vers '+hm(paused):
   last?'Analyse en continu · dernière action '+hm(last):'Analyse en continu · démarrage';
 const keep=$('kind').value||piece;piece='';
 $('kind').options.length=1;
 [...new Set(rows.map(r=>r.type))].sort((a,b)=>a.localeCompare(b,'fr')).forEach(t=>$('kind').add(new Option(t,t)));
 $('kind').value=keep;
 display();
 if(!$('related').hidden){fillReferences();showRelated();}
 if(!$('public').hidden)drawOutside();
}
repaint();
const current=document.querySelector('.masthead a.nav.on');
if(current&&window.innerWidth<900)current.scrollIntoView({block:'nearest',inline:'center'});
let refreshing=false;
setInterval(async()=>{
 const busy=()=>document.hidden||window.scrollY>80||document.querySelector('#finder details[open],.nf-show[aria-expanded=true],#finder input:focus,#finder select:focus,#finder .nf-actions button:disabled')||!$('main').hidden&&($('kind').value||$('text').value||prefs.size);
 if(refreshing||busy())return;
 refreshing=true;
 try{
  const res=await fetch('/opportunities/niches/data',{cache:'no-store',signal:AbortSignal.timeout(30000)});
  if(!res.ok)throw Error();
  const data=await res.json();
  if(busy())return;
  ({rows,sources,favorites,outside,requests,updated,running,last,paused}=data);
  saved.clear();favorites.forEach(k=>saved.add(k));repaint();
 }catch(_){$('auto').textContent='Actualisation indisponible'}finally{refreshing=false}
},60000);
})();
</script>"""
