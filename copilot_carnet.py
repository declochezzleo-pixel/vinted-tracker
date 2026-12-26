"""Questions de pilotage sur le carnet local, calculées sur les lignes vérifiables."""
from collections import defaultdict
from datetime import timedelta
import re
import carnet
from copilot import eur, MONTHS


def months(con,today,q,context):
    year=re.search(r"\b(20\d\d)\b",q)
    year=year[1] if year else str(today.year) if "cette annee" in q else context.get("year","")
    metric=context.get("metric","profit")
    if re.search(r"\b(?:ca|chiffre|encaisse|recettes)\b",q):
        metric="ca"
    elif re.search(r"\b(?:volume|nombre|ventes|quantite)\b",q):
        metric="volume"
    elif re.search(r"\b(?:benefice|marge|profit|gagne|rentable)\b",q):
        metric="profit"
    index={"profit":0,"ca":1,"volume":2}.get(metric,0)
    data=defaultdict(list)
    for item in carnet.items(con):
        d=item.get("sold_at") or ""
        if item["status"]=="vendu" and d and d<=today.isoformat() and (not year or d[:4]==year):
            data[d[:7]].append(item)
    rows=[]
    for month,sales in data.items():
        known=[x for x in sales if carnet.profit(x) is not None]
        if not known and not index:
            continue
        totals=(round(sum(carnet.profit(x) for x in known),2),sum(x["sale_price"] or 0 for x in sales),len(sales))
        name=MONTHS[int(month[5:])-1].replace("fev","fév").replace("aout","août").replace("dec","déc")+" "+month[:4]
        if month==today.isoformat()[:7]:
            name+=" (en cours)"
        note=f" · {len(sales)-len(known)} coût(s) inconnu(s)" if len(known)<len(sales) else ""
        rows.append((totals[index],f"{name} · {eur(totals[0]) if known else 'inconnu'} de bénéfice · {eur(totals[1])} de CA · {len(sales)} ventes"+note))
    low=bool(re.search(r"\b(pire|moins|faible)\b",q))
    rows.sort(key=lambda t:t[0], reverse=not low)
    label=["bénéfice sur coûts connus","chiffre d’affaires","nombre de ventes"][index]
    intro=("Ton mois le plus faible" if low else "Ton meilleur mois")+" selon le "+label if len(rows)>1 else "Il faut au moins deux mois renseignés pour comparer."
    return dict(topic="mensuel",context=dict(metric=metric,year=year),path="/dashboard",
                message=intro+"\n\n"+"\n".join(x[1] for x in rows[:6]),
                suggestions=["Et en chiffre d’affaires ?","Et en nombre de ventes ?","Mon pire mois","Compare ce mois et le mois dernier"])


def analyse(con,today,q,previous,context):
    monthly=previous=="mensuel" and re.fullmatch(r"(?:et |plutot )?(?:en |par |pour |le )?(?:chiffre d affaires?|ca|volume|nombre de ventes|benefice|ventes|20\d\d)",q)
    if monthly or re.search(r"\b(?:(?:meilleur|pire|meilleurs|pires|classement des|compare mes|compare les) mois|(?:quel|sur quel|en quel|le) mois .*?(?:le plus|le moins|rentable|rapporte|mieux|record)|mois par mois)\b",q):
        return months(con,today,q,context if previous=="mensuel" else {})
    if re.search(r"\b(?:a perte|mes pertes|perdu de l argent|fait perdre|pires ventes|meilleures ventes|ma meilleure vente|ma pire vente|mes articles les plus rentables)\b",q) and not re.search(r"\b(?:si je|si j|vendre a perte)\b",q):
        items=[x for x in carnet.items(con) if x["status"]=="vendu"]
        since=today.replace(day=1) if "ce mois" in q else today-timedelta(days=today.weekday()) if "cette semaine" in q else None
        if since:
            items=[x for x in items if since.isoformat()<=(x["sold_at"] or "")<=today.isoformat()]
        top="meilleure" in q or "plus rentables" in q
        known=[x for x in items if carnet.profit(x) is not None]
        rows=sorted(known,key=carnet.profit,reverse=top)
        if not top and "pire" not in q:
            rows=[x for x in rows if carnet.profit(x)<0]
        scope="depuis le "+since.strftime("%d/%m/%Y") if since else "tout le carnet"
        lines=[f"{len(rows)} ventes · {scope} · {len(items)-len(known)} coûts inconnus exclus"]
        lines.extend(f"{x['name']} · {eur(carnet.profit(x))} après frais et boosts" for x in rows[:4])
        return dict(topic="ventes",navigate="/dashboard?tab=ventes",message="\n".join(lines))
    if re.search(r"\b(?:argent|combien|capital|sous|fric|euros|budget)\b",q) and re.search(r"\b(?:bloque|immobilise|dort|dorment|placards?|invendus?)\b",q) and not re.search(r"\b(?:et combien|mes ventes|bilan|vendu)\b",q):
        rows=[x for x in carnet.items(con) if x["status"]!="vendu"]
        known=[x for x in rows if not x["buy_unknown"] and x["buy_price"] is not None]
        known.sort(key=lambda x:x["buy_price"], reverse=True)
        amount=sum(x["buy_price"] for x in known)
        pending=sum(x["buy_price"] for x in known if x["status"]=="a_publier")
        lines=[f"{eur(amount)} immobilisés dans {len(known)} pièces au coût connu, dont {eur(pending)} encore à publier. {len(rows)-len(known)} coûts inconnus."]
        if known:
            lines.append("Les plus gros montants à débloquer")
            lines.extend(f"{x['name']} · {eur(x['buy_price'])} · "+("à publier" if x["status"]=="a_publier" else "en ligne") for x in known[:3])
        return dict(topic="stock",navigate="/dashboard?tab=stock",message="\n".join(lines),suggestions=["Quel stock relancer ?","Mes priorités"])
