"""Copilote local. Classification par exemples, calculs du carnet et flux du jour."""
import re
import calendar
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


MONTHS = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()


def compare(con, periods):
    summaries = []
    lines = []
    for a,b in periods:
        s = carnet.summary(con,start=a.isoformat(),end=b.isoformat())
        summaries.append(s)
        known = s["n_ventes"] - s["inconnus"]
        gain = eur(s["benefice"]) if known else "indéterminé"
        lines.append(f"{a:%d/%m/%y} – {b:%d/%m/%y}\n{s['n_ventes']} ventes · CA {eur(s['ca'])} · bénéfice {gain} ({known} coûts connus)")
    current,old = summaries
    days = [(b-a).days for a,b in periods]
    if days[0]!=days[1]:
        lines.append("Les périodes n’ont pas la même durée.")
    if all(s["n_ventes"] and not s["inconnus"] for s in summaries):
        diff = current["benefice"]-old["benefice"]
        avg,base = (s["benefice"]/s["n_ventes"] for s in summaries)
        volume = (current["n_ventes"]-old["n_ventes"])*base
        lines.append(f"Écart de bénéfice de la première période par rapport à la seconde · {eur(diff)}\n"
                     f"Effet du nombre de ventes à bénéfice moyen inchangé · {eur(volume)}\n"
                     f"Effet du bénéfice moyen par pièce · {eur(diff-volume)} ({eur(avg)} contre {eur(base)})")
        if current["n_ventes"]<old["n_ventes"] and avg>=base:
            lines.append("Tu vends moins de pièces, mais chacune rapporte autant ou plus. Travaille en priorité le volume de ventes avant de réduire tes prix.")
        elif avg<base:
            lines.append("Le bénéfice moyen par pièce a diminué. Compare tes coûts d’achat et de boost sur les deux périodes.")
    else:
        lines.append("Pour isoler l’effet du volume et de la marge, il faut des ventes avec tous leurs coûts sur les deux périodes.")
    return dict(topic="bilan",path="/dashboard",message="\n\n".join(lines))


def brand_report(con, start, end):
    """Séparer les marques saisies des mentions probables. Ne jamais modifier les articles."""
    known, inferred = defaultdict(list), defaultdict(list)
    candidates = None
    skipped = 0
    for i in carnet.items(con):
        if i["status"]!="vendu" or not (start or "0") <= (i["sold_at"] or "") <= end:
            continue
        profit = carnet.profit(i)
        if profit is None:
            skipped+=1
            continue
        brand=(i.get("brand") or "").strip().casefold()
        if brand and plain(brand)!="sans marque":
            known[brand].append(profit)
            continue
        if candidates is None:
            candidates={}
            if con.execute("SELECT 1 FROM sqlite_master WHERE name='ref_labels'").fetchone():
                for label,n in con.execute("SELECT name,n FROM ref_labels WHERE kind='brand' AND n>=5"):
                    key=plain(label)
                    if len(key)>=5 and key not in {"sans marque","vintage","cuir","leather","original","shearling","jeans","marron","collection","classic","design","streetwear","fashion","paris","italy","homme","femme","blouson","manteau","veste","bombardier","bomber","military","sport","denim","black","brown"}:
                        candidates[key]=label
        words=plain(i["name"]).split()
        found={" ".join(words[j:j+size]) for j in range(len(words)) for size in range(1,6)} & candidates.keys()
        found={name for name in found if not any(" "+name+" " in " "+other+" " for other in found-{name})}
        if len(found)==1 and not set(words)&{"style","inspire","inspiration","like","type","genre","facon","imitation"}:
            inferred[candidates[found.pop()]].append(profit)
        else:
            skipped+=1
    sections=[]
    for group,heading in ((known,"Bénéfice cumulé par marque renseignée"),(inferred,"Bénéfice par marque probable · titres à vérifier")):
        if group:
            top=sorted(group,key=lambda k:sum(group[k]),reverse=True)[:3]
            sections.append(heading+"\n"+"\n".join(f"{k.title()} · {eur(sum(group[k]))} ({len(group[k])} vente(s))" for k in top))
    if not sections:
        return "Aucune vente avec marque identifiable et coût connu."
    if skipped:
        sections.append(f"{skipped} vente(s) exclue(s) faute de coût connu ou de marque identifiable.")
    return "\n\n".join(sections)


