"""Copilote local. Classification par exemples, calculs du carnet et flux du jour."""
import re
import unicodedata
from datetime import date, timedelta
from collections import defaultdict

import carnet


def plain(value):
    raw = unicodedata.normalize("NFKD", value.casefold().replace("’", "'")).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", raw))


EXAMPLES = {
    "bilan": "bilan|mes ventes|benefice|benefices|profit|chiffre affaires|combien ai je gagne|combien j ai gagne|marge|panier moyen|mon ca|combien vendu|frais|boosts|resultats|revenus",
    "marques": "marques|marque rentable|classement des marques|top marques|marques rentables|quelles marques rapportent le plus|meilleure marque",
    "stock": "stock|invendus|capital immobilise|articles a publier|argent immobilise|articles en ligne|stock dormant|pieces a relancer",
    "flux": "pepites|bonnes affaires|quoi acheter|opportunites|flux direct|dernières annonces|que me conseilles tu d acheter|bons plans",
    "attente": "virement|virements|argent en attente|virements a recevoir|paiements en attente",
}


def features(text):
    return {f" {word} "[i:i+3] for word in plain(text).split() if len(word) >= 3
            for i in range(len(word))}


INDEX = [(key, features(sample)) for key, group in EXAMPLES.items() for sample in group.split("|")]


def classify(q):
    """Plus proche voisin sur trigrammes, avec rejet des correspondances faibles."""
    if re.search(r"\b(bilan|benefices?|panier|ventes?|profit|chiffre|marge)\b", q) and not re.search(r"\bmarques?\b", q):
        return "bilan"
    if re.search(r"\b(stock|invendus)\b", q):
        return "stock"
    if re.search(r"\b(pepites?|opportunites?)\b", q):
        return "flux"
    if re.search(r"\bmarques?\b", q):
        return "marques"
    if re.search(r"\bca\b", q) and len(q.split()) <= 2:
        return "bilan"
    terms = features(q)
    score, key = max((2 * len(terms & example) / (len(terms) + len(example)), key)
                     for key, example in INDEX)
    return key if score >= .48 else ""


def eur(value):
    return f"{value:,.2f} €".replace(",", " ").replace(".", ",")


def answer(con, question, previous="", period="", today=None):
    today = today or date.today()
    q = plain(question)
    dates = {
        "ce mois": (today.replace(day=1), today),
        "mois dernier": ((today.replace(day=1)-timedelta(days=1)).replace(day=1),
                         today.replace(day=1)-timedelta(days=1)),
        "cette semaine": (today-timedelta(days=today.weekday()), today),
        "aujourd hui": (today, today),
        "depuis le debut": (None, today),
    }
    for n in (7, 30, 90):
        dates[f"{n} jours"] = (today-timedelta(days=n-1), today)
    q = q.replace("derniers jours", "jours").replace("le mois dernier", "mois dernier")
    selected = next((p for p in dates if f" {p} " in f" {q} "), "")
    topic = q.replace(selected, "").strip() if selected else q
    key = classify(topic)
    if selected and topic in ("sur les", "et les", "", "et", "pour", "et pour", "sur", "et sur"):
        key = previous if previous in ("bilan", "marques") else "bilan"
    period = selected or (period if period in dates and q.startswith("et ") else "ce mois")
    result = {"topic": key, "period": period, "path": "/dashboard"}
    def reply(message):
        return dict(result, message=message)

    if re.search(r"\b(\d+|hier|demain|an|annee|janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre|precedent|derniere)\b", topic):
        return {"message": "Je peux analyser ce mois, le mois dernier, cette semaine, aujourd’hui, les 7, 30 ou 90 derniers jours ou tout depuis le début. Les budgets et simulations ne sont pas encore pris en charge."}
    if not key:
        return {"message": "Je peux faire ton bilan, classer tes marques, examiner ton stock, vérifier les virements en attente ou chercher des pépites. Essaie « Mon bilan sur 30 jours »."}
    if key == "flux":
        return {"topic": key, "path": "/feed", "message": "Sélection des dernières 24 h, avec au moins 5 ventes comparables. Vérifie le prix et la disponibilité avant achat."}
    if key == "attente":
        pending = [t for t in carnet.transfers(con) if not t["received_at"]]
        return reply(f"Virements en attente aujourd’hui · {len(pending)}\nTotal à recevoir · {eur(sum(t['amount'] for t in pending))}")
    if key == "stock":
        stock = [i for i in carnet.items(con) if i["status"] != "vendu"]
        known = [i["buy_price"] for i in stock if not i["buy_unknown"] and i["buy_price"] is not None]
        count = sum(i["status"] == "a_publier" for i in stock)
        return reply(f"Stock actuel · {len(stock)} articles\nÀ publier · {count}\nEn ligne · {len(stock)-count}\nCoûts connus · {eur(sum(known))}\nPrix d’achat manquants · {len(stock)-len(known)}")
    a, b = dates[period]
    start, end = a.isoformat() if a else None, b.isoformat()
    title = (f"Du {a:%d/%m/%y} au {b:%d/%m/%y}" if a else "Depuis le début")
    if key == "marques":
        totals = defaultdict(list)
        for i in carnet.items(con):
            p = carnet.profit(i)
            name = (i.get("brand") or "").strip().casefold()
            if name and p is not None and (start or "0") <= (i["sold_at"] or "") <= end:
                totals[name].append(p)
        if not totals:
            return reply(title + "\nAucune vente avec marque et coût connus.")
        top = sorted(totals, key=lambda brand: sum(totals[brand]), reverse=True)[:3]
        rows = [f"{k.title()} · {eur(sum(totals[k]))} ({len(totals[k])} vente(s))" for k in top]
        return reply(title + "\nBénéfice cumulé par marque\n" + "\n".join(rows) + "\nVentes avec marque et coût connus uniquement.")
    s = carnet.summary(con, start=start, end=end)
    if not s["n_ventes"]:
        return reply(title + "\nAucune vente datée sur cette période.")
    gain = eur(s["benefice"]) if s["inconnus"] < s["n_ventes"] else "indéterminé"
    return reply(f"{title} · {s['n_ventes']} vente(s)\nChiffre d’affaires · {eur(s['ca'])}\n"
                 f"Bénéfice sur coûts connus · {gain}\nPanier moyen · {eur(s['panier'])}\n"
                 f"Frais · {eur(s['frais'])}  /  Boosts · {eur(s['boosts'])}\n"
                 f"Ventes exclues du bénéfice · {s['inconnus']}")

