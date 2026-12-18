"""Dialogue local en lecture seule. Pas de modèle distant, de SQL généré ni d'action."""
import re
import calendar
from decimal import Decimal
from collections import defaultdict
from datetime import date, timedelta
from difflib import get_close_matches

import carnet
from copilot import plain, eur

MONTHS = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()
VOCAB = "ventes benefice benefices benefice chiffre affaire affaires stock virements panier marques rentable rentables immobilise boosts projection marge".split()
LABELS = {"sales":"Ventes", "revenue":"Chiffre d’affaires", "profit":"Bénéfice",
          "basket":"Panier moyen", "ratio":"Bénéfice / CA", "fees":"Frais", "boost":"Boosts",
          "purchases":"Achats", "pending":"Virements en attente", "received":"Virements reçus",
          "summary":"Bilan", "stock":"Stock", "listed":"En ligne", "draft":"À publier"}


GRAMMAR=set("""
euros euro connu connus c quoi pieces piece encore seulement inclus mais mois derniers dernieres depuis cumul cumulatif rapportent affiche montre ete quel marge tiens moyenne coup pourcent niveau comparer comptes compte uniquement
a achat achats achete achetes additionne affaire affaires affiche afficher ai ajoute alors
annee argent article articles as atteint attente au aujourd aujourdhui aussi aux avec
avoir benef benefice benefices bien bilan boost boosts ca capital cb ce ces
cette chiffre chiffres cmb combien compte cote cout coutent couts d dans dcp
de debut deja depense depenses depuis dernier derniers des dis dispo donc donne
donner du en encaisse encaissee encaisses entre est et ete eu exactement fais
fait faites faits fin fois frais gagne gagnee gagnees gagner gagnes genere generee
generes global hier idem il immobilise investi investis j jai je jour jours
jrs juste la le les lieu ligne ma marge marques me mes moi
moins mois mon montant montre moyen moyenne net nets nombre non panier par
pareil part pas passe passees paye percu periode peux plus plutot pour pourcentage
prendre prix profit profits projection qu que quel quelle quelles quels rapport rapporte
rapportent ratio realise realisee realisees realises recu recus rentre restant restante reste resume
reussi revente revenu revenus reçu sais sans ses seulement sont stock stp sur
svp t taux total totalise tout toute toutes tu un une vaut vendu
vendues vendus vente ventes venu viens vinted virement virements vraiment y
""".split())


def cross_month(q, today):
    months = "|".join(MONTHS)
    day = r"(\d{1,2}) ("+months+r")(?: (20\d\d))?"
    match = re.search(r"\b(?:du|entre le|entre) "+day+r" (?:au|et le|et) "+day+r"\b", q)
    if not match:
        return None
    d1, m1, y1, d2, m2, y2 = match.groups()
    m1, m2 = MONTHS.index(m1)+1, MONTHS.index(m2)+1
    end_year = int(y2) if y2 else (int(y1)+(m1>m2) if y1 else today.year-(m2>today.month))
    start_year = int(y1) if y1 else end_year-(m1>m2)
    try:
        start, end = date(start_year,m1,int(d1)), date(end_year,m2,int(d2))
    except ValueError:
        raise ValueError("Vérifie les deux dates, dont le mois et l’année.") from None
    if start>end or end>today:
        raise ValueError("Indique deux dates passées dans l’ordre chronologique.")
    return start,end,match[0]


def spoken(q):
    """Réduire des tournures orales tout en conservant les critères restrictifs."""
    rules = (
        (r"depuis le debut de l annee", "cette annee"),
        (r"^(?:finalement|en realite|rectification|pardon|non en fait)", "plutot"),
        (r"tout (?=(?:"+"|".join(MONTHS)+r")\b)", ""),
        (r"ticket moyen", "panier moyen"),
        (r"^(?:j en suis ou|on en est ou) (?=(?:sur |avec |dans )?(?:mon |ma |mes |le |la |les ))",""),
        (r"(?:si (?:on|tu) passe[s]?|passons) (?:a|sur|chez)", "uniquement"),
        (r"(?:1er|premier) (?=(?:au|et le) \d)", "1 "),
        (r"(?:qu |que )?(?:ca|cela) (?:fait|donne|represente) (?:en |de )?(?=benefice|marge|chiffre|ca\b|euros?)", "et "),
        (r"(?:au |pour le |sur le |du |le )?mois (?:de |d )(?=(?:"+"|".join(MONTHS)+r")\b)", "en "),
        (r"(?:pareil|idem|la meme chose) mais", "idem"),
        (r"(?:a partir du|a compter du)", "depuis le"),
        (r"(?:la )?semaine en cours", "cette semaine"),
        (r"(?:le )?mois en cours", "ce mois"),
        (r"(?:si on regarde|si tu regardes|si on garde|si tu gardes) (?:que|juste|seulement)", "uniquement"),
        (r"(?:tout|tous|toutes marques) confondu(?:es|s)?(?: maintenant)?", "et global"),
        (r"(?:a )?combien s eleve(?:nt)?", "combien"),
        (r"j ai touche combien sur mes ventes", "mon chiffre d affaires"),
        (r"(?:qu )?j ai vendu (?:en tout )?(?=.+ en euros?$)", "chiffre d affaires "),
        (r"(?:si tu |si on |quand tu )?(?:retires?|enleves?|deduis|deduit) (?:les |mes )?frais et (?:les |mes )?(?:achats|couts|prix d achat)", "benefice"),
        (r"(?:inclus|incluse|compris)$", ""),
        (r"^(?:en fait |non )?(?:je voulais dire|je parlais de|je parle de|c etait pour|je voulais plutot)", "plutot"),
        (r"^(?:fais|donne|refais) (?:moi )?(?:pareil|la meme chose|le meme calcul)", "idem"),
        (r"^(?:la meme chose|meme chose|meme calcul)", "idem"),
        (r"^(?:c |c est )?quoi (?:mon|ma|mes)", "mon"),
        (r"(?:cela|ca) (?:fait|donne|represente) (?:quoi$|combien)", "combien"),
        (r"j en ai vendu combien", "combien de ventes"),
        (r"total (?:de |des )?(?:mes )?ventes en euros?", "chiffre d affaires"),
        (r"(?:une fois (?:les? )?frais deduits|une fois tout deduit|(?:si tu |si on |quand tu )?(?:retires?|enleves?|deduis|deduit) (?:les |mes )?(?:couts|achats|prix d achat)(?: et (?:les |mes )?frais)?)", "benefice"),
        (r"(?:il me reste combien|combien il me reste|ce qu il me reste) (?:de |en )?(?=benefice|marge|net)", "benefice "),
        (r"(?:a |il )?mettre en ligne|reste a publier|pas encore (?:publies?|en ligne)", "a publier"),
        (r"argent (?:dort|est bloque|est immobilise) (?:sur|dans) (?:mon|le) stock", "capital en stock"),
        (r"(?:uniquement|seulement|juste) (?:chez|sur|pour|avec)", "uniquement"),
        (r"en euros? (?:de |du )?(?=chiffre d affaires|ca\b)", ""),
        (r"(?<=ventes )pour moi|(?<=marge )en euros?|(?<=benefice )en euros?", ""),
    )
    for pattern,value in rules:
        q=re.sub(r"\b(?:"+pattern+r")\b",value,q)
    return " ".join(q.split())


