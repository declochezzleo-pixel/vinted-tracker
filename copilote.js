(()=>{
'use strict';
const AVATAR='<svg width="40" height="40" viewBox="0 0 48 48" aria-hidden="true"><path fill="#fff" d="M7 23Q7 11 22 11h4q15 0 15 12v4q0 11-14 11H17l-7 4 1-8q-4-3-4-11Z"/><rect x="12" y="18" width="24" height="14" rx="7" fill="#392f83"/><path stroke="#dbd6ff" stroke-width="3" stroke-linecap="round" d="M20 24v3m8-3v3"/><path fill="#ffe5a0" d="m36 1 2.2 6.1L44 9l-5.8 2L36 17l-2-6-6-2 6-2Z"/></svg>';
const trait=d=>`<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
const ICONE={liste:trait('M4 6h16M4 12h16M4 18h10'),plus:trait('M12 5v14M5 12h14'),grand:trait('M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7'),fermer:trait('M6 6l12 12M18 6 6 18'),envoyer:trait('M12 19V5M5 12l7-7 7 7'),stop:'<svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="3" fill="currentColor"/></svg>',crayon:trait('m4 20 1-4L16 5l3 3L8 19l-4 1Z'),croix:trait('M7 7l10 10M17 7 7 17')};
const memo={lire(k){try{return localStorage.getItem(k)}catch{return null}},ecrire(k,v){try{v==null?localStorage.removeItem(k):localStorage.setItem(k,v)}catch{}}};
const CLE='vt-cop-conversation';
const joli=t=>String(t).replace(/« /g,'«\u00a0').replace(/ (?=[»€%?!:;])/g,'\u00a0');
const el=(tag,cls,texte)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(texte!=null)n.textContent=joli(texte);return n};
const icone=(cls,nom,label,action)=>{const b=el('button',cls);b.type='button';b.innerHTML=ICONE[nom];b.setAttribute('aria-label',label);b.title=label;b.onclick=action;return b};
const chemin=()=>location.pathname+location.search;
async function api(route,corps){
 const r=await fetch('/api/copilote/'+route,corps?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(corps)}:{cache:'no-store'});
 const d=await r.json();if(!r.ok)throw Error(d.erreur||d.error||'Échec');return d
}
// Un lien vient toujours du tracker ou de Vinted.
function adresse(href){
 if(typeof href!=='string')return null;
 if(/^\/(?!\/)/.test(href))return {href,externe:false};
 try{const u=new URL(href);if(u.protocol==='https:'&&/(^|\.)vinted\.(co\.uk|[a-z]{2,3})$/.test(u.hostname))return {href:u.href,externe:true}}catch{}
 return null
}
function gras(noeud,texte){
 texte.split(/\*\*(.+?)\*\*/g).forEach((bout,i)=>{if(bout)noeud.append(i%2?el('strong','',bout):document.createTextNode(joli(bout.replace(/\*\*/g,''))))})
}
function ecrire(boite,texte){
 boite.replaceChildren();let liste=null;
 for(const brut of texte.split('\n')){
  const l=brut.trim();if(!l){liste=null;continue}
  const puce=l.match(/^(?:[-•*]|(\d+)[.)])\s+(.*)/);
  if(puce){
   const genre=puce[1]?'ol':'ul';
   if(!liste||liste.localName!==genre){liste=el(genre);if(puce[1])liste.start=+puce[1];boite.append(liste)}
   const li=el('li');gras(li,puce[2]);liste.append(li)
  }else{liste=null;const p=el('p');gras(p,l);boite.append(p)}
 }
}

function monter(hote,mode){
 const racine=hote.attachShadow({mode:'open'});hote.className=mode;
 const bulle=mode==='bulle';
 racine.innerHTML=`<link rel="stylesheet" href="/copilote.css">
 ${bulle?`<button id="ouvrir" class="visage" aria-label="Ouvrir le Copilote" aria-haspopup="dialog">${AVATAR}</button>`:''}
 <div class="cop" ${bulle?'hidden role="dialog"':'role="region"'} aria-label="Copilote">
  <aside class="cote" aria-label="Conversations"><div class="cote-haut"><button type="button" class="neuve">${ICONE.plus}Nouvelle conversation</button></div><div class="convs"></div><div class="cote-bas"><button type="button" class="souv">Mémoire du Copilote</button></div></aside>
  <section class="chat"><div class="tete"><span class="visage">${AVATAR}</span><div><b>Copilote</b><span class="etat"><i></i><span>IA locale</span></span></div><div class="outils"></div></div>
  <div class="fil" role="log" aria-live="polite" tabindex="0"></div>
  <form><textarea rows="1" maxlength="1500" aria-label="Ta demande" placeholder="Demande, corrige, décide…"></textarea><button class="envoi" aria-label="Envoyer">${ICONE.envoyer}</button></form>
  <p class="pied">Tout reste sur ce Mac. Chaque modification attend ta confirmation.</p></section>
 </div>`;
 const $=s=>racine.querySelector(s),cop=$('.cop'),fil=$('.fil'),form=$('.chat form'),champ=$('textarea'),envoi=$('.envoi'),convs=$('.convs'),outils=$('.outils');
 let conversation=memo.lire(CLE),article=null,occupe=false,coupe=null,charge=false,chauffe=false;
 const cartes=new Map();

 outils.append(icone('rond voir-liste','liste','Conversations',()=>basculer(true)));
 if(bulle){
  outils.append(icone('rond','plus','Nouvelle conversation',nouvelle),icone('rond','grand','Ouvrir en grand',()=>location.assign('/copilote')),icone('rond','fermer','Fermer',fermer));
  $('#ouvrir').onclick=()=>ouvrir();
 }
 $('.neuve').onclick=nouvelle;$('.souv').onclick=memoire;
 cop.addEventListener('click',e=>{if(e.target===cop&&cop.classList.contains('liste'))basculer(false)});
 racine.addEventListener('keydown',e=>{e.stopPropagation();if(e.key!=='Escape')return;
  if($('.voile'))$('.voile').remove();else if(cop.classList.contains('liste'))basculer(false);else if(bulle&&!cop.hidden)fermer()});
 champ.oninput=()=>{champ.style.height='auto';champ.style.height=Math.min(150,champ.scrollHeight)+'px'};
 champ.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();form.requestSubmit()}};
 form.onsubmit=e=>{e.preventDefault();if(occupe){arreter();return}demander(champ.value)};

 function basculer(oui){cop.classList.toggle('liste',oui);if(oui){lister();$('.neuve').focus()}}
 async function ouvrir(){
  cop.hidden=false;$('#ouvrir').hidden=true;hote.classList.add('ouverte');preparer();
  if(!charge)await afficher(conversation);champ.focus();bas()
 }
 function fermer(){cop.hidden=true;hote.classList.remove('ouverte');$('#ouvrir').hidden=false;$('#ouvrir').focus();article=null}
 const bas=()=>{fil.scrollTop=fil.scrollHeight};
 const pres=()=>fil.scrollHeight-fil.scrollTop-fil.clientHeight<140;

 function preparer(){
  etat();
  if(!chauffe){chauffe=true;api('prechauffer',{ok:1}).then(()=>setTimeout(etat,9000)).catch(()=>{})}
 }
 async function etat(){
  try{
   const d=await api('etat?page='+encodeURIComponent(location.pathname));
   $('.etat').className='etat '+(d.moteur.etat==='pret'?'pret':d.moteur.etat==='absent'?'absent':'');
   $('.etat span').textContent=d.moteur.etat==='absent'?'IA locale à installer':d.moteur.texte;
   return d
  }catch{$('.etat span').textContent='Tracker injoignable';return null}
 }

 async function accueil(){
  const d=await etat();if(fil.childElementCount)return;
  const b=el('div','accueil');b.append(el('h2','','Qu’est-ce qu’on décide ?'),el('p','','Parle comme à un associé. Je cherche dans ton carnet, tes filtres et le marché observé, puis je prépare les changements que tu valides.'));
  const g=el('div','idees');for(const t of d?.suggestions||[]){const x=el('button','',t);x.type='button';x.onclick=()=>demander(t);g.append(x)}
  b.append(g);fil.append(b)
 }
 function nouvelle(){
  if(occupe)return;conversation=null;article=null;memo.ecrire(CLE,null);cartes.clear();fil.replaceChildren();charge=true;basculer(false);accueil();lister();champ.focus()
 }
 async function afficher(id){
  charge=true;fil.replaceChildren();cartes.clear();
  if(id){
   try{
    const d=await api('conversation?id='+encodeURIComponent(id));conversation=id;memo.ecrire(CLE,id);
    for(const m of d.messages)if(m.role==='user')moi(m.texte);else{const l=lui();ecrire(l.texte,m.texte);poser(l.blocs,m.blocs)}
    fil.style.scrollBehavior='auto';requestAnimationFrame(()=>{bas();fil.style.scrollBehavior=''});return
   }catch{conversation=null;memo.ecrire(CLE,null)}
  }
  accueil()
 }
 async function lister(){
  try{
   const {conversations}=await api('conversations');convs.replaceChildren();
   if(!conversations.length)convs.append(el('p','vide','Tes conversations apparaîtront ici.'));
   let groupe='';const auj=new Date().toDateString(),hier=new Date(Date.now()-864e5).toDateString();
   for(const c of conversations){
    const j=new Date(c.maj),nom=j.toDateString()===auj?'Aujourd’hui':j.toDateString()===hier?'Hier':'Plus tôt';
    if(nom!==groupe){groupe=nom;convs.append(el('h4','',nom))}
    const l=el('div','conv'+(c.id===conversation?' la':'')),b=el('button','',c.titre||'Conversation');b.type='button';b.title=c.titre;
    b.onclick=()=>{if(!occupe){basculer(false);afficher(c.id).then(lister)}};
    l.append(b,icone('mini','crayon','Renommer',()=>renommer(l,c)),icone('mini','croix','Supprimer la conversation',ev=>supprimer(ev.currentTarget,c)));convs.append(l)
   }
  }catch{}
 }
 function renommer(l,c){
  const i=el('input');i.value=c.titre;i.maxLength=80;i.style.cssText='flex:1;min-width:0;padding:8px 10px;font-size:14px';i.setAttribute('aria-label','Nouveau titre');
  l.replaceChildren(i);i.focus();i.select();let fini=false;
  const fin=async ok=>{if(fini)return;fini=true;if(ok&&i.value.trim()&&i.value!==c.titre)await api('conversation',{id:c.id,operation:'renommer',titre:i.value}).catch(()=>{});lister()};
  i.onkeydown=e=>{if(e.key==='Enter')fin(true);if(e.key==='Escape'){e.stopPropagation();fin(false)}};i.onblur=()=>fin(true)
 }
 function supprimer(b,c){
  if(b.dataset.sur!=='1'){b.dataset.sur='1';b.innerHTML='';b.textContent='Oui ?';b.style.cssText='width:auto;padding:0 8px;color:#a32232;font-size:13px;opacity:1';b.setAttribute('aria-label','Confirmer la suppression');setTimeout(lister,4000);return}
  api('conversation',{id:c.id,operation:'supprimer'}).then(()=>{if(c.id===conversation)nouvelle();else lister()}).catch(()=>{})
 }

 async function memoire(){
  basculer(false);const v=el('div','voile'),p=el('div','panneau');p.setAttribute('role','dialog');p.setAttribute('aria-label','Mémoire du Copilote');v.append(p);cop.append(v);v.onclick=e=>{if(e.target===v)v.remove()};
  const dessiner=souvenirs=>{
   p.replaceChildren(el('h3','','Mémoire du Copilote'),el('p','','Ces préférences comptent dans toutes tes conversations. Elles restent sur ce Mac.'));
   const f=el('form'),i=el('input');i.placeholder='Ex. Je ne vends que du homme';i.maxLength=240;i.setAttribute('aria-label','Nouvelle préférence');const b=el('button','lien','Ajouter');f.append(i,b);p.append(f);
   f.onsubmit=async e=>{e.preventDefault();if(!i.value.trim())return;try{dessiner((await api('memoire',{operation:'ajouter',texte:i.value})).souvenirs)}catch(x){i.setCustomValidity(x.message);i.reportValidity();i.setCustomValidity('')}};
   if(!souvenirs.length)p.append(el('p','','Rien pour le moment.'));
   for(const s of souvenirs){const l=el('div','souvenir');l.append(el('span','',s.texte));const o=el('button','lien r','Oublier');o.type='button';o.onclick=async()=>dessiner((await api('memoire',{operation:'oublier',id:s.id})).souvenirs);l.append(o);p.append(l)}
   const z=el('button','lien','Fermer');z.type='button';z.onclick=()=>v.remove();p.append(z);i.focus()
  };
  try{dessiner((await api('memoire')).souvenirs)}catch{v.remove()}
 }

 function moi(t){fil.querySelector('.accueil')?.remove();const b=el('div','moi');b.append(el('p','',t));fil.append(b)}
 function lui(){const b=el('div','lui'),etape=el('div','etape'),texte=el('div','texte'),blocs=el('div','blocs');etape.hidden=true;etape.append(el('i'),el('span'));b.append(etape,texte,blocs);fil.append(b);return {b,etape,texte,blocs}}
 const dire=(l,t)=>{l.etape.hidden=!t;if(t)l.etape.lastChild.textContent=t+'…'};
 function envoyant(oui){occupe=oui;envoi.innerHTML=oui?ICONE.stop:ICONE.envoyer;envoi.setAttribute('aria-label',oui?'Arrêter la réponse':'Envoyer')}
 function arreter(){if(conversation)api('arret',{conversation}).catch(()=>{});coupe?.abort()}

 async function demander(question){
  question=question.trim();if(!question||occupe)return;
  champ.value='';champ.style.height='auto';fil.querySelectorAll('.suites').forEach(n=>n.remove());
  moi(question);const l=lui();dire(l,'Je lis ta demande');envoyant(true);bas();
  let texte='',fini=false,suivre=true;coupe=new AbortController();const signal=coupe.signal;
  const coller=f=>{suivre=pres();f();if(suivre)bas()};
  try{
   const r=await fetch('/api/copilote/message',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question,conversation,article,page:chemin()}),signal});
   if(!r.ok)throw Error((await r.json()).erreur||'Demande refusée');
   const lecteur=r.body.getReader(),dec=new TextDecoder();let reste='';
   for(;;){
    const {done,value}=await lecteur.read();if(done)break;
    reste+=dec.decode(value,{stream:true});const lignes=reste.split('\n');reste=lignes.pop();
    for(const brut of lignes){
     if(!brut)continue;const e=JSON.parse(brut);
     if(e.t==='debut'){conversation=e.v;memo.ecrire(CLE,e.v)}
     else if(e.t==='etape')dire(l,e.v);
     else if(e.t==='texte'){texte+=e.v;coller(()=>{dire(l,'');ecrire(l.texte,texte)})}
     else if(e.t==='reset'){texte='';l.texte.replaceChildren()}
     else if(e.t==='blocs')coller(()=>poser(l.blocs,e.v));
     else if(e.t==='erreur')throw Error(e.v);
     else if(e.t==='fin'){
      fini=true;
      coller(()=>{dire(l,'');ecrire(l.texte,e.v);poser(l.blocs,e.blocs);
       for(const [id,x] of Object.entries(e.etats||{}))actualiser(id,x);
       if(e.suggestions?.length){const s=el('div','suites');for(const t of e.suggestions){const b=el('button','',t);b.type='button';b.onclick=()=>demander(t);s.append(b)}l.b.append(s)}});
      if(e.navigation&&!champ.value){memo.ecrire('vt-cop-rouvrir',e.navigation);location.assign(e.navigation)}
     }
    }
   }
   if(!fini)throw Error('La réponse s’est interrompue. Rien n’a été modifié.')
  }catch(e){
   dire(l,'');
   if(e.name==='AbortError')l.texte.append(el('p','note','Réponse arrêtée.'));
   else ecrire(l.texte,(e.message==='Failed to fetch'||e.message==='Load failed')?'Le tracker ne répond pas. Vérifie qu’il est lancé.':e.message)
  }finally{envoyant(false);if(!bulle||cop.classList.contains('liste'))lister();etat();if(matchMedia('(pointer:fine)').matches)champ.focus()}
 }

 // ------------------------------------------------ blocs
 const lien=x=>{
  if(x.envoi){const b=el('button','',x.libelle);b.type='button';b.onclick=()=>demander(x.envoi);return b}
  const u=adresse(x.href);if(!u)return null;const a=el('a','',x.libelle);a.href=u.href;if(u.externe){a.target='_blank';a.rel='noopener noreferrer'}if(u.href.includes('export'))a.setAttribute('download','');return a
 };
 const rangee=(cls,xs)=>{const d=el('div',cls);d.append(...(xs||[]).map(lien).filter(Boolean));return d};
 const DESSIN={
  stats(b){const d=el('div','bloc stats');for(const c of b.cases){const s=el('div','stat '+(c.ton||''));s.append(el('span','',c.libelle),el('b','',c.valeur));if(c.detail)s.append(el('small','',c.detail));d.append(s)}return d},
  tableau(b){
   const d=el('div','bloc'),z=el('div','tab'),t=el('table'),h=el('tr');if(b.titre)d.append(el('h3','',b.titre));z.tabIndex=0;z.setAttribute('role','region');z.setAttribute('aria-label',b.titre||'Tableau');
   for(const c of b.colonnes){const x=el('th','',c);x.scope='col';h.append(x)}const th=el('thead');th.append(h);const tb=el('tbody');
   for(const l of b.lignes){const r=el('tr');for(const c of l)r.append(el('td',c.length>34?'long':'',c));tb.append(r)}t.append(th,tb);z.append(t);d.append(z);return d},
  barres(b){
   const d=el('div','bloc'),g=el('div','barres'),max=Math.max(1,...b.points.map(p=>Math.abs(p.valeur)));d.append(el('h3','',b.titre));
   for(const p of b.points){const l=el('div','barre'),z=el('div'),i=el('i',p.valeur<0?'moins':'');i.style.width=Math.abs(p.valeur)/max*100+'%';z.append(i);l.append(el('span','',p.nom),z,el('b','',p.texte));g.append(l)}d.append(g);return d},
  cartes(b){
   const d=el('div','bloc'),g=el('div','cartes');if(b.titre)d.append(el('h3','',b.titre));
   for(const c of b.cartes){
    const x=el('article','carte'),k=el('div','carte-corps'),t=el('div');
    if(/^https:\/\/[a-z0-9.-]+\.vinted\.(net|fr|com)\//.test(c.photo||'')){const i=el('img');i.src=c.photo;i.alt='';i.loading='lazy';i.referrerPolicy='no-referrer';i.onerror=()=>i.remove();x.append(i)}
    t.append(el('b','nom',c.titre));if(c.sous)t.append(el('span','sous',c.sous));k.append(t);
    if(c.etiquette)k.append(el('span','puce '+(c.ton||''),c.etiquette));
    const m=el('div','mesures');for(const [n,v] of c.mesures){const s=el('span','',n);s.append(el('strong','',v));m.append(s)}k.append(m);
    if(c.actions?.length)k.append(rangee('actions',c.actions));x.append(k);g.append(x)
   }d.append(g);return d},
  etapes(b){const d=el('div','bloc'),g=el('div','etapes');d.append(el('h3','',b.titre));b.etapes.forEach((e,i)=>{const t=el('div','tache');t.append(el('i','',i+1),el('b','',e.titre),el('p','',e.texte),rangee('liens',[e]));g.append(t)});d.append(g);return d},
  liens:b=>{const d=rangee('bloc liens',b.liens);return d},
  note:b=>el('p','note',b.texte),
  souvenir:b=>{const d=el('div','bloc liens');d.append(el('span','puce bon','Retenu : '+b.texte));const x=el('button','','Gérer la mémoire');x.type='button';x.onclick=memoire;d.append(x);return d},
  action(b){const d=el('div','prop bloc');d.dataset.id=b.id;(cartes.get(b.id)||cartes.set(b.id,[]).get(b.id)).push([d,b]);proposition(d,b);return d}
 };
 function poser(boite,blocs){for(const xs of cartes.values())for(let i=xs.length;i--;)if(boite.contains(xs[i][0]))xs.splice(i,1);boite.replaceChildren(...(blocs||[]).filter(b=>Object.hasOwn(DESSIN,b.type)).map(b=>DESSIN[b.type](b)))}
 function actualiser(id,x){for(const [d,b] of cartes.get(id)||[]){Object.assign(b,x);proposition(d,b)}}
 function proposition(d,b,avis){
  const a=b.apercu,attente=b.etat==='attente';d.replaceChildren();
  d.className='prop bloc'+(attente?a.danger?' danger':'':b.etat==='faite'?' faite':' close');
  const h=el('header');h.append(el('b','',a.titre),el('span','puce '+(b.etat==='faite'?'bon':attente?'moyen':''),{attente:'À confirmer',faite:'Enregistré',annulee:'Abandonné',remplacee:'Remplacé',defaite:'Annulé',perimee:'Non enregistré',encours:'En cours'}[b.etat]||''));d.append(h);
  if(a.lignes.length&&b.etat!=='remplacee'){const t=el('dl');for(const l of a.lignes){t.append(el('dt','',l[0]));const v=el('dd');if(l.length>2)v.append(el('s','',l[1]),document.createTextNode(l[2]));else v.textContent=l[1];t.append(v)}d.append(t)}
  if(attente&&a.alertes.length){const z=el('div','alertes');for(const t of a.alertes)z.append(el('p','',t));d.append(z)}
  const retour=avis||(attente?'':b.etat==='remplacee'?'':b.resultat);if(retour){const z=el('div','alertes');z.style.color=b.etat==='faite'?'#176247':'';z.setAttribute('role','status');z.append(el('p','',retour));d.append(z)}
  const f=el('footer');
  const agir=(cls,texte,op)=>{const x=el('button',cls,texte);x.type='button';x.onclick=async()=>{
   f.querySelectorAll('button').forEach(n=>n.disabled=true);
   try{const r=await api('action',{id:b.id,operation:op});actualiser(b.id,{etat:r.etat,resultat:r.message,annulable:!!r.annulable});if(!r.ok)proposition(d,b,r.message)}
   catch(e){proposition(d,b,e.message)}};return x};
  if(attente){f.append(agir('oui',a.bouton,'confirmer'),agir('non','Abandonner','annuler'));if(a.lien){const l=lien({libelle:'Ouvrir l’éditeur',href:a.lien});if(l)f.append(l)}}
  else if(b.etat==='faite'&&b.annulable)f.append(agir('non','Annuler ce changement','defaire'));
  if(f.childElementCount)d.append(f)
 }

 if(bulle){
  document.addEventListener('vt-question',async e=>{if(occupe)return;const id=String(e.detail);if(cop.hidden)await ouvrir();nouvelle();article=id;demander('Analyse cette annonce : je l’achète ou pas, et à quel prix maximum ?')});
  const ancre=()=>{if(location.hash==='#copilote')ouvrir()};addEventListener('hashchange',ancre);ancre();
  if(memo.lire('vt-cop-rouvrir')===chemin()){memo.ecrire('vt-cop-rouvrir',null);ouvrir()}
 }else{preparer();afficher(conversation);lister();
  const q=new URLSearchParams(location.search).get('q');if(q){history.replaceState(null,'','/copilote');demander(q)}}
}
const pageHote=document.getElementById('copilote-page'),bulleHote=document.getElementById('vt-copilot');
if(pageHote)monter(pageHote,'page');else if(bulleHote)monter(bulleHote,'bulle');
})();