def insights(con, question, cfg):
    from purchase import analysis
    from centre import money, status
    q = plain(question)
    if re.search(r"\b(securite|verrou|auto buy|autobuy|paiements bloques)\b", q):
        heading, detail, pending = status(con, cfg)
        return dict(message=f"{heading}\n{detail}\nDossiers à vérifier · {len(pending)}", path="/securite")
    if re.search(r"\b(relancer|dormant|ancien|immobilise|invendus)\b", q):
        stock = analysis.stock_report(carnet.items(con))
        lines = [f"Stock depuis au moins 30 jours · {len(stock['old'])}"]
        lines += [f"{name} · {age} jours" for age, name in stock["old"][:3]]
        if stock["total"]:
            lines.append("Capital immobilisé connu · " + money(stock["total"]))
            for brand,cost in stock["cost"].most_common(3):
                lines.append(f"{brand.title() or 'Marque inconnue'} · {money(cost)} ({cost/stock['total']:.0%})")
        if stock["missing"]:
            lines.append(f"{stock['missing']} coût(s) manquant(s)")
        return dict(message="\n".join(lines),path="/dashboard")
    if re.search(r"\b(pepites?|acheter|flux|bonnes affaires)\b", q) and re.search(r"\b(dollars?|usd|gbp|chf)\b|[$£]",question.lower()):
        return dict(message="Seuls les budgets en euros sont pris en charge.")
    if not re.search(r"\b(pepites?|bonnes affaires|quoi acheter|acheter avec|bons plans?|opportunites?|flux direct)\b", q) and classify(q)!="flux":
        return None
    numbers = re.findall(r"[0-9]+(?:[.,][0-9]+)?",question)
    budget = None
    if numbers:
        from purchase.safety import cents
        try:
            if len(numbers)!=1 or "-" in question or re.search(r"\b(jours?|mois|heures?|ventes?|articles?|dollars?)\b",q):
                raise ValueError()
            budget = cents(numbers[0].replace(",","."))
        except ValueError:
            return dict(message="Indique un seul plafond par article. Exemple · Quelles pépites avec 90 € ?")
    picks, refused, count = analysis.shortlist(con,cfg,budget)
    lines = [f"Sur les dernières 24 h · {len(picks)} piste(s) sur {count} annonces examinées (60 maximum)."]
    if budget:
        lines.append("Plafond estimé par article · "+money(budget))
    if refused:
        lines.extend(f"{reason} · {n}" for reason,n in refused.most_common(3))
    if picks:
        lines.append("Marge prudente sur les prix affichés, avant fiscalité et frais de revente. Vérifie le total sur Vinted.")
        if any(not p["shipping"] for p in picks[:3]):
            lines.append("Livraison comptée à 0 € dans tes réglages.")
    links = [dict(url=p["url"],label=f"{p['title']} · coût estimé {money(p['paid'])} · marge {money(p['gain'])} · {p['count']} ventes / {p['sellers']} vendeurs"+(" · plafond livré "+money(p["max_total"]) if p.get("max_total") is not None else "")) for p in picks[:3]]
    return dict(topic="flux",message="\n".join(lines),picks=links,path="/feed")