def conversational(q):
    """Réduire les tournures orales tout en gardant les dates, marques et chiffres."""
    numbers = "zero un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze".split()
    q = re.sub(r"\b("+"|".join(numbers[1:])+r") (?=(?:derniers? |dernieres? )?(?:jours?|jrs?)\b)",
               lambda m: str(numbers.index(m[1]))+" ", q)
    q = re.sub(r"\b(?:1er|premier) (?=(?:"+"|".join(MONTHS)+r")\b)", "1 ", q)
    q = re.sub(r"^(?:en fait )?(?:non )?(?:je voulais dire|je parle de|je parlais de|je veux dire) ", "plutot ", q)
    q = re.sub(r"\b(?:la )?semaine d avant\b", "semaine derniere", q)
    q = re.sub(r"\b(?:le )?mois d avant\b", "mois dernier", q)
    q = re.sub(r"\b(?:ca|cela) me (?:fait|donne) combien (?:de |en )?", "combien de ", q)
    q = re.sub(r"\b(?:j ai )?vendu pour combien\b|\bcombien (?:j ai |ai je )?vendu en euros\b",
               "mon chiffre d affaires", q)
    q = re.sub(r"\b(?:je suis|j en suis|on est) a combien\b", "combien", q)
    q = re.sub(r"\bc est quoi (?=mon |ma |mes |la meilleure |les meilleures )", "", q)
    q = re.sub(r"\b(?:et )?si je continue comme (?:ca|cela) je (?:finis|termine) le mois a combien\b",
               "projection fin du mois", q)
    q = re.sub(r"\b(?:celle|la marque) qui se vend le (plus|moins)\b", r"marques ventes \1", q)
    q = re.sub(r"\btoutes (?:les )?marques(?: confondues)?\b", "global", q)
    q = re.sub(r"\b(?:combien de |combien |en moyenne )?par vente\b", "panier moyen", q)
    q = re.sub(r"\b(?:j ai fait combien|combien j ai fait) (?=hier|aujourd hui|ce mois|cette semaine|avant hier)", "bilan ", q)
    q = re.sub(r"\b(?:il me reste combien|combien il me reste) (?:dans la poche|en poche)\b", "benefice", q)
    return " ".join(q.split())


def normalize(text):
    text = re.sub(r"\bc\.\s*a\.?\b", "ca", text, flags=re.I)
    text = re.sub(r"\bça\b", "cela", text, flags=re.I)
    text = re.sub(r"\bM\s*-\s*1\b", "mois dernier", text, flags=re.I)
    q = conversational(plain(text).replace("aujourdhui", "aujourd hui"))
    q = re.sub(r"\bpas par rapport (?:a|au) (?:le )?mois dernier\b","",q)
    q = re.sub(r"\b(?:du|des) coup\b","",q)
    q = re.sub(r"\bdernieres?\s+j", "derniers j", q)
    q = re.sub(r"\b(\d+)\s*(?:derniers?\s+)?(?:j(?! (?:ai|en|avais|aimerais|aurais|achete|etais|y|attends|investis)\b)|jr|jrs|jours?)\b",r"\1 jours",q)
    q = re.sub(r"\b(?:benef|benefs|benefice|benefices|bnf)\b","benefice",q)
    q = re.sub(r"\b(?:cb|cmb|cbien|combient)\b","combien",q)
    q=re.sub(r"\b(?:stp|svp|dcp|du coup|dis moi|donne moi|est ce que|peux tu|tu peux|j aimerais savoir|je veux savoir|je voudrais savoir|je souhaiterais savoir|en fait|s il te plait|grosso modo)\b"," ",q).strip()
    return spoken(" ".join(q.split()))


