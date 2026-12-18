"""Rapports du carnet et du marché observé. Les calculs restent hors du modèle."""
import calendar
import math
import re
from collections import defaultdict
from datetime import date,timedelta
from statistics import median

import carnet
import coach
import pilotage
from assistant_actions import message, prefs
from commandes_copilote import normalized
from copilot import plain, eur


def known(rows):
    return [r for r in rows if carnet.profit(r) is not None]


def age(r,today):
    try:
        return max(0,((date.fromisoformat(r["sold_at"][:10]) if r["sold_at"] else today)
                      -date.fromisoformat(r["added_at"][:10])).days)
    except (TypeError,KeyError,ValueError):
        return None


def current(rows,today):
    return [r for r in rows if r["status"]=="vendu" and today.replace(day=1).isoformat()<=(r.get("sold_at") or "")[:10]<=today.isoformat()]


def stale(rows,today,limit):
    return sorted((r for r in rows if r["status"]!="vendu" and (age(r,today) or 0)>=limit),
                  key=lambda r:-(r["buy_price"] or 0))


def weak_brands(rows,today):
    """Deux fenêtres complètes de 21 jours. Ne conclure que sur des coûts connus."""
    groups=defaultdict(lambda:[[],[]])
    for row in rows:
        if row.get("brand") and row["status"]=="vendu" and row.get("sold_at"):
            try:
                days=(today-date.fromisoformat(row["sold_at"][:10])).days
            except ValueError:
                continue
            if 1<=days<=42:
                groups[plain(row["brand"])][(days-1)//21].append(row)
    drops=[]
    for recent,older in groups.values():
        if min(len(recent),len(older))<3 or any(carnet.profit(r) is None for r in recent+older):
            continue
        a,b=[sum(carnet.profit(r) for r in part)/len(part) for part in (recent,older)]
        if b>0 and b-a>=max(5,.20*b):
            drops.append((b-a,f"{recent[0]['brand']} · gain moyen {eur(a)} contre {eur(b)} sur deux périodes consécutives de 21 jours ({len(recent)} et {len(older)} ventes)."))
    return [text for _,text in sorted(drops,reverse=True)]


def lessons(rows,today):
    sold=known(rows)
    losses=sorted((r for r in sold if carnet.profit(r)<0),key=carnet.profit)
    lines=weak_brands(rows,today)[:2]
    if losses:
        lines.append(f"{len(losses)} ventes à perte · {eur(-sum(carnet.profit(r) for r in losses))} perdus sur tout le carnet. Revois le coût total de {losses[0]['name']} ({eur(carnet.profit(losses[0]))}).")
    errors=[]
    for r in sold:
        if r.get("forecast") and r["forecast"]>0:
            errors.append(r["sale_price"]*100/r["forecast"]-1)
    if len(errors)>=5 and median(errors)<-.05:
        lines.append(f"Reventes inférieures de {-median(errors):.0%} aux estimations en médiane sur {len(errors)} ventes. Simule un prix de sortie plus bas avant de fixer ton plafond.")
    if not lines:
        lines.append("Aucune perte ni baisse suffisamment documentée. Vérifie les prix d’achat manquants et les durées de stockage.")
    return message("\n".join(lines),path="/dashboard",options=["Quels articles liquider","Mon briefing"])


def briefing(con,today,quiet=False):
    p=prefs(con)
    if not p.get("alerts",True) and quiet:
        return message("")
    rows=carnet.items(con)
    sold=current(rows,today)
    ready=known(sold)
    missing=len(sold)-len(ready)
    gain=sum(map(carnet.profit,ready))
    limit=p.get("age",45)
    old=stale(rows,today,limit)
    alerts=[]
    if missing:
        alerts.append((f"{missing} vente(s) sans coût connu ce mois. Complète-les avant d’interpréter ta marge.","Ouvre mes ventes"))
    if old:
        cost=sum(r["buy_price"] or 0 for r in old if not r["buy_unknown"])
        alerts.append((f"{len(old)} invendu(s) depuis au moins {limit} jours · {eur(cost)} d’achats connus. Revois d’abord {old[0]['name'][:55]}.",
                       "Quels articles liquider"))
    declines=weak_brands(rows,today)
    if declines:
        alerts.append((declines[0],"Quelles sont mes erreurs"))
    if p.get("target") and not missing:
        rem=max(0,p["target"]-gain)
        alerts.append((f"Objectif mensuel · {eur(rem)} à gagner." if rem else "Objectif mensuel atteint sur les ventes du carnet.","Mon objectif mensuel"))
    due=[r for r in carnet.transfers(con) if not r["received_at"] and r["date"]<=(today-timedelta(days=7)).isoformat()]
    if due:
        alerts.append((f"{eur(sum(r['amount'] for r in due))} en attente de virement depuis au moins 7 jours. Vérifie les encaissements.","Ouvre mes virements"))
    if not quiet:
        low=con.execute("""SELECT tracker,COUNT(DISTINCT id) n FROM items
            JOIN trackers ON trackers.name=items.tracker WHERE trackers.active=1 AND first_seen>=?
            GROUP BY tracker HAVING COUNT(DISTINCT id)>=15 AND SUM(CASE WHEN status='sold' THEN 1 ELSE 0 END)=0
            ORDER BY n DESC LIMIT 1""",((today-timedelta(days=13)).isoformat(),)).fetchone()
        if low:
            alerts.append((f"{low['tracker']} · aucune vente observée parmi {low['n']} annonces apparues en 14 jours. Vérifie le ciblage.","Ouvre mes filtres"))
    if not alerts:
        return message("" if quiet else "Pas de priorité détectée avec les données disponibles.",path="/dashboard")
    chosen=alerts[:1 if quiet else 3]
    return message("\n".join(x[0] for x in chosen),options=[x[1] for x in chosen],path="/dashboard")


def goal(rows,today,target):
    if not target:
        return message("Quel bénéfice mensuel vises-tu ? Essaie « comment atteindre 2 000 euros ce mois ? ».")
    sold=current(rows,today)
    if len(known(sold))!=len(sold):
        return message("Le bénéfice du mois est incomplet. Renseigne les coûts manquants avant de calculer le nombre de ventes nécessaire.",path="/dashboard")
    gain=sum(map(carnet.profit,sold))
    remaining=round(max(0,target-gain),2)
    days=calendar.monthrange(today.year,today.month)[1]-today.day+1
    lines=[f"Objectif de {eur(target)} · {eur(gain)} réalisés avant impôts et cotisations."]
    if not remaining:
        return message(lines[0]+"\nObjectif atteint.",path="/dashboard")
    lines.append(f"Il reste {eur(remaining)} sur {days} j, aujourd’hui inclus, soit {eur(remaining/days)}/j.")
    recent=[r for r in rows if r["status"]=="vendu" and (today-timedelta(days=89)).isoformat()<=(r.get("sold_at") or "")[:10]<=today.isoformat()]
    good=known(recent)
    avg=sum(map(carnet.profit,good))/len(good) if good else 0
    if len(good)>=3 and avg>0:
        n=math.ceil(remaining/avg)
        lines.append(f"Environ {n} vente(s) si tu maintiens {eur(avg)} par vente. Moyenne de {len(good)} ventes à coût connu sur 90 jours, pertes comprises.")
        if len(good)!=len(recent):
            lines.append(f"{len(recent)-len(good)} vente(s) sans coût exclue(s) de la moyenne.")
        available=sum(r["status"]=="en_ligne" for r in rows)
        lines.append(f"{available} article(s) en ligne. Le stock ne garantit aucune vente.")
    else:
        lines.append("Il faut au moins trois ventes récentes à coût connu et un bénéfice moyen positif pour estimer le volume.")
    return message("\n".join(lines),path="/dashboard",options=["Quels articles liquider","Ma meilleure marque par jour"])


def diagnosis(rows,today):
    first=today.replace(day=1)
    last=first-timedelta(days=1)
    n=min(today.day,last.day)
    a=first.replace(day=n)
    b=last.replace(day=n)
    now=coach.stats(rows,first,a)
    old=coach.stats(rows,last.replace(day=1),b)
    title=f"Du 1 au {n} de chaque mois · {a:%m/%Y} contre {b:%m/%Y}"
    if now["missing"] or old["missing"] or not now["sales"] or not old["sales"]:
        return message(title+"\nComparaison du bénéfice impossible. Il manque des ventes ou des coûts d’achat.",path="/dashboard")
    def delta(k):
        return now[k]-old[k]
    costs=delta("revenue")-delta("profit")
    def signed(x):
        return ("+" if x>0 else "")+eur(x)
    lines=[title,f"Bénéfice {signed(delta('profit'))} · CA {signed(delta('revenue'))}",
           f"Ventes · {now['sales']} contre {old['sales']}. Panier moyen {signed(delta('basket'))}.",
           f"Coûts des ventes {signed(costs)} au total, dont frais {signed(delta('fees'))}."]
    if delta("profit")<0:
        lines.append("Les coûts ont augmenté plus vite que le CA." if delta("revenue")>=0 else
                     "Le CA a reculé. Compare les volumes et les prix moyens des deux périodes.")
    lines.append("Coûts incluant achats, frais et boosts du carnet. Les boosts peuvent être estimés.")
    return message("\n".join(lines),path="/dashboard")


def ranking(rows,today):
    groups=defaultdict(list)
    for r in known(rows):
        days=age(r,today)
        if r.get("brand") and r["buy_price"]>0 and days is not None:
            groups[plain(r["brand"])].append((r,max(1,days)))
    values=[]
    for group in groups.values():
        if len(group)<3:
            continue
        profit=sum(carnet.profit(r) for r,d in group)
        capital_days=sum(r["buy_price"]*d for r,d in group)
        values.append((100*profit/capital_days,group[0][0]["brand"],len(group),profit))
    if not values:
        return message("Il faut au moins trois ventes par marque avec un prix d’achat positif et deux dates pour comparer le rendement par jour.")
    lines=["Bénéfice par 100 € d’achat immobilisés et par jour"]
    lines.extend(f"{brand} · {eur(rate)}/j · {n} ventes · {eur(profit)} cumulés" for rate,brand,n,profit in sorted(values,reverse=True)[:5])
    return message("\n".join(lines)+"\nToutes périodes. Bénéfice cumulé divisé par la somme des coûts × jours en stock (1 jour minimum). Invendus exclus.",path="/dashboard")


def alternatives(con,rows,reference,today):
    # Une annonce suivie par plusieurs filtres ne compte qu’une fois.
    since=(today-timedelta(days=89)).isoformat()
    observed=con.execute("""SELECT id,brand,status,price,seller_id,first_seen FROM items
        WHERE currency='EUR' AND first_seen>=? AND first_seen<? AND brand!=''
        ORDER BY first_seen DESC,id LIMIT 50000""",(since,(today+timedelta(days=1)).isoformat()))
    groups=defaultdict(list)
    seen=set()
    for r in observed:
        if r["id"] not in seen:
            seen.add(r["id"])
            groups[plain(r["brand"])].append(r)
    def score(rs):
        sold=sum(r["status"]=="sold" for r in rs)
        sellers=len({r["seller_id"] for r in rs if r["seller_id"]})
        return sold/len(rs),sellers,sold
    if reference not in groups or score(groups[reference])[2]<5 or score(groups[reference])[1]<2:
        return message("Comparaison fragile. Il faut au moins 5 ventes observées et 2 vendeurs distincts pour la marque de référence sur 90 jours.",path="/opportunities/marques")
    history=defaultdict(list)
    for r in known(rows):
        if r["buy_price"]>0 and (r.get("sold_at") or "")[:10]>=since:
            history[plain(r.get("brand") or "")].append(carnet.profit(r)/r["buy_price"])
    rate,competition,_=score(groups[reference])
    candidates=[]
    for brand,rs in groups.items():
        ratio,sellers,count=score(rs)
        if not (brand!=reference and 2<=sellers<competition and count>=5 and ratio>=rate):
            continue
        if len(history[brand])<3 or len(history[reference])<3:
            continue
        roi=median(history[brand])
        if roi>median(history[reference]):
            candidates.append((roi,rs[0]["brand"],sellers,ratio,count))
    title=f"{groups[reference][0]['brand']} · {rate:.0%} vendus, {competition} vendeurs visibles sur 90 jours."
    if not candidates:
        return message(title+"\nAucune alternative vérifiée. Il faut aussi 3 ventes personnelles à coût positif par marque pour comparer les rendements.",path="/opportunities/marques")
    lines=[title]+[f"{name} · {ratio:.0%} vendus ({n}) · {s} vendeurs · rendement médian personnel {roi:.0%}"
                   for roi,name,s,ratio,n in sorted(candidates,reverse=True)[:3]]
    return message("\n".join(lines)+"\nÉchantillon suivi, limité aux 50 000 observations récentes. Le nombre de vendeurs est un indice de concurrence.",path="/opportunities/marques")


def strategy(con,cfg,p):
    if not any(k in p for k in ("brands","budget","gain")):
        return message("Je n’ai pas encore tes critères. Essaie « retiens mon budget de 90 € et ma marge minimum de 30 € ».")
    matches=[]
    from recherche_locale import for_display
    for r in for_display(con,pilotage.stream(con,cfg)):
        if not r.get("url") or r.get("reasons") or r.get("gain") is None or r.get("paid") is None:
            continue
        if p.get("brands") and plain(r.get("brand") or "") not in map(plain,p["brands"]):
            continue
        if r["paid"]>round(p.get("budget",1000000)*100) or r["gain"]<round(p.get("gain",0)*100):
            continue
        matches.append(r)
    matches.sort(key=lambda r:r["gain"],reverse=True)
    picks=[dict(url=r["url"],label=f"{r['title'][:45]} · {eur(r['paid']/100)} estimés · marge estimée {eur(r['gain']/100)}") for r in matches[:3]]
    return message(("Meilleures marges estimées du flux selon tes critères." if picks else "Aucune annonce suffisamment étayée dans le flux récent pour tes critères."),picks=picks,path="/feed")

def respond(con,cfg,payload,today):
    raw=payload["question"]
    q=coach.normalize(raw)
    if payload.get("article") or re.search(r"\b(?:active|supprime|efface|achete moi|apres impots|tva|net apres|cotisations)\b",q):
        return None
    if re.search(r"\b(?:mes priorites|mon briefing|briefing du jour|plan du jour|que faire aujourd hui|je dois faire quoi|par quoi commencer|qu est ce que je dois faire|quelles sont mes priorites)\b",q):
        return briefing(con,today)
    if re.search(r"\b(?:selon ma strategie|ma strategie habituelle|selon mes criteres|selon mes preferences|selon mon profil|avec mon budget|adaptees a mon profil)\b",q):
        return strategy(con,cfg,prefs(con))
    if re.search(r"\b(?:mes erreurs|mes mauvaises decisions|mes erreurs passees|ou je perds|ou est ce que je perds|marques en baisse|marques qui baissent)\b",q):
        return lessons(carnet.items(con),today)
    if "marque" in q and re.search(r"\b(?:comme|aussi bien que|similaires? a|alternative a|alternatives a)\b",q):
        names=[plain(r[0]) for r in con.execute("SELECT DISTINCT brand FROM items WHERE brand IS NOT NULL AND brand!='' LIMIT 10000")]
        hits={name for name in names if name and (" "+name+" ") in (" "+q+" ")}
        if len(hits)!=1:
            return message("Précise une seule marque de référence présente dans Explorer.")
        return alternatives(con,carnet.items(con),hits.pop(),today)
    if not re.search(r"\b(?:liquider|dormants?|objectif|atteindre|reinvestir|reinjection|pourquoi|diagnostic|baisse|baissent|boosts?|par euro|par jour|rendement|capital immobilise|rentable par|argent dort)\b",q):
        return None
    p=prefs(con)
    rows=carnet.items(con)
    if re.search(r"\b(?:liquider|invendus dormants|stock dormant|argent dort)\b",q):
        olds=stale(rows,today,p.get("age",45))
        if not olds:
            return message("Aucun invendu au-delà du seuil de "+str(p.get("age",45))+" jours.",path="/dashboard")
        lines=["À revoir en priorité, par coût immobilisé"]
        for r in olds[:4]:
            lines.append(f"{r['name']} · {age(r,today)} j · "+(eur(r["buy_price"]) if r["buy_price"] is not None else "achat inconnu"))
        return message("\n".join(lines)+"\nVérifie prix et photos avant de baisser. Je n’ai modifié aucune annonce.",path="/dashboard")
    if "boost" in q and re.search(r"\b(?:rentables?|efficaces?|valent|rapportent|utile|marche)\b",q):
        sold=known(rows)
        boosted=[r for r in sold if carnet.boost_cost(r)>0]
        if not boosted:
            return message("Aucune vente boostée à coût connu dans le carnet.")
        paid=sum(map(carnet.boost_cost,boosted))
        gain=sum(map(carnet.profit,boosted))
        real=sum(r["boost_mode"]=="reel" and r["boost_paid"] is not None for r in boosted)
        lines=[f"{len(boosted)} vente(s) boostée(s), toutes périodes · boosts {eur(paid)} dont {real} montants renseignés.",
               f"Bénéfice après boosts · {eur(gain)}. {sum(carnet.profit(r)<=0 for r in boosted)} vente(s) sans profit."]
        lines.extend(r["name"][:65]+" · "+eur(carnet.profit(r))+" après "+eur(carnet.boost_cost(r))+" de boost"
                     for r in sorted(boosted,key=carnet.profit,reverse=True)[:3])
        return message("\n".join(lines)+"\nLe carnet ne permet pas de savoir si le boost a provoqué la vente. Les invendus sont exclus.",path="/dashboard")
    if "marque" in q and re.search(r"\b(?:par jour|par euro|rendement)\b",q):
        return ranking(rows,today)
    if ("pourquoi" in q or "diagnostic" in q or "baisse" in q) and re.search(r"\b(?:benefice|marge|ventes|ca|chiffre|profit|diagnostic)\b",q):
        return diagnosis(rows,today)
    if re.search(r"\b(?:objectif|atteindre)\b",q) and not re.search(r"\b(?:vente|ca|chiffre d affaires|par an|par semaine)\b",q):
        amounts=re.findall(r"\d+(?:[.,]\d+)?",re.sub(r"(?<=\d)[ \u202f\u00a0](?=\d{3}\b)","",normalized(raw)))
        if len(amounts)>1 or re.search(r"[%$£−-]|\b(?:dollars?|usd|gbp)\b",raw):
            return message("Indique un seul objectif mensuel de bénéfice en euros.")
        return goal(rows,today,float(amounts[0].replace(",",".")) if amounts else p.get("target"))
    if "reinvestir" in q:
        m=re.search(r"(\d{1,3})\s*%",raw)
        sold=current(rows,today)
        if not sold or len(known(sold))!=len(sold):
            return message("Je n’ai pas un bénéfice complet ce mois-ci. Renseigne les coûts manquants.")
        gain=sum(map(carnet.profit,sold))
        rates=[int(m[1])] if m and int(m[1])<=100 else [25,50,75]
        return message(f"Sur {eur(gain)} de bénéfice du mois avant impôts et cotisations, hypothèses de réinvestissement\n"+
                       "\n".join(f"{r} % · {eur(max(0,gain)*r/100)}" for r in rates)+
                       "\nC’est une simulation. La trésorerie disponible, les réserves et les dépenses à venir ne sont pas connues.")
    return None
