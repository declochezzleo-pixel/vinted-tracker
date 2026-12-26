(()=>{
'use strict';
const by=id=>document.getElementById(id), euro=n=>n==null?'—':(n/100).toLocaleString('fr-FR',{style:'currency',currency:'EUR'});
function node(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n}
function link(text,url,cls){const n=node('a',text,cls);n.href=url;return n}
const get=k=>{try{return localStorage.getItem(k)}catch{return null}};
const put=(k,v)=>{try{localStorage.setItem(k,v)}catch{}};
const selected=document.querySelector('.vt-explore-head .on');
if(selected){
 const tabs=selected.parentElement;
 tabs.scrollLeft=Math.max(0,selected.offsetLeft-tabs.offsetLeft-(tabs.clientWidth-selected.offsetWidth)/2);
}
const goal=by('work-goal'),target=Number(get('vt-month-goal'));
if(goal&&target>0&&goal.dataset.profit!==''){
 const pct=Math.round(Number(goal.dataset.profit)/target);
 goal.hidden=false;goal.append(node('b','Objectif du mois · '+pct+' %'));
 const bar=node('progress');bar.max=100;bar.value=Math.max(0,pct);goal.append(bar,link(euro(target*100),'/dashboard'));
}
if(location.hash==='#saves'&&by('saves'))by('saves').open=true;
if(by('work-master'))by('work-master').onchange=async e=>{
 const box=e.target;box.disabled=true;
 try{const res=await fetch('/notifications',{method:'POST',body:new URLSearchParams({enabled:box.checked?'1':'0'})});
 if(!res.ok)throw Error();box.checked=(await res.json()).notifications}
 catch{box.checked=!box.checked;alert('Réglage non enregistré. Réessaie.')}finally{box.disabled=false}
};
const root=by('work-feed');
if(!root)return;
const home=root.dataset.home==='1', qs=new URLSearchParams(location.search);
const modes=[...document.querySelectorAll('[data-mode]')],query=by('work-query'),budget=by('work-budget');
const normal=s=>String(s||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
let mode=home?'pour-moi':modes.some(b=>b.dataset.mode===qs.get('mode'))?qs.get('mode'):'direct';
let rows=[],frozen=false,started=false,token='',audio=null;
const panel=node('dialog',null,'work-panel');
panel.setAttribute('aria-label','Analyse de l’annonce');document.body.append(panel);
panel.addEventListener('click',e=>{if(e.target===panel)panel.close()});
function external(row){
 const a=link('Voir sur Vinted ↗',row.url,'btn pri');a.target='_blank';a.rel='noopener noreferrer';return a
}
function estimateDetails(box,r){
 const ref=r.indicative||r;
 const summary=node('section',null,'vt-verdict');
 summary.append(node('b',r.indicative?'Estimation indicative':r.action),node('span',ref.floor==null?'Estimation indisponible':'Confiance '+ref.confidence.toLowerCase()));
 const numbers=node('div',null,'work-numbers');
 for(const [label,value] of [['Coût estimé',r.paid],['Revente prudente',ref.floor],['Marge',ref.gain]]){
   const line=node('div',label);line.append(node('strong',euro(value),label==='Marge'&&value>0?'positive':''));numbers.append(line)
 }
 summary.append(numbers);
 if(r.max_total!=null){
   summary.append(node('p',r.max_price>0?'Prix vendeur maximal : '+euro(r.max_price):'Aucun prix compatible avec tes objectifs.'),
     node('small','Plafond tout compris : '+euro(r.max_total)+' · objectifs '+euro(r.goal)+' et '+r.roi+' % du coût.'))
 }else summary.append(node('small','Plafond non proposé tant que les données restent incertaines.'));
 box.append(summary);
 box.append(node('small','Prix affiché '+euro(r.price)+' · livraison '+euro(Math.round(r.shipping*100))+(r.shipping?'':' (à vérifier)')+'. Marge avant frais de revente et impôts.'));
 if(r.timing){
   const t=r.timing;
   box.append(node('p','Détection à vente · '+(t.low===t.high?t.low+' j':t.low+' à '+t.high+' j')+' pour la moitié centrale des '+t.n+' ventes datées.'),
    node('small','Médiane '+t.middle+' j. Les invendus sont exclus. Ce délai ne garantit pas la vitesse de ta revente.'))
 }
 if(r.max_total!=null&&r.max_price>0){
   const calc=node('details',null,'work-fold vt-whatif');
   calc.append(node('summary','Simuler une offre et mes frais'));
   const fields=node('div',null,'work-tools');
   function field(label,initial){
     const l=node('label',label),i=node('input');i.type='number';i.min='0';i.max='999999.99';i.step='0.01';i.required=true;
     i.value=(initial/100).toFixed(2);l.append(i);fields.append(l);return i
   }
   const offer=field('Offre au vendeur (€)',r.price), extra=field('Autres frais (€)',0);
   offer.min='0.01';
   const output=node('output');output.setAttribute('aria-live','polite');
   const update=()=>{
     if(!offer.validity.valid||!extra.validity.valid){output.textContent='Vérifie les montants.';return}
     const bid=Math.round(offer.valueAsNumber*100), fees=Math.round(extra.valueAsNumber*100);
     const paid=bid===r.price?r.paid:Math.round(bid*(10000+r.rate_bp)/10000+r.fixed)+Math.round(r.shipping*100);
     const gain=r.floor-paid-fees;
     const ok=bid<=r.max_price&&paid<=r.max_total&&gain>=r.goal&&gain*10000>=paid*Math.round(r.roi*100);
     output.textContent='Total estimé '+euro(paid)+' · Marge après frais '+euro(gain)+' · '+(ok?'Objectifs atteints':'Objectifs non atteints')
   };
   fields.oninput=update;update();
   calc.append(fields,output,node('small','Simulation avec les frais configurés. Aucune offre envoyée.'));box.append(calc)
 }
 if(r.indicative){
   box.append(node('h3','Comment ce prix est estimé'),
     node('p',r.brand+' · '+ref.kind+' · '+r.condition+' · '+(ref.exact_size?'même taille':'tailles mélangées')+'.'),
     node('p','Le tracker compare les prix affichés des articles détectés comme vendus sur 30 jours, à raison d’un article par vendeur. Il utilise le titre quand la catégorie Vinted manque.'),
     node('p','Médiane '+euro(ref.median)+'. Le prix prudent retient le bas de la fourchette'+(r.discount?' avec une décote de '+r.discount+' %':'')+'. Le prix négocié reste inconnu.'),
     node('p',ref.confidence==='Modérée'?'Au moins 8 vendeurs, taille identique et prix proches.':'Peu de références, tailles différentes ou prix dispersés. Vérifie les articles avant de décider.'))
   return
 }
 const detail=node('details',null,'work-fold');
 detail.append(node('summary','Comprendre l’estimation'));
 detail.append(node('p',r.model?'Modèle repéré dans le titre · '+r.model:'Modèle non identifié. Comparaison par type de pièce.'),
   node('p',r.count+' comparables retenus sur '+r.base_count+' ventes de même marque, catégorie et état. Taille identique. Analyse limitée aux 30 derniers candidats du marché sur 30 jours.'))
 if(r.median!=null)detail.append(node('p','Médiane affichée '+euro(r.median)+'. Prix prudent fondé sur le quart inférieur des prix, avec décote éventuelle. Les montants négociés sont inconnus.'))
 if(r.personal)detail.append(node('p',r.personal));
 if(r.feedback)detail.append(node('p','Erreur absolue médiane '+euro(r.feedback.error)+' sur '+r.feedback.n+' estimations comparées à tes ventes ('+r.feedback.scope+').'))
 if(r.season)detail.append(node('p','Même période l’an dernier · prix médian '+(r.season.delta>0?'+':'')+r.season.delta+' % par rapport aux périodes voisines ('+r.season.n+' ventes au total). Repère uniquement.'))
 else detail.append(node('p','Historique insuffisant pour une comparaison saisonnière.'))
 box.append(detail)
}
function explain(r){
 const box=node('div',null,'work-analysis'), close=node('button','Fermer','btn');
 close.onclick=()=>panel.close();box.append(close,node('h2',r.title),node('p',[r.brand,r.size,r.condition].filter(Boolean).join(' · ')));
 const clock=ms=>new Date(ms).toLocaleTimeString('fr-FR');
 const times=[r.published_ms?'Publication à '+clock(r.published_ms):'Heure de publication inconnue'];
 if(r.received_ms)times.push('Catalogue reçu à '+clock(r.received_ms)+' · filtre relu après '+r.read_gap+' s');
 times.push('Détection à '+clock(r.seen));
 if(r.arrival!=null)times.push('Réception dans cet onglet '+r.arrival+' s après le catalogue');
 box.append(node('small',times.join(' · ')));
 estimateDetails(box,r);
 box.append(node('h3',r.reasons.length?'Points à vérifier':'Pourquoi cette sélection ?'));
 for(const text of r.indicative?['Comparaison exacte insuffisante. Cette estimation seule ne déclenche aucune alerte d’opportunité.',...r.reasons.filter(t=>!/^Moins de 5|^Ventes trop|^Marge|^Fiche incomplète/.test(t))]:r.reasons.length?r.reasons:['Marge suffisante et plusieurs vendeurs indépendants. Vérifie les photos, les défauts et le total sur Vinted.'])box.append(node('p',text));
 const ref=r.indicative||r;
 box.append(node('h3',r.indicative?ref.count+' ventes indicatives · '+ref.count+' vendeurs':r.count+' ventes comparables · '+r.sellers+' vendeurs'));
 for(const [date,price] of ref.examples){const line=node('div',date.split('-').reverse().join('/'),'taskline');line.append(node('b',euro(price)));box.append(line)}
 const actions=node('div',null,'work-tools');
 if(r.url)actions.append(external(r));
 const draft=new URLSearchParams({stock:'1',name:r.title,brand:r.brand,category:r.kind||"",note:r.url});
 if(r.median&&r.max_total!=null)draft.set('forecast',String(r.median));
 actions.append(link('Préparer une fiche stock','/dashboard?tab=stock#'+draft,'btn'));
 const ask=node('button','Demander au copilote','btn');
 ask.onclick=()=>{panel.close();document.dispatchEvent(new CustomEvent('vt-question',{detail:r.id}))};
 actions.append(ask);box.append(actions);panel.replaceChildren(box);panel.showModal()
}
function updateAge(el,now){
 const seconds=Math.max(0,Math.floor((now-Date.parse(el.dateTime))/1000));
 const minutes=Math.round(seconds/60);
 const value=seconds<60?seconds+' s':minutes<60?minutes+' min':Math.floor(minutes/60)+' h'+(minutes%60?' '+minutes%60+' min':'');
 const label='Détectée il y a '+value;
 if(el.textContent!==label)el.textContent=label;
}
function updateAges(){
 if(document.hidden)return;
 const now=Date.now();
 root.querySelectorAll('.work-age').forEach(el=>updateAge(el,now));
}
function card(r){
 const ref=r.indicative||r;
 const art=node('article',null,'work-card');
 const preview=node('button',null,'work-photo');preview.type='button';preview.setAttribute('aria-label','Analyser '+r.title);preview.onclick=()=>explain(r);
 if(r.photo){const img=node('img');img.src=r.photo;img.alt='';img.loading='lazy';img.referrerPolicy='no-referrer';img.onerror=()=>img.replaceWith(node('span',r.brand||'Photo indisponible'));preview.append(img)}
 else preview.append(node('span',r.brand||'Photo indisponible'));
 if(Number.isFinite(Date.parse(r.seen))){
  const age=node('time',null,'work-age');
  age.dateTime=r.seen;
  age.title='Détectée par le tracker le '+new Date(r.seen).toLocaleString('fr-FR');
  updateAge(age,Date.now());
  preview.append(age);
 }
 if(!r.reasons.length)preview.append(node('span',r.familiar?'Pour toi':'Opportunité','work-tag'));
 const body=node('div',null,'work-description');
 body.append(node('b',r.title),node('small',[r.size,r.condition,r.tracker].filter(Boolean).join(' · ')));
 const metrics=node('div',null,'work-numbers');
 for(const [k,v] of [['Coût estimé',r.paid],['Revente',ref.floor],['Marge',ref.gain]]){
  const n=node('div',k);n.append(node('strong',euro(v),k==='Marge'&&v>0?'positive':''));metrics.append(n)
 }
 const detail=node('button','Analyser','btn');detail.onclick=()=>explain(r);
 const actions=node('div',null,'work-row');actions.append(detail);if(r.url)actions.append(external(r));
 const note=ref.floor==null?(r.estimate_reason||'Pas assez de ventes comparables'):
  'Confiance '+ref.confidence.toLowerCase()+' · '+ref.count+' ventes sur 30 j';
 const badge=node('small',note,'work-confidence');
 if(ref.floor!=null)badge.dataset.level=ref.confidence;
 body.append(metrics,badge);
 if(r.indicative)body.append(node('small',ref.kind+' · '+(ref.exact_size?'même taille':'toutes tailles')+' · estimation indicative'));
 else if(ref.floor!=null)body.append(node('small',r.reasons[0]||(r.max_price?'Max. vendeur '+euro(r.max_price):'À vérifier')));
 body.append(actions);
 art.append(preview,body);return art
}
function accepts(r){
 const ref=r.indicative||r;
 if(mode!=='direct'&&r.reasons.length)return false;
 if(home)return true;
 if(budget.value!==''&&r.paid>Math.round(budget.valueAsNumber*100))return false;
 if(by('work-repeat').checked&&r.repeat)return false;
 if(by('work-min').value!==''&&(ref.gain==null||ref.gain<by('work-min').valueAsNumber*100))return false;
 if(by('work-roi').value!==''&&(ref.gain==null||100*ref.gain/r.paid<by('work-roi').valueAsNumber))return false;
 const text=normal([r.title,r.brand,r.tracker,r.size,r.condition].join(' '));
 return normal(query.value).split(/\s+/).every(t=>text.includes(t))
}
function draw(){
 const list=rows.filter(accepts);
 if(mode==='pour-moi')list.sort((a,b)=>+b.familiar- +a.familiar||b.gain-a.gain||b.sellers-a.sellers||b.count-a.count);
 else if(by('work-sort').value!=='recent'){
  const score=r=>(r.indicative||r).gain==null?-Infinity:(r.indicative||r).gain/(by('work-sort').value==='roi'?r.paid:1);
  list.sort((a,b)=>score(b)-score(a))
 }
 if(!home){
  modes.forEach(b=>{b.classList.toggle('on',b.dataset.mode===mode);b.setAttribute('aria-pressed',String(b.dataset.mode===mode))});
  by('work-info').textContent=list.length+' / '+rows.length+' annonces · '+({
    direct:'Dernières annonces en euros sur 24 h, 60 maximum.',
    opportunites:'Marge prudente suffisante, 5 ventes de même taille sur 30 jours et 3 vendeurs minimum.',
    'pour-moi':'Tes marques rentables en priorité dès 3 ventes à coût connu, puis la marge prudente.'
  })[mode]
 }
 const grid=node('div',null,'work-grid');for(const r of list.slice(0,home?3:60))grid.append(card(r));
 if(!list.length){const empty=node('div',null,'empty');empty.append(node('p',home?'Aucune piste assez solide pour le moment.':'Aucune annonce ne correspond à cette sélection.'),link(rows.length?'Revoir le direct':'Gérer mes filtres',rows.length?'/feed':'/filters','btn'));grid.append(empty)}
 root.replaceChildren(grid)
}
if(!home){
 query.value=qs.get('recherche')||'';
 for(const b of modes)b.onclick=()=>{mode=b.dataset.mode;qs.set('mode',mode);history.replaceState(null,'','?'+qs);draw()};
 for(const i of [query,budget,by('work-min'),by('work-roi'),by('work-sort'),by('work-repeat')])i.oninput=draw;
 const freeze=by('work-freeze');
 freeze.onclick=()=>{frozen=!frozen;freeze.setAttribute('aria-pressed',String(frozen));freeze.textContent=frozen?'Reprendre':'Figer';if(!frozen)refresh()};
 const sound=by('work-sound'),notify=by('work-notify');
 sound.checked=get('vt-feed-sound')==='on';
 sound.onchange=()=>{put('vt-feed-sound',sound.checked?'on':'off');if(sound.checked&&window.AudioContext)audio=new AudioContext()};
 document.addEventListener('pointerdown',()=>{if(sound.checked&&!audio&&window.AudioContext)audio=new AudioContext()},{once:true});
 notify.checked=get('vt-browser')==='on'&&'Notification' in window&&Notification.permission==='granted';
 notify.onchange=async()=>{if(notify.checked&&(!('Notification' in window)||await Notification.requestPermission()!=='granted'))notify.checked=false;put('vt-browser',notify.checked?'on':'off')}
}
function signal(r){
 if(!r||!r.url)return;
 if(by('work-sound').checked&&audio){const o=audio.createOscillator(),g=audio.createGain();g.gain.value=.04;o.connect(g).connect(audio.destination);o.start();o.stop(audio.currentTime+.12)}
 if(by('work-notify').checked&&'Notification' in window&&Notification.permission==='granted'){
   const n=new Notification(r.title,{body:'Coût estimé '+euro(r.paid),tag:'vt-'+r.id});n.onclick=()=>window.open(r.url,'_blank','noopener')
 }
}
let busy=false, pending=null, revision=null, timer;
function applyRows(data){
 pending=null;
 rows=data.rows;
 started=true;
 draw();
 if(!home)by('work-state').textContent=data.status
}
function resumeDisplay(){
 if(pending&&!frozen&&!panel.open&&!document.hidden&&window.scrollY<50)applyRows(pending)
}
panel.addEventListener('close',resumeDisplay);
root.addEventListener('focusout',()=>setTimeout(resumeDisplay,0));
window.addEventListener('scroll',resumeDisplay,{passive:true});
async function refresh(){
 if(busy||frozen)return;
 clearTimeout(timer);
 busy=true;
 let retry=1000;
 try{
  const alerts=!home&&by('work-notify').checked;
  const wait=!home&&started&&revision!=null;
  const params=new URLSearchParams({version:token});
  if(alerts)params.set('alertes','1');
  if(wait){params.set('attendre','1');params.set('revision',revision)}
  const res=await fetch('/atelier/flux?'+params,{cache:'no-store',signal:AbortSignal.timeout(20000)});
  if(!res.ok)throw Error();
  const data=await res.json();
  if(frozen)return;
  revision=data.revision;
  retry=revision==null?1000:0;
  if(!home&&!pending)by('work-state').textContent=data.status;
  if(!data.rows)return;
  const known=new Set((pending||{rows}).rows.map(r=>r.id));
  const previous=new Map((pending||{rows}).rows.map(r=>[r.id,r]));
  for(const r of data.rows){
    if(known.has(r.id))r.arrival=previous.get(r.id).arrival;
    else if(started&&r.received_ms)r.arrival=Math.max(0,Date.now()-r.received_ms)/1000;
  }
  const fresh=started&&!home&&data.notify?data.rows.filter(r=>!known.has(r.id)&&accepts(r)):[];
  token=data.version;
  // Conserver la carte consultée sans bloquer la réception des alertes.
  if(started&&!home&&(panel.open||window.scrollY>100||root.contains(document.activeElement)&&document.activeElement.matches(':focus-visible'))){
    pending=data;
    const state=by('work-state');
    const count=data.rows.filter(r=>!rows.some(old=>old.id===r.id)&&accepts(r)).length;
    state.textContent=count?count+' nouveauté'+(count>1?'s':'')+' · ':'Mise à jour disponible · ';
    const b=node('button','Afficher','btn');
    b.onclick=()=>{window.scrollTo(0,0);if(pending)applyRows(pending)};
    state.append(b)
  }else applyRows(data);
  for(const r of fresh.reverse()){
    try{signal(r)}catch(err){console.warn('Notification impossible',err)}
  }
 }catch{
  retry=1500;
  if(!started)root.replaceChildren(node('p','Lecture impossible. Nouvelle tentative en cours…'));
  else if(!home&&!pending)by('work-state').textContent='Connexion interrompue · résultats précédents conservés'
 }finally{
  busy=false;
  if(!home&&!frozen)timer=setTimeout(refresh,retry)
 }
}
setInterval(updateAges,1000);
document.addEventListener('visibilitychange',updateAges);
refresh();document.addEventListener('visibilitychange',()=>{if(!document.hidden){resumeDisplay();refresh()}})
})();