def period_for(q,today):
    """Fenêtres calendaires inclusives. Ne jamais avaler une date non comprise."""
    interval=cross_month(q,today)
    if interval:
        return interval
    since=re.search(r"\bdepuis (?:le )?(\d{1,2}) ("+"|".join(MONTHS)+r")(?: (20\d\d))?\b", q)
    if since:
        month=MONTHS.index(since[2])+1
        year=int(since[3] or today.year-(month>today.month))
        try:
            a=date(year,month,int(since[1]))
        except ValueError:
            raise ValueError("Cette date n’existe pas. Indique le jour et le mois.")
        if a>today:
            raise ValueError("La période demandée est à venir.")
        return a,today,since[0]
    span=re.search(r"\b(?:du|entre le) (\d{1,2}) (?:au|et le) (\d{1,2}) ("+"|".join(MONTHS)+r")(?: (20\d\d))?\b",q)
    if span:
        month=MONTHS.index(span[3])+1
        year=int(span[4] or today.year-(month>today.month))
        try:
            a,b=(date(year,month,int(d)) for d in (span[1],span[2]))
        except ValueError:
            raise ValueError("Vérifie les deux dates.")
        if b<a or b>today:
            raise ValueError("Indique deux dates passées dans l’ordre chronologique.")
        return a,b,span[0]
    first=today.replace(day=1)
    monday=today-timedelta(days=today.weekday())
    last=first-timedelta(days=1)
    periods=[
        (r"avant hier",today-timedelta(days=2),today-timedelta(days=2)),
        (r"hier",today-timedelta(days=1),today-timedelta(days=1)),
        (r"aujourd hui|auj|ajd",today,today),
        (r"semaine derniere et cette semaine",monday-timedelta(days=7),today),
        (r"mois dernier et ce mois",last.replace(day=1),today),
        (r"cette semaine",monday,today),
        (r"(?:la )?semaine (?:derniere|precedente)",monday-timedelta(days=7),monday-timedelta(days=1)),
        (r"ce mois(?: ci)?|depuis le debut du mois",first,today),
        (r"(?:le )?mois (?:dernier|precedent)",last.replace(day=1),last),
        (r"cette annee|depuis janvier",today.replace(month=1,day=1),today),
        (r"depuis le debut|depuis toujours|en tout|au total|toutes periodes",date.min,today)]
    m=re.search(r"\b(\d+) jours\b",q)
    if m:
        n=int(m[1])
        if not 1<=n<=3660:
            raise ValueError("Indique une durée de 1 à 3 660 jours.")
        return today-timedelta(days=n-1),today,m[0]
    for pattern,a,b in periods:
        m=re.search(r"\b(?:"+pattern+r")\b",q)
        if m:
            return a,b,m[0]
    m=re.search(r"\b(?:(\d{1,2}) )?("+"|".join(MONTHS)+r")(?: (20\d\d))?\b",q)
    if m:
        month=MONTHS.index(m[2])+1
        year=int(m[3] or today.year-(month>today.month))
        try:
            a=date(year,month,int(m[1] or 1))
        except ValueError:
            raise ValueError("Cette date n’existe pas. Indique le jour et le mois.")
        b=a if m[1] else a.replace(day=calendar.monthrange(year,month)[1])
        if a>today:
            raise ValueError("La période demandée est à venir.")
        return a,min(today,b),m[0]
    return None


def key_for(q):
    def has(pattern):
        return re.search(r"\b(?:"+pattern+r")\b",q)
    if has("virements?|versements?|argent en attente|paiements? en attente"):
        return "received" if has("recus?|encaisse[s]?|arrives?") else "pending"
    if has("stock|invendus?|immobilise[e]?|a publier|en ligne|capital bloque"):
        if has("a publier|pas en ligne|non publies?"):
            return "draft"
        return "listed" if has("en ligne") else "stock"
    if has("panier moyen|prix moyen|vente moyenne") and not has("benefice|profit|marge"):
        return "basket"
    if has("pourcentage|taux de marge|taux de marque|rentabilite|par rapport au ca|part du ca|sur le ca"):
        return "ratio"
    profit=has("benefice[s]?|profits?|gagne[s]?|gagner|gains?|marge[s]?|rapporte|rapporte[s]?|net")
    revenue=has("chiffre(?: d)? affaires?|ca|revenus?|encaisse|montant des ventes")
    if has("bilan|resume|recap|resultats?") or (profit and revenue) or (profit and has("ventes et|et les ventes|et de ventes")):
        return "summary"
    if profit:
        return "profit"
    if revenue and not (has("ca") and has("veut dire|marche|fonctionne|tu penses|vaut|fait quoi")):
        return "revenue"
    if has("boosts?"):
        return "boost"
    if has("frais"):
        return "fees"
    if has("achats?|achete[s]?|depense[s]?|investi"):
        return "purchases"
    if has("ventes?|vendu[s]?|vendues?|ecoule[s]?"):
        return "revenue" if has("en euros?") else "sales"
    if has("marques?|rentables?"):
        return "profit"
    return ""


def identify_brand(q,items):
    brands={plain(i["brand"]):i["brand"] for i in items if i.get("brand") and plain(i["brand"])}
    found=[]
    rest=" "+q+" "
    for key in sorted(brands,key=len,reverse=True):
        if " "+key+" " in rest:
            found.append(key)
            rest=rest.replace(" "+key+" "," ")
    if len(found)>1:
        raise ValueError("Pour quelle marque veux-tu le détail ? Je peux en isoler une à la fois.")
    return found[0] if found else "",brands,rest.strip()