WIDGET = r"""
<div id="vt-copilot"></div>
<script>
(()=>{
 const root=document.getElementById('vt-copilot').attachShadow({mode:'open'});
 const avatar='<svg width="40" height="40" viewBox="0 0 48 48" aria-hidden="true"><path fill="#fff" d="M7 23Q7 11 22 11h4q15 0 15 12v4q0 11-14 11H17l-7 4 1-8q-4-3-4-11Z"/><rect x="12" y="18" width="24" height="14" rx="7" fill="#392f83"/><path stroke="#dbd6ff" stroke-width="3" stroke-linecap="round" d="M20 24v3m8-3v3"/><path fill="#ffe5a0" d="m36 1 2.2 6.1L44 9l-5.8 2L36 17l-2-6-6-2 6-2Z"/></svg>';
 root.innerHTML=`
 <style>
 :host{all:initial;font:14px/1.48 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#182132;position:fixed;right:24px;bottom:24px;z-index:90;--purple:var(--acc,#4e46a3)}
 *{box-sizing:border-box} [hidden]{display:none!important}
 button,input{font:inherit;color:inherit;border:0;background:none}button{cursor:pointer;padding:0}
 button:focus-visible,a:focus-visible{outline:3px solid #a798ff;outline-offset:2px}
 #launch,.face{display:grid;place-items:center;border-radius:50%;background:linear-gradient(140deg,#8175e3,#493fa3 70%)}
 #launch{width:58px;height:58px;box-shadow:0 6px 21px #34267744;border:2px solid white;transition:transform .18s}
 #launch:hover{transform:translateY(-3px)}
 #tip{position:absolute;bottom:73px;right:0;display:flex;align-items:center;gap:12px;padding:11px 12px 11px 17px;color:white;background:var(--purple);white-space:nowrap;box-shadow:0 6px 20px #2c235328;border-radius:15px 15px 4px 15px;font-weight:550}
 #tip:after{content:"";position:absolute;bottom:-7px;right:22px;border:8px solid transparent;border-top-color:var(--purple);border-bottom:0}
 .close{font-size:21px;width:28px;height:28px;line-height:1;border-radius:8px}.close:hover{background:#aaa2ec33}
 section{display:flex;flex-direction:column;background:white;border-radius:22px;overflow:hidden;border:1px solid #e3e1f1;width:min(385px,calc(100vw - 28px));height:min(558px,calc(100dvh - 48px));box-shadow:0 20px 70px #23195229,0 2px 9px #2319520d}
 header,form{display:flex;align-items:center;gap:11px}header{padding:16px 18px;border-bottom:1px solid #ebeaf4;background:linear-gradient(110deg,#f3f1ff,white)}
 .face{width:42px;height:42px}.face svg{width:32px}
 header>div{min-width:0}header small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}header b{display:block;font-size:16px;letter-spacing:-.4px}small{color:#626c82;font-size:12px}
 small:before{content:"";display:inline-block;width:7px;height:7px;background:#269269;border-radius:50%;margin-right:6px}
 #fresh{margin-left:auto;font-size:17px}#log{padding:20px;overflow:auto;flex:1;overscroll-behavior:contain}
 h3{margin:0 0 5px;font-size:19px;letter-spacing:-.5px}p{margin:0 0 16px;color:#536078}
 #choices{display:grid;gap:8px}
 #choices button{text-align:left;color:#41388c;border:1px solid #e4dff8;font-weight:550;border-radius:12px;padding:11px 14px}
 #choices button:hover{background:#f6f4ff}#choices button:after{content:"↗";float:right}
 article{white-space:pre-line;overflow-wrap:anywhere;padding:12px 14px;background:#f4f5f9;border-radius:3px 15px 15px;width:fit-content;margin:13px 0;line-height:1.6}
 .mine{margin-left:auto;background:var(--purple);color:white;border-radius:15px 3px 15px 15px;max-width:90%}
 a{display:block;color:#463d99;margin-top:8px;font-weight:600}
 form{border:1px solid #dcd9ed;margin:10px 15px 0;border-radius:15px;padding:6px 6px 6px 12px}
 form:focus-within{border-color:var(--purple);box-shadow:0 0 0 3px #efedfc}
 input{flex:1;min-width:0;outline:none}form button{width:36px;height:36px;border-radius:11px;background:var(--purple);color:white;font-size:21px}
 #photo{background:transparent;color:var(--purple);flex:none;font-size:19px;width:28px;display:grid;place-items:center}
 #talk{font-size:12px;padding:7px 9px;border-radius:12px;color:#41388c;background:#f1effd;white-space:nowrap;margin-left:auto}
 #talk[aria-pressed=true],.confirm{background:var(--purple);color:white}
 .verify{font-size:12px;margin:9px 0 0}.option.confirm{display:block;color:white;background:var(--purple)}
 #fresh{margin-left:0}form{gap:6px;padding-left:7px}
 #mic{flex:none;color:var(--purple);background:#f1effd;display:grid;place-items:center}
 #mic[aria-pressed=true]{color:white;background:#b82747}
 .option{display:inline-block;background:white;color:#41388c;border:1px solid #d5d1f6;border-radius:10px;padding:8px 11px;font-size:13px;font-weight:600;margin:8px 5px 0 0}
 .option:disabled{display:none}
 button:disabled{opacity:.55;cursor:wait}footer{text-align:center;color:#616c82;padding:9px 0 12px;font-size:11px}
 @media(max-width:640px){:host{right:14px;bottom:calc(76px + env(safe-area-inset-bottom))}section{height:min(540px,calc(100dvh - 100px - env(safe-area-inset-bottom)))}input{font-size:16px}#launch{width:52px;height:52px}}
 @media(max-width:650px){:host{bottom:calc(10px + env(safe-area-inset-bottom));right:14px}section{margin-bottom:62px}#tip{display:none}}
 @media(prefers-reduced-motion:reduce){#launch{transition:none}#launch:hover{transform:none}}
 @media(max-height:500px){:host{bottom:10px}section{height:calc(100dvh - 20px);margin-bottom:0}header{padding:7px 12px}footer{display:none}form{margin-bottom:8px}}
 </style>
 <div id="tip"><button id="ask">Besoin d’un coup de main ?</button><button class="close" id="hide" aria-label="Masquer le conseil">×</button></div>
 <button id="launch" aria-label="Ouvrir le copilote" aria-haspopup="dialog">${avatar}</button>
 <section hidden role="dialog" aria-label="Copilote du tracker">
 <header><span class="face">${avatar}</span><div><b>Copilote</b><small>Analyse locale</small></div><button id="talk" aria-pressed="false" title="Dicter et écouter plusieurs demandes de suite">Mains libres</button><button id="fresh" class="close" aria-label="Nouvelle conversation" title="Nouvelle conversation">↺</button><button id="close" class="close" aria-label="Fermer">×</button></header>
 <div id="log" role="log" aria-live="polite">
 <h3>On regarde quoi ensemble ?</h3><p>Parle-moi de tes ventes ou demande-moi de chercher une pièce, préparer un filtre ou ajouter un article au carnet.</p>
 <div id="choices"></div>
 </div>
 <form><button type="button" id="photo" aria-label="Analyser une photo" title="Analyser une photo"><svg width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" viewBox="0 0 24 24"><path d="M3 6h4l2-3h6l2 3h4v14H3Z"/><circle cx="12" cy="13" r="4"/></svg></button><button type="button" id="mic" aria-label="Dicter une demande" aria-pressed="false" title="Dicter en français"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5M9 22h6"/></svg></button><input aria-label="Ta question" placeholder="Pose une question…" maxlength="300" required autocomplete="off"><button type="submit" id="send" aria-label="Envoyer">↑</button></form>
 <input id="imageFile" type="file" accept="image/jpeg,image/png,image/webp" hidden>
 <footer>Micro local · Achats bloqués dans le chat</footer>
 </section>`
 const $=s=>root.querySelector(s), panel=$('section'), log=$('#log'), input=$('input');
 let topic='',period='',context={},busy=false,until=0;
 const memoryKey='vt.dialog.v2';
 let client='',ticket='',loop=false,turns=0,spoken=null,recover=null;
 let selectedPhoto=null;
 function newClient(){
   return window.crypto?.getRandomValues?Array.from(window.crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join(''):'';
 }
 client=newClient();
 if(client)try{
   const stored=JSON.parse(sessionStorage.getItem(memoryKey)||'null');
   if(stored?.until>Date.now()&&/^[a-f0-9]{32}$/.test(stored.client)){
     until=stored.until;client=stored.client;context=stored.context||{};topic=stored.topic||'';period=stored.period||'';
   }else sessionStorage.removeItem(memoryKey);
 }catch{}
 function remember(){
   until=Date.now()+1200000;
   if(!client)return;
   try{sessionStorage.setItem(memoryKey,JSON.stringify({client,context,topic,period,until}))}catch{}
 }
 function endLoop(){
   loop=false;turns=0;
   $('#talk').setAttribute('aria-pressed','false');$('#talk').textContent='Mains libres';
   if(spoken){spoken=null;window.speechSynthesis?.cancel()}
 }
 function announce(text){
   if(!loop||document.hidden||panel.hidden)return;
   const synth=window.speechSynthesis;
   const local=synth?.getVoices().find(v=>v.localService&&/^fr(-|_)/i.test(v.lang));
   if(!local||!window.SpeechSynthesisUtterance){
     endLoop();bubble('Aucune voix française locale disponible. Tu peux toujours utiliser le micro pour une demande.');return;
   }
   const u=new window.SpeechSynthesisUtterance(text.slice(0,800));
   u.lang=local.lang;u.voice=local;spoken=u;
   voiceLabel.textContent='Lecture · micro pour interrompre';
   u.onend=()=>{
     if(spoken!==u)return;
     spoken=null;
     if(!loop||document.hidden||panel.hidden||++turns>=10){endLoop();voiceStop();return}
     window.setTimeout(()=>{if(loop&&!busy&&!speech&&!waiting&&!document.hidden&&!panel.hidden)mic.click()},350);
   };
   u.onerror=()=>{if(spoken===u){endLoop();voiceStop()}};
   synth.speak(u);
 }
 function clearTicket(){ticket='';log.querySelectorAll('.confirm').forEach(el=>el.disabled=true)}
 function confirmation(box,data){
   const b=document.createElement('button');
   b.className='option confirm';b.textContent='Confirmer · '+data.code;
   b.onclick=()=>{if(ticket===data.ticket)ask('Confirme '+data.code)};
   const hint=document.createElement('div');
   hint.textContent='Pour valider dans les 3 minutes, dis « confirme '+data.code+' » ou utilise le bouton.';
   hint.className='verify';box.append(hint,b);
 }
 function option(box,label,handler){
   const b=document.createElement('button');b.className='option';b.textContent=label;b.onclick=handler;
   box.append(b);
 }
 function choosePhoto(){endLoop();voiceStop();$('#imageFile').click()}
 async function picture(src){
   if(busy)return;
   endLoop();voiceStop();clearTicket();
   busy=true;mic.disabled=$('#fresh').disabled=$('#send').disabled=$('#photo').disabled=true;
   const box=bubble('Analyse locale de la photo…');
   let url;
   try{
     const img=new Image();
     if(typeof src==='string'){
       const photoURL=new URL(src);
       if(photoURL.protocol!=='https:'||!/[.]vinted[.](net|fr|com)$/.test(photoURL.hostname))throw Error();
       img.crossOrigin='anonymous';img.referrerPolicy='no-referrer';img.src=photoURL.href;
     }else{
       if(!['image/png','image/jpeg','image/webp'].includes(src.type)||src.size>12*1024*1024)throw Error();
       img.src=url=URL.createObjectURL(src);
     }
     await img.decode();
     const canvas=document.createElement('canvas'),s=Math.min(1,896/Math.max(img.naturalWidth,img.naturalHeight));
     canvas.width=Math.max(1,Math.round(img.naturalWidth*s));canvas.height=Math.max(1,Math.round(img.naturalHeight*s));
     canvas.getContext('2d').drawImage(img,0,0,canvas.width,canvas.height);
     const image=canvas.toDataURL('image/jpeg',.80).split(',')[1];
     const response=await fetch('/api/copilot/photo',{method:'POST',headers:{'Content-Type':'application/json'},
       body:JSON.stringify({image,client}),signal:AbortSignal.timeout(70000)});
     if(!response.ok)throw Error();
     const data=await response.json();box.textContent=data.message;
     $('header small').textContent=data.engine==='vision'?'Gemma 3 · local':'Photo non analysée';
   }catch{
     box.textContent='Photo inaccessible ou trop grande. Choisis une image JPEG, PNG ou WebP de moins de 12 Mo.';
     option(box,'Choisir une photo',choosePhoto);
   }finally{
     if(url)URL.revokeObjectURL(url);
     busy=false;mic.disabled=$('#fresh').disabled=$('#send').disabled=$('#photo').disabled=false;
     log.scrollTop=log.scrollHeight;
   }
 }
 function scopeLabel(){
   const labels={sales:'Ventes',profit:'Bénéfice',revenue:'CA',basket:'Panier',stock:'Stock',draft:'À publier',listed:'En ligne',fees:'Frais',ratio:'Marge / CA',purchases:'Achats',summary:'Bilan'};
   if(!Object.hasOwn(labels,context.key))return '';
   const brand=Array.isArray(context.pair)?context.pair.join(' / '):(context.exclude?'hors '+context.brand:context.brand);
   return [labels[context.key],brand,context.product,context.period].filter(Boolean).join(' · ').slice(0,55)
 }
 const initial=topic?scopeLabel()||'Contexte conservé':'Analyse locale';
 if(topic)$('header small').textContent=initial;
 $('#fresh').onclick=()=>{
   if(busy)return;
   endLoop();voiceStop();clearTicket();topic=period='';context={};article=null;selectedPhoto=null;
   if(client)fetch('/api/copilot',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question:'Nouvelle conversation',client,mode:'reset'})}).catch(()=>{});
   client=newClient();remember();
   log.querySelectorAll('article').forEach(el=>el.remove());
   $('header small').textContent='Analyse locale';
   input.value='';input.placeholder='Pose une question…';input.focus();
 };
 const page=location.pathname;
 $('#tip').hidden=true;
 if(page==='/'){try{$('#tip').hidden=localStorage.getItem('vt-tip-off')==='1'}catch{}}
 $('#hide').onclick=()=>{$('#tip').hidden=true;try{localStorage.setItem('vt-tip-off','1')}catch{}};
 let article=null;
 const choices={
  '/':['Mes priorités','Mon bilan ce mois','Voir les pépites'],
  '/feed':['Voir les pépites','Mes meilleures marques sur 30 jours'],
  '/filters':['Quels filtres ajuster ?','Voir les pépites'],
  '/dashboard':['Quel stock relancer ?','Mes virements en attente','Mon bilan ce mois'],
  '/purchase':['Dernier incident','Sécurité des achats'],
  '/securite':['Sécurité des achats','Dernier incident']
 };
 const suggestions=page.startsWith('/opportunities')?['Quelles marques progressent ?','Voir les pépites']:choices[page]||choices['/'];
 for(const text of suggestions){const b=document.createElement('button');b.textContent=text;$('#choices').append(b)}
 document.addEventListener('vt-question',ev=>{
   if(busy)return;
   selectedPhoto=ev.detail?.photo||null;context={};topic=period='';until=0;article=String(ev.detail?.id??ev.detail);$('#launch').click();ask('Analyser cet article');
   input.placeholder='Ça vaut le coup à 75 € ?';
 });
 $('#launch').onclick=$('#ask').onclick=()=>{try{localStorage.setItem('vt-tip-off','1')}catch{}$('#tip').hidden=$('#launch').hidden=true;panel.hidden=false;input.focus()};
 $('#close').onclick=()=>{endLoop();voiceStop();article=null;selectedPhoto=null;input.placeholder="Pose une question…";panel.hidden=true;$('#launch').hidden=false;$('#launch').focus()};
 root.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Escape'&&!panel.hidden)$('#close').click()});
 function bubble(text,mine=false){
   const el=document.createElement('article');el.textContent=text;if(mine)el.className='mine';
   log.append(el);log.scrollTop=log.scrollHeight;return el;
 }
 async function ask(question){
   if(busy||!question.trim())return;
   if(until&&Date.now()>=until){
     context={};topic=period='';article=null;selectedPhoto=null;
     clearTicket();client=newClient();until=0;
     try{sessionStorage.removeItem(memoryKey)}catch{}
     $('header small').textContent='Analyse locale';
     bubble('Le contexte a expiré après 20 minutes. Précise à nouveau la période ou la marque.');
   }
   if(/^(?:stop|arrête|arrete|fin de conversation|coupe le micro)[.!?]?$/i.test(question.trim())){
     endLoop();voiceStop();return
   }
   if(selectedPhoto&&/^(?:analyse|regarde) (?:la|cette|les) photos?/i.test(question)){await picture(selectedPhoto);return}
   voiceStop();
   log.querySelectorAll('.option').forEach(el=>el.disabled=true);
   busy=true;mic.disabled=$('#fresh').disabled=$('#send').disabled=true;
   const confirming=/^(?:je )?confirme/i.test(question);
   bubble(confirming?'Confirmation':question,true);const box=bubble('Analyse en cours…');
   let say='';
   try{
     const r=await fetch('/api/copilot',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question,topic,period,article,context,client,ticket}),signal:AbortSignal.timeout(45000)});
     if(!r.ok)throw Error();
     const data=await r.json();box.textContent=data.message;
     if(!data.keep)clearTicket();
     if(data.ticket&&data.code){
       ticket=data.ticket;confirmation(box,data);
     }else if(data.keep&&recover){
       confirmation(box,recover);
     }
     if(!data.keep)recover=data.ticket?{ticket:data.ticket,code:data.code}:null;
     say=data.action?'':data.message+(data.ticket?' Pour valider, dis confirme suivi du code affiché.':'');
     if(data.choosePhoto)option(box,'Choisir une photo',choosePhoto);
     if(article&&selectedPhoto)option(box,'Examiner la photo',()=>picture(selectedPhoto));
     const modes={classic:'Mode classique',direct:'Calcul local',qwen:'Qwen3 · local',fallback:'IA indisponible · classique'};
     $('header small').textContent=modes[data.engine]||'Analyse locale';
     if(!data.clarify&&data.action?.kind!=='page'){
       context=data.context||{};topic=data.topic||'';period=data.period||'';
       if(data.path!=='/feed'){article=null;input.placeholder='Pose une question…'}
     }
     if(scopeLabel()&&!data.ticket)$('header small').textContent=scopeLabel();
     for(const label of (data.options||[]).slice(0,5)){
       const b=document.createElement('button');b.textContent=label;b.className='option';
       b.onclick=()=>ask(label);box.append(b);
     }
     remember();
     if(data.action){endLoop();navigate(data.action);}
     for(const item of data.picks||[]){
       const url=new URL(item.url);
       if(url.protocol!=='https:'||!['vinted.fr','www.vinted.fr'].includes(url.host)||!url.pathname.startsWith('/items/'))continue;
       const a=document.createElement('a');a.textContent=item.label;a.href=url.href;a.target='_blank';a.rel='noopener noreferrer';box.append(a);
     }
     const paths={'/filters':'Voir mes filtres →','/opportunities/marques':'Explorer les marques →','/feed':'Ouvrir le flux →','/dashboard':'Voir le carnet →','/securite':'Centre de sécurité →'};
     if(Object.hasOwn(paths,data.path)){
       const link=document.createElement('a');link.href=data.path;link.textContent=paths[data.path];box.append(link);
     }
   }catch{endLoop();clearTicket();box.textContent=confirming?'Confirmation non vérifiée. Vérifie les données avant toute nouvelle saisie.':'Analyse indisponible. Vérifie que le tracker est lancé et réessaie.'}
   finally{busy=false;mic.disabled=$('#fresh').disabled=$('#send').disabled=false;log.scrollTop=log.scrollHeight;if(say)announce(say)}
 }
 $('#choices').onclick=e=>{if(!busy&&e.target.matches('button')){context={};topic=period='';article=null;ask(e.target.textContent)}};
 $('form').onsubmit=e=>{e.preventDefault();if(!busy&&input.value.trim()){ask(input.value);input.value=''}};
 const pages={purchase:'/purchase',home:'/',feed:'/feed',filters:'/filters',explore:'/opportunities/marques',
   niches:'/opportunities/niches',models:'/opportunities/sellers?vue=pieces',
   sellers:'/opportunities/sellers',categories:'/opportunities/categories',favorites:'/opportunities/favorites',
   stock:'/dashboard?tab=stock',sales:'/dashboard?tab=ventes',ledger:'/dashboard',transfers:'/dashboard?tab=virements',
   boosts:'/dashboard?tab=boost',settings:'/settings',security:'/securite'};
 const destinations={simulation:'/purchase',search:'/feed',item:'/dashboard',filter:'/filters/new',transfer:pages.transfers};
 const transferKey='vt.copilote.trajet';
 let changed=false;
 document.addEventListener('input',ev=>{
   if(ev.isTrusted && ev.target.closest?.('form[method="post"]'))changed=true;
 },true);
 function fill(el,val){
   if(!el||typeof val!=='string'||val.length>200)return;
   el.value=val;
   el.dispatchEvent(new Event('input',{bubbles:true}));
 }
 function applyAction(action){
   const f=action.fields;
   if(!f||typeof f!=='object')return false;
   if(action.kind==='simulation'){
     const mode=document.getElementById('r_mode'),name=document.getElementById('r_name'),keywords=document.getElementById('r_keywords');
     if(!mode||!name||!keywords||name.value||keywords.value||mode.value!=='dry_run')return false;
     document.getElementById('creation').open=true;
     fill(name,f.keywords);fill(keywords,f.keywords);fill(document.getElementById('r_price'),f.cap);
     $('#close').click();name.focus();changed=true;return true;
   }
   if(action.kind==='search'){
     const query=document.getElementById('work-query');
     if(!query)return false;
     fill(query,f.query);
     fill(document.getElementById('work-budget'),f.budget||'');
     fill(document.getElementById('work-min'),f.min_gain||'');
     if(f.min_gain)document.getElementById('work-min')?.closest('details')?.setAttribute('open','');
     context={key:'brouillon',kind:'search',fields:f};remember();
     return true;
   }
   if(action.kind==='filter'){
     const el=document.querySelector('form#ff[action="/filters/save"]');
     if(!el||el.elements.editing?.value||el.elements.search_text.value||el.elements.name.value)return false;
     fill(el.elements.name,f.search_text);
     fill(el.elements.search_text,f.search_text);
     fill(el.elements.price_to,f.price_to);
     el.elements.search_text.focus();
   }else if(action.kind==='item'){
     const el=document.querySelector('form#itemform[action="/carnet/item"]');
     if(!el||el.closest('dialog')?.open||!f.name)return false;
     document.getElementById('additem').click();
     if(!el.closest('dialog')?.open||el.elements.id.value)return false;
     for(const k of ['name','buy_price','sale_price','fees','sold_at','added_at','brand','boost_paid'])fill(el.elements[k],f[k]);
     if(['aucun','reel'].includes(f.boost_mode))fill(el.elements.boost_mode,f.boost_mode);
     el.elements.buy_unknown.checked=!f.buy_price;
     if(f.sale_price)el.elements.status.value='vendu';
     el.elements.name.focus();
   }else if(action.kind==='transfer'){
     const el=document.querySelector('form[action="/carnet/transfer"]');
     if(!el||el.elements.amount.value)return false;
     fill(el.elements.amount,f.amount);
     fill(el.elements.date,f.date);
     el.elements.amount.focus();
   }else return false;
   $('#close').click();
   changed=true;
   return true;
 }
 function navigate(action){
   if(changed||document.querySelector('dialog[open]')){
     bubble('Termine le formulaire déjà ouvert pour éviter de perdre tes modifications.');return;
   }
   if(action.kind==='page'){
     if(Object.hasOwn(pages,action.view))location.assign(pages[action.view]);
     return;
   }
   if(!Object.hasOwn(destinations,action.kind))return;
   const dest=destinations[action.kind];
   if(location.pathname+location.search===dest){
     if(!applyAction(action))bubble('Je ne peux pas remplir ce formulaire sans risquer de remplacer ta saisie.');
     return;
   }
   try{
     sessionStorage.setItem(transferKey,JSON.stringify({action,until:Date.now()+30000}));
     location.assign(dest);
   }catch{bubble('Le navigateur bloque le transfert du brouillon entre les pages.')}
 }
 function resume(){
   try{
     const raw=sessionStorage.getItem(transferKey);
     if(!raw)return;
     sessionStorage.removeItem(transferKey);
     const {action,until}=JSON.parse(raw);
     if(until<Date.now()||!Object.hasOwn(destinations,action.kind)||destinations[action.kind]!==location.pathname+location.search)return;
     if(!applyAction(action)){
       $('#launch').click();bubble('Le formulaire n’est pas disponible ou contient déjà des données.');
     }
   }catch{}
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',resume,{once:true});else resume();
 let speech=null, waiting=false, voiceToken=0;
 const mic=$('#mic'),voiceLabel=$('footer'),voiceDefault=voiceLabel.textContent;
 function voiceStop(){
   voiceToken++;waiting=false;
   const prior=speech;speech=null;
   if(prior)prior.abort();
   mic.setAttribute('aria-pressed','false');
   voiceLabel.textContent=voiceDefault;
 }
 function voiceFallback(){
   endLoop();voiceStop();
   input.focus();
   bubble('La reconnaissance locale du français est indisponible ici. Tu peux dicter dans le champ avec la dictée de ton clavier, puis envoyer.');
 }
 mic.onclick=async()=>{
   if(spoken){spoken=null;window.speechSynthesis?.cancel()}
   if(speech||waiting){endLoop();voiceStop();return}
   if(busy)return;
   const Speech=window.SpeechRecognition||window.webkitSpeechRecognition;
   if(!Speech||!('processLocally' in Speech.prototype)||typeof Speech.available!=='function')return voiceFallback();
   const token=++voiceToken;
   const settings={langs:['fr-FR'],processLocally:true};
   waiting=true;voiceLabel.textContent='Vérification du français sur cet appareil…';
   try{
     const status=await Speech.available(settings);
     if(token!==voiceToken)return;
     if(status==='downloadable'&&typeof Speech.install==='function'){
       endLoop();voiceStop();
       const line=bubble('Le module français du navigateur est nécessaire pour dicter sur cet appareil.');
       const b=document.createElement('button');b.className='option';b.textContent='Installer le français';
       b.onclick=async()=>{
         b.disabled=true;
         try{line.textContent=await Speech.install(settings)?'Français installé. Appuie sur le micro.':'Installation indisponible.'}
         catch{line.textContent='Installation impossible sur ce navigateur.'}
       };
       line.append(b);return;
     }
     if(status!=='available')return voiceFallback();
     const r=new Speech();
     r.processLocally=true;
     if(r.processLocally!==true)return voiceFallback();
     r.lang='fr-FR';r.continuous=false;r.interimResults=false;
     speech=r;waiting=false;mic.setAttribute('aria-pressed','true');
     voiceLabel.textContent='Je t’écoute · appuie pour annuler';
     r.onresult=ev=>{
       if(token!==voiceToken)return;
       const t=ev.results[0]?.[0]?.transcript?.trim();voiceStop();
       if(!t)return;
       if(t.length>300){bubble('Ta demande dépasse 300 caractères. Peux-tu la raccourcir ?');return}
       if(input.value.trim()){input.value=(input.value+' '+t).slice(0,300);input.focus();return}
       ask(t);
     };
     r.onerror=ev=>{
       if(token!==voiceToken)return;
       endLoop();voiceStop();
       bubble(ev.error==='not-allowed'?'Autorise le micro pour dicter ou écris ta demande.':'Je n’ai pas entendu la demande. Réessaie ou écris-la.');
     };
     r.onend=()=>{if(token===voiceToken){endLoop();voiceStop()}};
     r.start();
   }catch{if(token===voiceToken)voiceFallback()}
 };
 document.addEventListener('visibilitychange',()=>{if(document.hidden){endLoop();voiceStop()}});
 $('#talk').onclick=()=>{
   if(loop){endLoop();voiceStop();return}
   if(busy)return;
   voiceStop();loop=true;turns=0;
   $('#talk').setAttribute('aria-pressed','true');$('#talk').textContent='Arrêter';
   window.speechSynthesis?.getVoices();mic.click();
 };
 $('#photo').onclick=()=>{if(selectedPhoto)picture(selectedPhoto);else choosePhoto()};
 $('#imageFile').onchange=ev=>{const f=ev.target.files?.[0];ev.target.value='';if(f)picture(f)};
 if(client&&page==='/'){
   (async()=>{
     try{
       const key='vt.brief.day',day=new Date().toDateString();
       if(sessionStorage.getItem(key)===day)return;
       const res=await fetch('/api/copilot',{method:'POST',headers:{'Content-Type':'application/json'},
         body:JSON.stringify({mode:'briefing',question:'Mon briefing',client})});
       if(!res.ok)return;
       const data=await res.json();
       if(!data.message||busy||!panel.hidden)return;
       sessionStorage.setItem(key,day);
       const b=document.createElement('button');b.textContent=data.message;b.onclick=()=>ask('Mon briefing');
       $('#choices').prepend(b);
       if(!$('#tip').hidden)$('#ask').textContent='Une priorité à voir';
     }catch{}
   })();
 }
})();
</script>"""
