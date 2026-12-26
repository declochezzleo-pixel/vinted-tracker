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