def stats(rows,a,b):
    def inside(d):
        return bool(d and a.isoformat()<=d[:10]<=b.isoformat())
    sold=[i for i in rows if i["status"]=="vendu" and inside(i.get("sold_at"))]
    bought=[i for i in rows if inside(i.get("added_at"))]
    known=[i for i in sold if carnet.profit(i) is not None]
    revenue=sum(i["sale_price"] or 0 for i in sold)
    base=sum(i["sale_price"] or 0 for i in known)
    gain=round(sum(carnet.profit(i) for i in known),2) if known else None
    costs=[i["buy_price"] for i in bought if not i["buy_unknown"] and i["buy_price"] is not None]
    return dict(sales=len(sold), revenue=revenue, profit=gain, ratio=100*gain/base if base else None,
                basket=revenue/len(sold) if sold else None, fees=sum(i["fees"] or 0 for i in sold),
                boost=sum(carnet.boost_cost(i) for i in rows if (i["status"]=="vendu" and inside(i.get("sold_at"))) or
                          (i["status"]=="en_ligne" and inside(i["added_at"]))),
                missing=len(sold)-len(known), purchases=sum(costs), bought=len(bought),
                unknown=len(bought)-len(costs),base=base)


def fmt(k,v):
    if v is None:
        return "indéterminé"
    if k=="sales":
        return str(v)
    if k=="ratio":
        return f"{v:.1f} %".replace(".",",")
    return eur(v)


def render(k,s):
    if k=="summary":
        msg=(f"{s['sales']} vente(s) · CA {eur(s['revenue'])}\n"
             f"Bénéfice sur coûts connus · {fmt('profit',s['profit'])}\nPanier moyen · {fmt('basket',s['basket'])}")
    elif k=="purchases":
        msg=f"{s['bought']} achat(s) · {eur(s['purchases'])} de coûts connus, selon les dates d’entrée."
        if s["unknown"]:
            msg+=f"\n{s['unknown']} coût(s) manquant(s)."
    elif k=="sales":
        return "1 vente enregistrée." if s["sales"]==1 else f"{s['sales']} ventes enregistrées."
    elif k=="profit" and s["profit"] is None:
        return "Bénéfice indéterminé. Il manque le coût d’achat de chaque vente sur cette période."
    elif k=="ratio":
        msg="Bénéfice / CA · "+fmt(k,s[k])
        if s["base"]:
            msg+=" ("+eur(s["profit"])+" sur "+eur(s["base"])+")"
    else:
        msg=LABELS[k]+" · "+fmt(k,s[k])
        if k=="profit":
            msg+=" avant impôts et cotisations"
    if k in ("summary","profit","ratio") and s["missing"]:
        msg+=f"\nVentes exclues du bénéfice · {s['missing']} (coût inconnu)."
    return msg


def simulate(question):
    """Simulation isolée en euros. Les tarifs et les frais ne sont jamais supposés."""
    raw=question.lower().replace("’","'").replace("€"," euros ")
    if not re.search(r"\d",raw) or not re.search(r"\b(?:revends?|revendre|revendu[e]?|revendant|revente|vends?|vendue?|vente)\b",raw):
        return None
    if not re.search(r"\b(?:revends?|revendre|revendue?|revendant|revente)\b",raw) and len(re.findall(r"\d+(?:[.,]\d+)?",raw))<2:
        return None
    if not re.search(r"ach[eè]t[eé]|pay[eé]|paie|achat|mettre|maximum|\bmax\b|\bde b[eé]n[eé]f|\bde marge",raw):
        return None
    invalid=dict(clarify=True,topic="simulation",
                 message="Précise les montants en euros, par exemple « achat 90 €, revente 150 €, frais 5 € ». Je peux aussi calculer ton prix d’achat maximum pour un bénéfice cible.")
    if re.search(r"[$£%+−\-]|\b(?:usd|dollars?|gbp|chf|livres?|chacun|par piece)\b",raw):
        return invalid
    raw=re.sub(r"(?<=\d)[.,](?=\d)","virgule",raw)
    text=plain(raw)
    amount=r"(\d{1,6}(?:virgule\d{1,2})?)\b"
    sale=re.search(r"\b(?:revends?|revendre|revendu[e]?|revendant|revente|vends?|vendue?|vente) (?:a |pour |de )?"+amount,text)
    cost=re.search(r"\b(?:achetee?|payee?|paie|achat) (?:a |pour |de )?"+amount,text)
    if not cost:
        cost=re.search(r"\b"+amount+r" (?:euros? )?(?:d |a l )?achat\b",text)
    if not sale:
        sale=re.search(r"\b"+amount+r" (?:euros? )?(?:de |a la )?(?:revente|vente)\b",text)
    goal=re.search(r"\b"+amount+r" (?:euros? )?(?:de )?(?:benef(?:ice)?s?|marge|profit)\b",text)
    if not goal:
        goal=re.search(r"\b(?:je veux|je voudrais|j aimerais) (?:gagner|degager|faire un benefice de) "+amount,text)
    fees=re.search(r"\bfrais (?:de |a )?"+amount,text) or re.search(r"\b"+amount+r" (?:euros? )?(?:de )?frais\b",text)
    def value(match):
        return Decimal(match[1].replace("virgule","."))
    if (not sale or bool(cost)==bool(goal) or (not fees and "frais" in text)
            or re.search(r"\b(?:boosts?|livraison|port|remise|commission|pourcent)\b",text)
            or len(re.findall(r"\d+(?:virgule\d+)?",text))!=2+bool(fees)):
        return invalid
    matches=[sale,cost or goal]+([fees] if fees else [])
    if len({m.start(1) for m in matches})!=len(matches):
        return invalid
    difference=value(sale)-value(cost or goal)-(value(fees) if fees else 0)
    if goal:
        answer="Prix d’achat maximum · "+eur(difference) if difference>=0 else "Objectif impossible à ce prix de revente."
    else:
        answer="Bénéfice estimé · "+eur(difference)
    details="Revente "+eur(value(sale))+(" · achat " if cost else " · objectif ")+eur(value(cost or goal))
    details+=(" · frais "+eur(value(fees))) if fees else " · hors frais"
    state={name:str(value(match)) if match else None for name,match in
           (("sale",sale),("cost",cost),("goal",goal),("fees",fees))}
    return dict(message=answer+"\n"+details+". Avant impôts et cotisations.",topic="simulation",
                context=dict(key="simulation",**state))


