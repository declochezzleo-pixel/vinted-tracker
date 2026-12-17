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
function explain(r){
 const box=node('div',null,'work-analysis'), close=node('button','Fermer','btn');
 close.onclick=()=>panel.close();box.append(close,node('h2',r.title),node('p',[r.brand,r.size,r.condition].filter(Boolean).join(' · ')));
 box.append(node('h3','Prix et marge'),node('p','Affiché '+euro(r.price)+' · coût estimé '+euro(r.paid)+' dont livraison '+euro(Math.round(r.shipping*100))));
 if(r.floor!=null){
   box.append(node('p','Revente prudente '+euro(r.floor)+' · médiane observée '+euro(r.median)+' · marge prudente '+euro(r.gain)));
   box.append(node('small','Prix affichés avant vente. Les remises, impôts et frais de revente ne sont pas inclus.'));
 }
 if(r.personal)box.append(node('p',r.personal));
 box.append(node('h3',r.reasons.length?'Points à vérifier':'Pourquoi cette sélection ?'));
 for(const text of r.reasons.length?r.reasons:['Marge suffisante et plusieurs vendeurs indépendants. Vérifie les photos, les défauts et le total sur Vinted.'])box.append(node('p',text));
 box.append(node('h3',r.count+' ventes comparables · '+r.sellers+' vendeurs'));
 if(r.days!=null)box.append(node('p','Délai médian observé depuis la détection · '+r.days+' j'));
 for(const [date,price] of r.examples){const line=node('div',date.split('-').reverse().join('/'),'taskline');line.append(node('b',euro(price)));box.append(line)}
 const actions=node('div',null,'work-tools');
 if(r.url)actions.append(external(r));
 const draft=new URLSearchParams({stock:'1',name:r.title,brand:r.brand,note:r.url});
 if(r.median)draft.set('forecast',String(r.median));
 actions.append(link('Préparer une fiche stock','/dashboard?tab=stock#'+draft,'btn'));
 const ask=node('button','Demander au copilote','btn');
 ask.onclick=()=>{panel.close();document.dispatchEvent(new CustomEvent('vt-question',{detail:r.id}))};
 actions.append(ask);box.append(actions);panel.replaceChildren(box);panel.showModal()
}
function card(r){
 const art=node('article',null,'work-card');
 const preview=node('button',null,'work-photo');preview.type='button';preview.setAttribute('aria-label','Analyser '+r.title);preview.onclick=()=>explain(r);
 if(r.photo){const img=node('img');img.src=r.photo;img.alt='';img.loading='lazy';img.referrerPolicy='no-referrer';img.onerror=()=>img.replaceWith(node('span',r.brand||'Photo indisponible'));preview.append(img)}
 else preview.append(node('span',r.brand||'Photo indisponible'));
 if(!r.reasons.length)preview.append(node('span',r.familiar?'Pour toi':'Opportunité','work-tag'));
 const body=node('div',null,'work-description');
 body.append(node('b',r.title),node('small',[r.size,r.condition,r.tracker].filter(Boolean).join(' · ')));
 const metrics=node('div',null,'work-numbers');
 for(const [k,v] of [['Coût estimé',r.paid],['Revente',r.floor],['Marge',r.gain]]){
  const n=node('div',k);n.append(node('strong',euro(v),k==='Marge'&&v>0?'positive':''));metrics.append(n)
 }
 const detail=node('button','Analyser','btn');detail.onclick=()=>explain(r);
 const actions=node('div',null,'work-row');actions.append(detail);if(r.url)actions.append(external(r));
 body.append(metrics,node('small',r.reasons[0]||r.count+' ventes comparables'+(r.days!=null?' · '+r.days+' j observés':'')),actions);
 art.append(preview,body);return art
}
function accepts(r){
 if(mode!=='direct'&&r.reasons.length)return false;
 if(home)return true;
 if(budget.value!==''&&r.paid>Math.round(budget.valueAsNumber*100))return false;
 if(by('work-repeat').checked&&r.repeat)return false;
 if(by('work-min').value!==''&&(r.gain==null||r.gain<by('work-min').valueAsNumber*100))return false;
 if(by('work-roi').value!==''&&(r.gain==null||100*r.gain/r.paid<by('work-roi').valueAsNumber))return false;
 const text=normal([r.title,r.brand,r.tracker,r.size,r.condition].join(' '));
 return normal(query.value).split(/\s+/).every(t=>text.includes(t))
}
function draw(){
 const list=rows.filter(accepts);
 if(mode==='pour-moi')list.sort((a,b)=>+b.familiar- +a.familiar||b.gain-a.gain||b.sellers-a.sellers||b.count-a.count);
 else if(by('work-sort').value!=='recent'){
  const score=r=>r.gain==null?-Infinity:r.gain/(by('work-sort').value==='roi'?r.paid:1);
  list.sort((a,b)=>score(b)-score(a))
 }
 if(!home){
  modes.forEach(b=>{b.classList.toggle('on',b.dataset.mode===mode);b.setAttribute('aria-pressed',String(b.dataset.mode===mode))});
  by('work-info').textContent=list.length+' / '+rows.length+' annonces · '+({
    direct:'Dernières annonces en euros sur 24 h, 60 maximum.',
    opportunites:'Marge prudente suffisante, 5 ventes sur 30 jours et 3 vendeurs minimum.',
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
let busy=false, pending=false;
async function refresh(){
 if(busy||pending||frozen||panel.open||document.hidden)return;
 busy=true;
 try{
  const alerts=!home&&by('work-notify').checked;
  const res=await fetch('/atelier/flux?version='+encodeURIComponent(token)+(alerts?'&alertes=1':''),{cache:'no-store',signal:AbortSignal.timeout(20000)});
  if(!res.ok)throw Error();
  const data=await res.json();
  if(frozen||panel.open)return;
  if(!home)by('work-state').textContent=data.status;
  if(!data.rows)return;
  if(started&&(root.contains(document.activeElement)||root.getBoundingClientRect().top< -80)){
    const state=by('work-state');if(state){pending=true;state.textContent='Mise à jour disponible · ';const b=node('button','Afficher','btn');b.onclick=()=>{pending=false;window.scrollTo(0,0);rows=data.rows;token=data.version;draw();state.textContent=data.status};state.append(b)}
    return
  }
  const known=new Set(rows.map(r=>r.id));
  const fresh=started&&!home&&data.notify&&data.rows.find(r=>!known.has(r.id)&&accepts(r));
  rows=data.rows;token=data.version;started=true;draw();
  if(fresh)signal(fresh)
 }catch{if(!started)root.replaceChildren(node('p','Lecture impossible. Actualise la page pour réessayer.'));else if(!home)by('work-state').textContent='Connexion interrompue · résultats précédents conservés'}
 finally{busy=false}
}
refresh();if(!home)setInterval(refresh,3500);document.addEventListener('visibilitychange',refresh)
})();