def answer(con, question, previous="", period="", today=None, forced=""):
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
    yesterday = today-timedelta(days=1)
    monday = today-timedelta(days=today.weekday())
    dates["hier"] = (yesterday,yesterday)
    dates["semaine derniere"] = (monday-timedelta(days=7),monday-timedelta(days=1))
    q=q.replace("la semaine derniere","semaine derniere").replace("aujourdhui","aujourd hui")
    for n in (7, 14, 30, 60, 90):
        dates[f"{n} jours"] = (today-timedelta(days=n-1), today)
    q = q.replace("derniers jours", "jours").replace("le mois dernier", "mois dernier")
    q=q.replace("ce mois ci","ce mois").replace("cette annee","annee en cours")
    dates["annee en cours"]=(today.replace(month=1,day=1),today)
    for name in MONTHS:
        match=re.search(r"\b"+name+r"(?: (20\d\d))?\b",q)
        if match:
            month=MONTHS.index(name)+1
            year=int(match[1]) if match[1] else today.year-int(month>today.month)
            dates[match[0]]=(date(year,month,1),min(today,date(year,month,calendar.monthrange(year,month)[1])))
    spans=[k for k in dates if f" {k} " in f" {q} "]
    if any(dates[k][0] and dates[k][0]>today for k in spans):
        return {"message":"Le carnet ne contient pas de ventes futures."}
    if len(spans)>1:
        if len(spans)==2 and "depuis le debut" not in spans:
            return compare(con,[dates[k] for k in sorted(spans,key=q.index)])
        return {"message":"Choisis deux périodes à comparer."}
    if re.search(r"\b(compare|comparaison|progression|evolution|gagner? moins|gagner? plus|mes benefices baissent)\b",q):
        if not spans or spans==["ce mois"]:
            a,b=dates["mois dernier"]
            return compare(con,[dates["ce mois"],(a,min(b,a+timedelta(days=today.day-1)))])
        a,b=dates[spans[0]]
        if a:
            return compare(con,[(a,b),(a-(b-a)-timedelta(days=1),a-timedelta(days=1))])
    selected = next((p for p in dates if f" {p} " in f" {q} "), "")
    topic = q.replace(selected, "").strip() if selected else q
    key = forced or classify(topic)
    if not key and re.search(r"\b(gagne|gagner|vendu|fait|rapporte|encaisse)\b",topic):
        key = "bilan"
    if selected and topic in ("sur les", "et les", "", "et", "pour", "et pour", "sur", "et sur"):
        key = previous if previous in ("bilan", "marques") else "bilan"
    if not selected and q.startswith("et ") and period.split(" ")[0] in MONTHS and period not in dates:
        if re.fullmatch(r"[a-z]+(?: 20\d\d)?",period):
            return answer(con,question+" "+period,previous,"",today,forced)
    period = selected or (period if period in dates and q.startswith("et ") else "ce mois")
    result = {"topic": key, "period": period, "path": "/dashboard"}
    def reply(message):
        return dict(result, message=message)

    if re.search(r"\b(\d+|hier|demain|an|annee|janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre|precedent|derniere)\b", topic):
        return {"message": "Je peux analyser ce mois, le mois dernier, cette semaine, aujourd’hui, les 7, 30 ou 90 derniers jours ou tout depuis le début. Tu peux aussi indiquer un mois comme novembre 2026."}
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
        return reply(title+"\n"+brand_report(con,start,end))
    s = carnet.summary(con, start=start, end=end)
    purchases=f"Achats enregistrés · {s['n_achats']} pour {eur(s['achats'])} de coûts connus"
    if not s["n_ventes"]:
        return reply(title + "\nAucune vente datée sur cette période.\n"+purchases)
    gain = eur(s["benefice"]) if s["inconnus"] < s["n_ventes"] else "indéterminé"
    known=s["n_ventes"]-s["inconnus"]
    detail=f"Bénéfice moyen par pièce · {eur(s['benefice']/known)}" if known else ""
    if s["ca_connu"]>0:
        detail+=f" · {s['benefice']/s['ca_connu']:.1%} du CA à coûts connus".replace(".",",")
    return reply(f"{title} · {s['n_ventes']} vente(s)\nChiffre d’affaires · {eur(s['ca'])}\n"
                 f"Bénéfice sur coûts connus · {gain}\nPanier moyen · {eur(s['panier'])}\n"
                 f"Frais · {eur(s['frais'])}  /  Boosts · {eur(s['boosts'])}\n"
                 f"Ventes exclues du bénéfice · {s['inconnus']}\n{detail}\n{purchases}")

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
 section{display:flex;flex-direction:column;background:white;border-radius:22px;overflow:hidden;border:1px solid #e3e1f1;width:min(448px,calc(100vw - 28px));height:min(675px,calc(100dvh - 48px));box-shadow:0 20px 70px #23195229,0 2px 9px #2319520d}
 header,form{display:flex;align-items:center;gap:11px}header{padding:16px 18px;border-bottom:1px solid #ebeaf4;background:linear-gradient(110deg,#f3f1ff,white)}
 .face{width:42px;height:42px}.face svg{width:32px}
 header b{display:block;font-size:16px;letter-spacing:-.4px}small{color:#626c82;font-size:12px}
 small:before{content:"";display:inline-block;width:7px;height:7px;background:#269269;border-radius:50%;margin-right:6px}
 #fresh{margin-left:auto;font-size:12px;color:#473b94;padding:6px;border:1px solid #dcd9ed;border-radius:6px}#log{padding:20px;overflow:auto;flex:1;overscroll-behavior:contain}
 h3{margin:0 0 5px;font-size:19px;letter-spacing:-.5px}p{margin:0 0 16px;color:#536078}
 .follow{display:flex;flex-wrap:wrap;gap:6px;margin-top:12px}
 .follow button{color:var(--purple);background:white;padding:6px 9px;border-radius:6px;border:1px solid #dcd9ed;font-size:12px}
 #choices{display:grid;gap:8px}
 #log:has(article) :is(#choices,h3,p){display:none}
 .pick{background:white;border:1px solid #dedcec;border-radius:10px;padding:12px;margin:12px 0 4px;line-height:1.45}
 .pick b{display:block;color:#222044;font-size:15px}
 .pick div{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;padding:10px 0}
 .pick strong{display:block;font-size:14px;color:#221f3c;font-variant-numeric:tabular-nums}
 .pick span,.note{display:block;font-size:12px;color:#505775}
 .pick span:last-child strong{color:#176247}
 .pick span:last-child strong.loss{color:#a32232}
 .pick a{border-top:1px solid #eeeaf6;padding-top:8px;font-size:13px}
 .confirm{background:var(--purple);padding:9px 13px;border-radius:7px;display:block;margin:10px 0;color:white}
 .follow button:hover{background:#eeeafd}
 #choices button:first-child{background:#f4f2ff;color:#3e3387}
 article:has(.pick){background:#f4f3fa;width:100%}
 #choices button{text-align:left;color:#41388c;border:1px solid #e4dff8;font-weight:550;border-radius:12px;padding:11px 14px}
 #choices button:hover{background:#f6f4ff}#choices button:after{content:"↗";float:right}
 article{white-space:pre-line;overflow-wrap:anywhere;padding:12px 14px;background:#f4f5f9;border-radius:3px 15px 15px;width:fit-content;margin:13px 0;line-height:1.6}
 .mine{margin-left:auto;background:var(--purple);color:white;border-radius:15px 3px 15px 15px;max-width:90%}
 a{display:block;color:#463d99;margin-top:8px;font-weight:600}
 form{border:1px solid #dcd9ed;margin:10px 15px 0;border-radius:15px;padding:6px 6px 6px 12px}
 form:focus-within{border-color:var(--purple);box-shadow:0 0 0 3px #efedfc}
 input{flex:1;min-width:0;outline:none}form button{width:36px;height:36px;border-radius:11px;background:var(--purple);color:white;font-size:21px}
 button:disabled{opacity:.55;cursor:wait}footer{text-align:center;color:#616c82;padding:9px 0 12px;font-size:11px}
 @media(max-width:640px){:host{right:14px;bottom:calc(76px + env(safe-area-inset-bottom))}section{height:min(540px,calc(100dvh - 100px - env(safe-area-inset-bottom)))}input{font-size:16px}#launch{width:52px;height:52px}}
 @media(max-width:650px){:host{bottom:calc(10px + env(safe-area-inset-bottom));right:14px}section{margin-bottom:62px}#tip{display:none}}
 @media(prefers-reduced-motion:reduce){#launch{transition:none}#launch:hover{transform:none}}
 @media(max-height:500px){:host{bottom:10px}section{height:calc(100dvh - 20px);margin-bottom:0}header{padding:7px 12px}footer{display:none}form{margin-bottom:8px}}
 </style>
 <div id="tip"><button id="ask">Besoin d’un coup de main ?</button><button class="close" id="hide" aria-label="Masquer le conseil">×</button></div>
 <button id="launch" aria-label="Ouvrir le copilote" aria-haspopup="dialog">${avatar}</button>
 <section hidden role="dialog" aria-label="Copilote du tracker">
 <header><span class="face">${avatar}</span><div><b>Copilote</b><small>Analyse locale</small></div><button id="fresh" aria-label="Nouvelle discussion">Nouveau</button><button id="close" class="close" aria-label="Fermer">×</button></header>
 <div id="log" role="log" aria-live="polite">
 <h3>Quelle décision veux-tu prendre ?</h3><p>Donne un budget, une pièce ou un objectif. Je consulte tes données sur ce Mac.</p>
 <div id="choices"></div>
 </div>
 <form><input aria-label="Ta question" placeholder="Pose une question…" maxlength="300" required autocomplete="off"><button aria-label="Envoyer">↑</button></form>
 <footer>Sur ce Mac · Changement de filtre sur confirmation</footer>
 </section>`
 const $=s=>root.querySelector(s), panel=$('section'), log=$('#log'), input=$('input');
 let topic='',period='',busy=false,context={},history=[];
 const page=location.pathname;
 const storage='vt-conversation-v3';
 const turns=[];
 function resetChat(){
   article=null;context={};topic=period='';history=[];turns.length=0;
   log.querySelectorAll('article').forEach(el=>el.remove());
   $('header small').textContent='Analyse locale';
   input.value='';input.placeholder='Pose une question…';
   try{sessionStorage.removeItem(storage)}catch{}
 }
 let edited=false;
 document.addEventListener('input',e=>{if(e.target.closest?.('form'))edited=true});
 $('#fresh').onclick=()=>{if(!busy){resetChat();input.focus()}};

 $('#tip').hidden=true;
 if(page==='/'){try{$('#tip').hidden=localStorage.getItem('vt-tip-off')==='1'}catch{}}
 $('#hide').onclick=()=>{$('#tip').hidden=true;try{localStorage.setItem('vt-tip-off','1')}catch{}};
 let article=null;
 const choices={
  '/':['Comment faire 3 000 € ?', 'Achat 40 €, revente 90 €, frais 5 €','Mon bilan ce mois','Comment négocier un prix ?','Voir les pépites'],
  '/feed':['Voir les pépites','Mes meilleures marques sur 30 jours'],
  '/filters':['Quels filtres ajuster ?','Voir les pépites'],
  '/dashboard':['Quel stock relancer ?','Mes virements en attente','Mon bilan ce mois'],
  '/purchase':['Dernier incident','Sécurité des achats'],
  '/securite':['Sécurité des achats','Dernier incident']
 };
 choices['/settings']=['À quoi sert cette page ?','Mes notifications sont-elles actives ?'];
 choices['/dashboard'].push('Comment augmenter mon bénéfice ?');
 const suggestions=page.startsWith('/opportunities')?['Quelle marque se vend le mieux ?','Meilleure catégorie en ce moment','Quelles niches en ce moment ?','Quelles marques progressent ?']:choices[page]||choices['/'];
 for(const text of ['Quoi acheter cette semaine ?',...suggestions.slice(0,3),'Mes filtres actifs','Que peux-tu faire ?']){const b=document.createElement('button');b.textContent=text;$('#choices').append(b)}
 document.addEventListener('vt-question',ev=>{
   if(busy)return;resetChat();article=String(ev.detail);$('#launch').click();ask('Analyser cet article');
   input.placeholder='Ça vaut le coup à 75 € ?';
 });
 $('#launch').onclick=$('#ask').onclick=()=>{try{localStorage.setItem('vt-tip-off','1')}catch{}$('#tip').hidden=$('#launch').hidden=true;panel.hidden=false;log.scrollTop=log.scrollHeight;input.focus()};
 $('#close').onclick=()=>{article=null;input.placeholder="Pose une question…";panel.hidden=true;$('#launch').hidden=false;$('#launch').focus()};
 root.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Escape'&&!panel.hidden)$('#close').click()});
 function bubble(text,mine=false){
   const el=document.createElement('article');el.textContent=text;if(mine)el.className='mine';
   log.append(el);log.scrollTop=log.scrollHeight;return el;
 }
 try{
   const saved=JSON.parse(sessionStorage.getItem(storage));
   if(saved&&Date.now()-saved.at<3600000&&Array.isArray(saved.turns)){
     topic=saved.topic;period=saved.period;context=saved.context;
     for(const pair of saved.turns.slice(-4)){
       if(typeof pair.q!=='string'||typeof pair.a!=='string')continue;
       turns.push(pair);bubble(pair.q,true);const el=bubble(pair.a);if(pair.cards)showCards(el,pair.cards,pair.footnote);
     }
     history=turns.slice(-3).map(t=>t.q+' → '+t.a.slice(0,200));
   }
   if(sessionStorage.getItem('vt-open-copilot')===location.pathname+location.search){
     sessionStorage.removeItem('vt-open-copilot');
     $('#launch').click()
   }
 }catch{resetChat()}
 function openFromHash(){if(location.hash==='#copilote')$('#launch').click()}
 window.addEventListener('hashchange',openFromHash);
 openFromHash();
 function addLink(box,label,path){
   const a=document.createElement('a');a.textContent=label;a.href=path;box.append(a)
 }
 function showCards(box,cards,footnote){
   for(const c of cards){
     const card=document.createElement('div');card.className='pick';
     const title=document.createElement('b');title.textContent=c.name;card.append(title);
     const stats=document.createElement('div');
     for(const [label,value] of [[c.offer?'Offre':'Achat max.',c.price],['Revente¹',c.floor],['Marge¹',c.margin]]){
       const cell=document.createElement('span');cell.textContent=label;
       const n=document.createElement('strong');n.textContent=value;if(value.startsWith('-'))n.className='loss';cell.append(n);stats.append(cell)
     }
     card.append(stats);
     const ev=document.createElement('span');ev.textContent='Coût estimé '+c.cost+' · '+c.evidence;card.append(ev);
     if(typeof c.draft==='string'&&c.draft.startsWith('/filters/new?'))addLink(card,c.offer?'Filtre au plafond conseillé →':'Préparer ce filtre →',c.draft);
     box.append(card)
   }
   const note=document.createElement('span');note.className='note';note.textContent='¹ '+footnote;box.append(note);
 }
 function propose(box,action){
   const btn=document.createElement('button');btn.className='confirm';
   btn.textContent=(action.active?'Réactiver':'Mettre en pause')+' · '+action.name;
   btn.onclick=async()=>{
     btn.disabled=true;
     try{
       const r=await fetch('/api/copilot/filter',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(action)});
       const result=await r.json();btn.replaceWith(document.createTextNode('\n'+(result.message||'Vérifie le filtre.')));
       if(r.ok&&page==='/filters')addLink(box,'Actualiser les filtres →','/filters')
     }catch{btn.textContent='Vérifier puis réessayer';btn.disabled=false}
   };
   box.append(btn)
 }
 async function ask(question){
   if(busy||!question.trim())return;
   busy=true;$('#fresh').disabled=true;$('form button').disabled=true;
   bubble(question,true);const box=bubble('Analyse en cours…');
   try{
     const r=await fetch('/api/copilot',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question,topic,period,article,context,history,page}),signal:AbortSignal.timeout(45000)});
     if(!r.ok)throw Error();
     const data=await r.json();box.textContent=data.message;
     if(data.topic!=='navigation'){topic=data.topic||'';period=data.period||'';context=data.context||{}}
     history=[...history,question+' → '+data.message.slice(0,200)].slice(-3);
     turns.push({q:question,a:data.message,cards:data.cards,footnote:data.footnote});if(turns.length>4)turns.shift();
     try{sessionStorage.setItem(storage,JSON.stringify({at:Date.now(),turns,topic,period,context}))}catch{}
     $('header small').textContent=data.ai?'IA sur ce Mac':'Analyse locale';
     if(data.cards)showCards(box,data.cards,data.footnote);
     if(data.action)propose(box,data.action);
     if(typeof data.notify_change==='boolean'){
       const btn=document.createElement('button');btn.className='confirm';
       btn.textContent=data.notify_change?'Réactiver les notifications':'Couper les notifications';
       btn.onclick=async()=>{
         btn.disabled=true;
         try{
           const r=await fetch('/notifications',{method:'POST',body:new URLSearchParams({enabled:data.notify_change?'1':'0'})});
           if(!r.ok)throw Error();
           btn.textContent=(await r.json()).notifications?'Notifications réactivées':'Notifications coupées'
         }catch{btn.textContent='Échec · réessayer';btn.disabled=false}
       };
       box.append(btn)
     }
     if(data.edit)addLink(box,'Modifier les critères →','/filters/edit?name='+encodeURIComponent(data.edit));
     if(data.navigate&&['/','/dashboard','/opportunities/favorites','/dashboard?tab=boost','/dashboard?tab=bilan','/dashboard?tab=sauvegardes','/dashboard?tab=stock','/dashboard?tab=ventes','/dashboard?tab=virements','/feed','/filters','/filters/new','/opportunities/niches','/opportunities/marques','/opportunities/categories','/opportunities/scan','/opportunities/sellers','/opportunities/sellers?vue=pieces','/settings','/securite','/purchase'].includes(data.navigate)){
       addLink(box,'Ouvrir cette vue →',data.navigate);
       if(data.topic==='navigation'&&!edited){try{sessionStorage.setItem('vt-open-copilot',data.navigate)}catch{}location.assign(data.navigate)}
     }
     if(data.suggestions){
       const group=document.createElement('div');group.className='follow';
       for(const text of data.suggestions){const btn=document.createElement('button');btn.textContent=text;btn.onclick=()=>ask(text);group.append(btn)}
       box.append(group);
     }
     for(const item of data.picks||[]){
       const url=new URL(item.url);
       if(url.protocol!=='https:'||!['vinted.fr','www.vinted.fr'].includes(url.host)||!url.pathname.startsWith('/items/'))continue;
       const a=document.createElement('a');a.textContent=item.label;a.href=url.href;a.target='_blank';a.rel='noopener noreferrer';box.append(a);
     }
     if(!data.cards&&data.draft&&data.draft.startsWith('/filters/new?')){
       const a=document.createElement('a');a.textContent='Préparer ce filtre →';a.href=data.draft;box.append(a);
     }
     const paths={'/opportunities/categories':'Comparer les catégories →','/opportunities/niches':'Voir les niches →','/opportunities/sellers?vue=pieces':'Comparer les pièces →','/filters':'Voir mes filtres →','/opportunities/marques':'Explorer les marques →','/feed':'Ouvrir le flux →','/dashboard':'Voir le carnet →','/securite':'Centre de sécurité →'};
     if(Object.hasOwn(paths,data.path)){
       const link=document.createElement('a');link.href=data.path;link.textContent=paths[data.path];box.append(link);
     }
   }catch{box.textContent='Analyse indisponible. Vérifie que le tracker est lancé et réessaie.'}
   finally{busy=false;$('#fresh').disabled=false;$('form button').disabled=false;log.scrollTop+=box.getBoundingClientRect().top-log.getBoundingClientRect().top-12}
 }
 $('#choices').onclick=e=>{if(e.target.matches('button'))ask(e.target.textContent)};
 $('form').onsubmit=e=>{e.preventDefault();if(!busy&&input.value.trim()){ask(input.value);input.value=''}};
})();
</script>"""