def monthly_report(rows,key,today,brand):
    """Au plus 12 mois, y compris les mois sans vente entre deux ventes."""
    end=today
    values=[]
    for _ in range(12):
        start=end.replace(day=1)
        s=stats(rows,start,end)
        values.append((start,s))
        end=start-timedelta(days=1)
    while values and not values[-1][1]["sales"]:
        values.pop()
    if not values:
        return dict(message="Aucune vente datée sur les 12 derniers mois.", path="/dashboard")
    lines=[LABELS[key]+" par mois"+(" · "+brand if brand else "")]
    for d,s in values:
        value=fmt(key,s[key]) if s["sales"] else "aucune vente"
        if key=="profit" and s["missing"]:
            value+=f" · {s['missing']} coût(s) inconnu(s)"
        lines.append(f"{d:%m/%Y}"+(" en cours" if d.month==today.month else "")+" · "+value)
    complete=[s for _,s in values[1:]]
    if complete and not (key=="profit" and any(s["missing"] for s in complete)):
        avg=sum(s[key] or 0 for s in complete)/len(complete)
        lines.append(f"Moyenne sur {len(complete)} mois terminé(s) · "+(f"{avg:.1f}".replace(".",",") if key=="sales" else eur(avg)))
    if key=="profit":
        lines.append("Avant impôts et cotisations, sur coûts connus.")
    return dict(message="\n".join(lines),path="/dashboard",topic=key,
                context=dict(key=key,brand=plain(brand),monthly=True))


def respond(con,cfg,payload,today=None):
    import atelier
    today=today or date.today()
    question=payload["question"].strip()
    q=normalize(question.replace('%',' pourcentage '))
    if not q:
        return dict(message="Précise ta question, par exemple « combien de ventes hier ? ».",clarify=True)
    prev=payload.get("context")
    prev=prev if isinstance(prev,dict) else {}
    previous=str(prev.get("key") or payload.get("topic") or "")
    old=str(prev.get("period") or payload.get("period") or "")[:100]
    article=payload.get("article")
    def has(pattern):
        return re.search(r"\b(?:"+pattern+r")\b",q)
    def clarify(message):
        return dict(message=message,clarify=True)
    if has("achete moi|achete le|achete la|passe commande|envoie|supprime|efface|active|desactive|deverrouille|achete cette"):
        return clarify("Je suis en lecture seule. Je peux simuler un prix ou analyser une annonce, sans rien modifier.")
    if has("impots?|cotisations?|urssaf|tva|fiscalite") or (has("net apres") and not has("apres (?:les |mes )?(?:frais|couts|achats|boosts)")):
        return clarify("Je peux calculer le bénéfice du carnet avant impôts et cotisations. Je ne connais pas ton montant après impôts.")
    if not article:
        simulation=simulate(question)
        if simulation:
            return simulation
    if has("sur les deux|pour les deux") and not has("jours|derniers"):
        pair={re.sub(r"^(?:la |le )","",old),str(prev.get("prior_period",""))}
        if pair=={"cette semaine","semaine derniere"} and not prev.get("ranking"):
            q=re.sub(r"(?:sur|pour) les deux(?: semaines)?$","semaine derniere et cette semaine",q)
        elif pair=={"ce mois","mois dernier"} and not prev.get("ranking"):
            q=re.sub(r"(?:sur|pour) les deux(?: mois)?$","mois dernier et ce mois",q)
        else:
            return clarify("Quelles périodes ou marques veux-tu regrouper ?")
    if has("en attente") and not has("virements?|versements?|paiements?|argent"):
        return clarify("Tu parles des ventes en attente ou des virements en attente ? Je peux totaliser les virements de ton carnet.")
    if has("ca veut dire|cela veut dire|c est quoi|que signifie"):
        if has("marge|benefice"):
            return clarify("Le bénéfice du carnet correspond au prix de vente moins le coût d’achat, les frais et les boosts. Les ventes sans coût connu sont exclues.")
        if has("ca|chiffre"):
            return clarify("Le chiffre d’affaires est le total des ventes avant déduction des coûts, des frais et des boosts.")
        return clarify("Tu veux une explication sur le chiffre d’affaires ou sur la marge ?")
    if has("bonjour|salut|coucou|hello|yo") and len(q.split())<3:
        return clarify("Salut ! Tu veux vérifier tes ventes, ton stock ou une annonce ?")
    if has("aide|comment utiliser|comment faire|comment creer|comment ajouter|ou trouver|ou est"):
        if has("filtres?"):
            return dict(message="Ouvre Mes filtres puis Nouveau filtre. Choisis tes critères et ton prix maximum, puis enregistre.",path="/filters")
        if has("stock|ventes?|article"):
            return dict(message="Ouvre Mon activité, puis Ajouter un article. Renseigne le prix d’achat. Pour une vente, ajoute le prix de vente et la date.",path="/dashboard")
        return clarify("Je peux calculer tes ventes, ton bénéfice, tes achats, tes virements ou comparer tes marques. Pour un prix précis, ouvre Analyser sur une annonce.")
    if has("priorites?|que faire|filtres?|securite|verrou|auto buy|autobuy|refus|dernier incident|progressent|relancer|dormant"):
        answer=atelier.query(con,cfg,question,None)
        if answer:
            return answer
        return clarify("Tu veux revoir tes filtres, consulter la sécurité ou analyser ton stock ?")
    if has("pepites?|bonnes affaires|quoi acheter|acheter avec|bons plans?|opportunites?|flux direct|trouve moi|a acheter|que puis je acheter") or (
            previous=="flux" and not article and re.fullmatch(r"et (?:avec |a |pour )?\d+(?: \d{1,2})?(?: euros?)?",q)):
        import copilot
        if has("usd|gbp|dollars?|chf") or re.search(r"[$£]",question):
            return clarify("Je peux filtrer les annonces en euros uniquement.")
        words=set(q.split())-set("pepites pepite bonnes affaires quoi acheter acheter avec bons plans plan opportunites opportunite flux direct trouve moi a et pour les des mes voir quelles quels il y tu peux me sur le la du un une budget euros euro de j ai que est ce qui as max maximum moins sous en jusqu donne montre stp puis chercher recherches donne voir rechercher budget meilleur meilleurs meilleures dispo".split())
        if any(not w.isdigit() for w in words):
            return dict(message="La sélection générale ne tient pas compte de tous ces critères. Précise la pièce, la taille et le budget dans le flux.",path="/feed")
        answer=copilot.insights(con,"Pépites "+question,cfg)
        if answer:
            if answer.get("topic")=="flux":
                answer["context"]={"key":"flux"}
            return answer
        return dict(message="Précise la pièce dans le flux.",path="/feed")
    explicit_ledger=has("mes ventes|ventes|vendu|mon ca|chiffre|bilan|stock|marques|virements?|mes achats|benefice|hier|jours|ce mois|semaine")
    if article and not explicit_ledger and has("dollars?|usd|gbp|chf"):
        return clarify("Les simulations d’offre sont en euros uniquement.")
    if article and not explicit_ledger and (has("article|coup|annonce|offre|marge|prix|plafond|maximum|combien|delai|negocier|confiance|revente|piece") or "€" in question or re.fullmatch(r"(?:et )?(?:a )?\d+(?: \d{1,2})?",q)):
        if re.fullmatch(r"(?:et )?(?:a )?\d+(?: \d{1,2})?",q) and "€" not in question:
            question+=" €"
        return atelier.query(con,cfg,"Cet article · "+question,article)
    if has("cette annonce|cet article|ce prix|(?:ca|cela) vaut le coup|cette piece|combien proposer|combien revendre|combien l acheter"):
        return dict(message="Ouvre l’annonce dans le flux, puis Analyser et Demander au copilote. J’aurai son prix et ses comparables.",path="/feed")
    if has("si je vends|si je vend|si tout|tout vendre|vends tout|revends tout|revendre mon stock|si je revends|revente de mon stock"):
        return clarify("Le coût du stock et son prix de revente sont différents. Il me manque des prix de revente fiables pour tout le stock. Je peux te donner le capital immobilisé.")
    if has("ca marche|cela marche|ca va|cela va|tu comprends|a quoi tu sers") and not has("benefice|ventes|stock|chiffre"):
        return clarify("Je peux analyser tes ventes, ton stock et tes annonces. Quel chiffre veux-tu vérifier ?")
    if has("pourquoi|augmenter|ameliorer|conseils?|objectif|strategie|comment"):
        return clarify("Quelle décision veux-tu préparer ? Je peux classer tes marques par bénéfice, identifier les invendus à relancer ou examiner les filtres à ajuster.")
    monthly=has("par mois|mois par mois|mensuel|mensuelle") or (prev.get("monthly") and re.fullmatch(r"et (?:le |la |en |mon |mes )?(?:ca|benefice|ventes|chiffre d affaires)",q))
    if monthly:
        q=re.sub(r"\b(?:mois par mois|par mois|mensuel(?:le)?)\b","",q)
    rows=carnet.items(con)
    prior_brand=str(prev.get("brand",""))
    if prior_brand and prior_brand==plain(prior_brand) and q.startswith("non pas "+prior_brand+" "):
        q="plutot "+q[len("non pas "+prior_brand+" "):]
    if has("meme marque") and prev.get("exclude"):
        return clarify("Tu veux maintenant inclure cette marque ou continuer à l’exclure ?")
    if has("meme marque"):
        if not prior_brand or not any(plain(r.get("brand") or "")==prior_brand for r in rows):
            return clarify("Quelle marque du carnet veux-tu garder ?")
        q=re.sub(r"\b(?:la |cette )?meme marque\b",lambda _:prior_brand,q)
    try:
        brand,brands,clean=identify_brand(q,rows)
        specific=period_for(clean,today)
    except ValueError as exc:
        return clarify(str(exc))
    exclusion=bool(brand and re.search(r"\b(?:sans|sauf|hors|excepte|en excluant|a part|pas) (?:la marque )?"+re.escape(brand)+r"\b",q))
    if exclusion:
        clean=re.sub(r"\b(?:sans|sauf|hors|excepte|en excluant|a part|pas)(?: la marque)?\b"," ",clean).strip()
    if has("sauf|hors|excepte|en excluant|a part|sans") and not exclusion:
        return clarify("Quelle marque du carnet veux-tu exclure ?")
    rest=clean.replace(specific[2],"",1).strip() if specific else clean
    rest=re.sub(r"\ben\s+en euros?\b","en euros",rest)
    if re.search(r"\b(?:demain|avant hier|hier|semaines?|mois|jours?|annees?|ans?|heures?|trimestre|dernier|precedent|derniere|depuis|\d+|"+"|".join(MONTHS)+r")\b",re.sub(r"\b(?:fin (?:du|de) mois|top [1-9])\b","",rest)):
        return clarify("Quelle période précise ? Par exemple « hier », « les 3 derniers jours », « novembre 2026 » ou « ce mois ».")
    if has("compare|comparer|versus|vs") and not specific:
        return clarify("Quelles périodes veux-tu comparer ? Demande par exemple « mon CA ce mois », puis « et le mois dernier ? ».")
    ranking=bool(re.search(r"\b(?:marques?|classement|top|par marque)\b",rest)) and not brand
    key=key_for(rest)
    if (key=="basket" and previous=="profit" and re.search(r"\bpar vente\b",plain(question))
            and not has("ca|chiffre|prix") and "panier" not in plain(question) and not specific):
        key="profit"
    if not key:
        words=[]
        for word in rest.split():
            close=get_close_matches(word,VOCAB,n=1,cutoff=.85) if len(word)>=5 else []
            words.append(close[0] if close else word)
        key=key_for(" ".join(words))
    if not key and has("projection|projeter|fin du mois|fin de mois"):
        key=previous if previous in ("profit","revenue","sales") else "revenue"
    follow=bool(re.match(r"^(?:et|pareil|idem|aussi|non|plutot|uniquement|juste|pour|sur|sans|sauf|hors)\b",q))
    residual=re.sub(r"\b(et|sur|pour|les|le|la|de|au|en|juste|uniquement|pareil|idem|plutot|non|aussi|ces|ses|derniers|alors|seulement)\b","",rest).strip()
    if has("global") and previous in LABELS and not key and follow:
        key=previous
    if not key and previous in LABELS and not residual and (specific or brand or follow):
        key=previous
        ranking=bool(prev.get("ranking")) and not brand
    if key=="revenue" and has("ca") and not has("mon ca|du ca|de ca|le ca|en ca|quel ca|ca de|ca sur|ca ce|ca du|combien de ca|mon chiffre|chiffre|revenus?|par rapport au ca") and len(rest.split())>2:
        return clarify("Tu parles du chiffre d’affaires ? Précise la période, par exemple « mon CA hier ».")
    if not key:
        return clarify("Je ne suis pas sûr d’avoir compris. Tu veux un nombre de ventes, un montant en euros, le stock ou une analyse d’annonce ?")
    product=""
    if key in ("stock","draft","listed"):
        kinds={"vestes":"veste","pulls":"pull","pantalons":"pantalon","chemises":"chemise",
               "blousons":"blouson","manteaux":"manteau","robes":"robe","sacs":"sac","polos":"polo"}
        words={**kinds,**{v:v for v in kinds.values()}}
        requested={words[w] for w in rest.split() if w in words}
        if len(requested)>1:
            return clarify("Précise un seul type de pièce à la fois.")
        if requested:
            product=requested.pop()
            rest=" ".join(w for w in rest.split() if w not in words)
        elif follow and str(prev.get("product")) in kinds.values() and not has("global|au total|en tout"):
            product=str(prev["product"])
    if key in ("stock","draft","listed") or brand:
        # Un critère de produit, même associé à une marque connue, n'est pas un total.
        allowed=GRAMMAR | set("chez en encore publier a pas publies publie immobilisee immobilises immobilise immobilisees immobilisation bloque bloquee invendu invendus combien valent placards global actuellement dormants".split())
        unknown=[w for w in rest.split() if len(w)>=3 and w not in allowed and not get_close_matches(w,VOCAB,n=1,cutoff=.85)]
        if unknown and not has("projection|fin du mois"):
            return clarify("Je ne peux pas isoler ce critère dans le carnet. Précise la marque ou l’article.")
    if not brand and not ranking:
        # Un nom non reconnu ne doit jamais produire les chiffres de toutes les marques.
        known_words=GRAMMAR
        suspects=[word for word in rest.split() if len(word)>=3 and word not in known_words and
                  not get_close_matches(word,VOCAB,n=1,cutoff=.85)]
        if suspects and key in ("revenue","profit","sales","purchases","ratio","basket") and not has("projection|fin du mois") and not has("depuis le debut"):
            return clarify("Je ne sais pas appliquer « "+suspects[0][:40]+" » à tes chiffres. Précise la marque ou la période, par exemple « mes ventes cette semaine ».")
        # Refuser une marque inconnue au lieu de renvoyer le total toutes marques.
        unmatched=re.search(r"\b(?:chez|de la marque|pour|en|sur|avec)\s+([a-z][a-z ]*)$",rest)
        if unmatched and not re.match(r"(?:les?|la|des?|du|mon|ma|mes|ce|cette|ces|ses|un|une|tout|ligne|attente|global|moyenne|euros?|total|stock|vinted|ventes?|net|combien|seulement|chiffre|panier|benefice|ca|plus|moins|pourcentage|argent|marge|frais|boosts?|virements?)\b",unmatched[1]):
            return clarify("Je ne reconnais pas ce filtre dans le carnet. Indique une marque déjà enregistrée ou précise « toutes marques ».")
    inherited=follow or bool(brand) or (len(rest.split())<=5 and not specific)
    if (not brand and follow and previous in ("stock","draft","listed") and key in ("stock","draft","listed")
            and str(prev.get("brand")) in brands and not has("global|au total|en tout")):
        brand=str(prev["brand"])
    if not brand and not ranking and inherited and previous not in ("stock","draft","listed","pending","received") and key not in ("stock","draft","listed","pending","received") and str(prev.get("brand")) in brands and not has("global|toutes marques|au total|en tout"):
        brand=str(prev["brand"])
    if brand:
        if brand==str(prev.get("brand")) and prev.get("exclude") is True and not has(re.escape(brand)):
            exclusion=True
        rows=[i for i in rows if (plain(i.get("brand") or "")==brand)!=exclusion]
    window=specific
    if not window and inherited and previous in LABELS and previous not in ("stock","draft","listed","pending","received") and key not in ("stock","draft","listed","pending","received"):
        try:
            window=period_for(old,today)
        except ValueError:
            pass
    a,b,tag=window or (today.replace(day=1),today,"ce mois")
    label=("Depuis le début" if a==date.min else f"Le {a:%d/%m/%Y}" if a==b else f"Du {a:%d/%m/%Y} au {b:%d/%m/%Y}")
    if brand:
        label+=(" · hors " if exclusion else " · ")+brands[brand]
    def reply(msg,scope=label):
        return dict(message=msg+("\n"+scope if scope else ""),topic=key,period=tag,path="/dashboard",
                    context=dict(key=key,period=tag,brand=brand,ranking=ranking,exclude=exclusion,
                                 prior_period=re.sub(r"^(?:la |le )","",old) if prev.get("brand","")==brand else ""))
    if monthly:
        if exclusion or ranking or key not in ("sales","profit","revenue") or (specific and specific[0]!=date.min):
            return clarify("Je peux détailler tes ventes, ton CA ou ton bénéfice par mois sur les 12 derniers mois. Quel chiffre veux-tu voir ?")
        return monthly_report(rows,key,today,brands.get(brand, ""))
    if key in ("stock","draft","listed"):
        if specific and a!=today and not (follow and tag in ("au total","en tout")):
            return clarify("Je connais le stock actuel. Je ne peux pas reconstruire son état à cette date.")
        stock=[i for i in rows if i["status"]!="vendu"]
        if product:
            stock=[r for r in stock if any(words.get(w)==product for w in plain(r["name"]).split())]
        draft=sum(i["status"]=="a_publier" for i in stock)
        if key!="stock":
            stock=[i for i in stock if i["status"]==("en_ligne" if key=="listed" else "a_publier")]
        costs=[i["buy_price"] for i in stock if not i["buy_unknown"] and i["buy_price"] is not None]
        msg=f"{LABELS[key]} · {len(stock)} article(s). Coût connu · {eur(sum(costs))}."
        if key=="stock":
            msg+=f"\nEn ligne · {len(stock)-draft} · À publier · {draft}."
        if len(costs)<len(stock):
            msg+=f"\n{len(stock)-len(costs)} prix d’achat manquant(s)."
        tag=""
        answer=reply(msg,"Aujourd’hui"+((" · hors " if exclusion else " · ")+brands[brand] if brand else "")+
                     (" · titre contenant « "+product+" »" if product else ""))
        if product:
            answer["context"]["product"]=product
        return answer
    if key in ("received","pending"):
        if brand:
            return clarify("Les virements ne sont pas rattachés à une marque.")
        field="received_at" if key=="received" else "date"
        transfers=[t for t in carnet.transfers(con) if bool(t["received_at"])==(key=="received")
                   and (not specific or a.isoformat()<=t[field]<=b.isoformat())]
        if not specific:
            tag=""
        return reply(f"{LABELS[key]} · {eur(sum(t['amount'] for t in transfers))} ({len(transfers)}).",
                     label if specific else "Toutes dates")
    if ranking:
        if key not in ("sales","revenue","profit","basket","ratio"):
            return clarify("Tu veux classer tes marques par ventes, chiffre d’affaires ou bénéfice ?")
        groups=defaultdict(list)
        for i in rows:
            if i.get("brand"):
                groups[plain(i["brand"])].append(i)
        scores=[]
        for name,group in groups.items():
            score=stats(group,a,b)
            if score["sales"] and score[key] is not None:
                scores.append((score[key],brands[name],score["sales"]-score["missing"] if key in ("profit","ratio") else score["sales"]))
        scores.sort(reverse=not bool(has("moins|pires")))
        top=re.search(r"\btop ([1-9])\b",rest)
        lines=[f"{name} · {n} vente"+("s" if n!=1 else "") if key=="sales" else
               f"{name} · {fmt(key,value)} ({n} vente(s))" for value,name,n in scores[:int(top[1]) if top else 3]]
        if not lines:
            return reply("Pas de vente exploitable avec une marque renseignée.")
        return reply(LABELS[key]+" par marque"+(" · coûts connus" if key in ("profit","ratio") else "")+"\n"+"\n".join(lines))
    s=stats(rows,a,b)
    if not s["sales"] and key not in ("purchases","boost"):
        return reply("Aucune vente datée sur cette période.")
    if has("projection|projeter|fin du mois|fin de mois"):
        if key not in ("revenue","profit","sales") or a!=today.replace(day=1) or b!=today or (key=="profit" and s["missing"]):
            return clarify("Je peux extrapoler le CA ou les ventes du mois en cours. Pour le bénéfice, tous les coûts doivent être connus.")
        estimate=s[key]*calendar.monthrange(today.year,today.month)[1]/today.day
        return reply("Projection de fin de mois · "+(str(round(estimate))+" ventes" if key=="sales" else fmt(key,estimate))+
                     "\n"+render(key,s)+" à ce jour. Même rythme quotidien supposé, sans valoriser les invendus.")
    if key=="profit" and has("panier moyen"):
        n=s["sales"]-s["missing"]
        if not n:
            return reply("Bénéfice moyen indéterminé. Il manque les prix d’achat.")
        return reply(f"Bénéfice moyen par vente · {eur(s['profit']/n)} sur {n} vente(s) avant impôts et cotisations."+
                     (f"\nVentes exclues · {s['missing']} (coût inconnu)." if s["missing"] else ""))
    return reply(render(key,s))
