"""Recherche locale. Le plan du modèle ne peut appeler que des fonctions de lecture connues."""
import re
import carnet
import copilot
import copilot_local
import copilot_market

PERSONAL = re.compile(r"\b(?:mes ventes|mon (?:bilan|ca|benefice|chiffre)|mes (?:frais|resultats|revenus|benefices)|j ai (?:gagne|vendu|fait)|ventes du mois|mon argent)\b")
STOCK = re.compile(r"\b(?:dressing|invendus?|stock|immobilise|immobilisee|dort|dorment|publier|capital bloque|sourcer|ecouler|ce que j ai en ligne)\b")
DECISION = re.compile(r"\b(?:conseilles?|devrais|faut il|dois je|devrais je|faudrait|priorite|privilegier|strategie|arbitrer|concentrer|rentabiliser|optimiser|ameliorer|vaut mieux|tu ferais|miser|miserais)\b")


def route(prompt,q):
    """Le texte original reste la seule source des dates, prix et critères d'achat."""
    plan=copilot_local.plan(prompt)
    main=plan.get("source","")
    angle=plan.get("angle")
    if main in ("pistes","conseil","flux","marques_marche","categories","niches","tendances") and angle in ("sourcing","petit_budget","forte_marge","autre_piste","expliquer_piste"):
        return "pistes",plan
    if main in ("stock","bilan","conseil","marques") and angle in ("capital_immobilise","meilleur_mois","pertes"):
        return "analyse_carnet",plan
    if main in ("categories","marques_marche","tendances","niches","flux") and plan.get("operation")=="recommander" and not re.search(r"\b(marques?|categories?|tendances?|flux|annonces?|niches?|statistiques|mes ventes)\b",q):
        return "pistes",plan
    tools={main,plan.get("complement","")}
    decision=bool(DECISION.search(q))
    inventory=bool(STOCK.search(q))
    accounts=bool(PERSONAL.search(q))
    if (inventory and accounts) or (decision and inventory) or {"stock","bilan"}<=tools:
        return "activite",plan
    if main in ("categories","marques_marche","tendances","niches"):
        if plan.get("operation")=="expliquer" and not re.search(r"\b(?:marques?|categories?|tendances?|niches?)\b",q):
            return "conseil",plan
        if main=="tendances" and plan.get("operation") in ("comparer","recommander") and not re.search(r"\b(?:hausse|progresse|progressent|monte|tendance)\b",q):
            main="categories"
    if main=="article" and not re.search(r"\b(?:article|annonce|celle|celui|prix|offre)\b",q):
        main="conseil"
    if main=="simulation" and not re.search(r"\d",q):
        main="conseil"
    if plan.get("operation")=="preciser" and not inventory and not accounts:
        return "precision",plan
    return main,plan


def activity(con,cfg,text,today,plan):
    """Combiner résultats de vente et stock à la date courante, sans considérer le stock comme du bénéfice."""
    import pilotage
    q=copilot.plain(text)
    items=carnet.items(con)
    stock=[r for r in items if r["status"]!="vendu"]
    pending=[r for r in stock if r["status"]=="a_publier"]
    costs=[i["buy_price"] for i in stock if not i["buy_unknown"] and i["buy_price"] is not None]
    report=copilot.answer(con,text,today=today,forced="bilan")
    lines=[f"Stock actuel · {len(stock)} pièces, dont {len(pending)} à publier. Coût connu · {copilot.eur(sum(costs))}."]
    if len(costs)<len(stock):
        lines.append(f"{len(stock)-len(costs)} coûts d’achat manquants.")
    tasks=pilotage.priorities(items,today)
    if pending:
        top=sorted(pending,key=lambda r:r["added_at"] or "9999")[:3]
        lines.insert(0,"Avant de racheter, mets en vente les pièces déjà payées. Commence par les plus anciennes.\n"+"\n".join("• "+i["name"] for i in top))
    elif tasks:
        lines.insert(0,"Première action · "+tasks[0][0]+".")
    lines.append(report["message"])
    if report.get("period")=="ce mois":
        month=carnet.summary(con,start=today.replace(day=1).isoformat(),end=today.isoformat())
        if costs and len(costs)==len(stock) and month["n_ventes"] and not month["inconnus"]:
            delta=month["benefice"]-sum(costs)
            lines.insert(0,"Le bénéfice du mois "+("dépasse le coût du stock de " if delta>=0 else "est inférieur au coût du stock de ")+copilot.eur(abs(delta))+".")
            lines.append("Cette comparaison ne mesure pas la trésorerie disponible.")
            if re.search(r"\b(?:ca|chiffre d affaires|ventes|recettes)\b",q):
                delta_ca=month["ca"]-sum(costs)
                lines.insert(0,"Le chiffre d’affaires du mois "+("dépasse le coût du stock de " if delta_ca>=0 else "est inférieur au coût du stock de ")+copilot.eur(abs(delta_ca))+".")
    out=dict(topic="activite",period=report.get("period",""),message="\n\n".join(lines),path="/dashboard",
             suggestions=["Quel stock relancer ?","Compare ce mois et le mois dernier","Mes meilleures marques sur 30 jours"])
    if ("flux" in (plan.get("source"),plan.get("complement")) or re.search(r"\b(?:flux|pepites|bonnes affaires)\b",q)):
        result=copilot.insights(con,"Pépites",cfg)
        out["message"]+="\n\nFlux direct · "+result["message"]
        out["picks"]=result.get("picks",[])
    return out


def clarify():
    return dict(topic="precision",message="Quelle décision veux-tu prendre ? Je peux partir de ton carnet, des ventes observées sur le marché ou d’un prix d’achat.",
                suggestions=["Analyse mon stock et mes ventes","Quelles catégories se vendent le mieux ?","Achat 40 €, revente 90 €, frais 5 €"])


def combine(con,cfg,text,today,plan):
    """Réunir deux résultats indépendants sans confier leurs calculs à la génération."""
    import coach
    import atelier
    main,other=plan.get("source"),plan.get("complement")
    if not main or not other or main==other:
        return
    if {main,other}=={"stock","bilan"}:
        return activity(con,cfg,text,today,plan)
    def market(axis):
        return copilot_market.respond(con,cfg,copilot_market.intent("niche" if axis=="niches" else "", "", {},forced=axis))
    readers={
        "stock":("Stock actuel",lambda:copilot.answer(con,"Mon stock",today=today,forced="stock")),
        "bilan":("Ventes personnelles",lambda:copilot.answer(con,text,today=today,forced="bilan")),
        "marques":("Ton carnet",lambda:copilot.answer(con,text,today=today,forced="marques")),
        "attente":("Virements",lambda:copilot.answer(con,"Virements",today=today,forced="attente")),
        "filtres":("Tes filtres",lambda:coach.filters(con)),
        "priorites":("Priorités",lambda:atelier.query(con,cfg,"Mes priorités",None)),
        "tendances":("Marques en progression",lambda:atelier.query(con,cfg,"Quelles marques progressent ?",None)),
        "flux":("Flux direct",lambda:copilot.insights(con,"Pépites "+text,cfg)),
        "niches":("Niches",lambda:market("niches")),
        "categories":("Catégories observées",lambda:market("categories")),
        "marques_marche":("Marques observées",lambda:market("marques_marche")),
    }
    if not {main,other}<=readers.keys():
        return
    answers=[readers[key][1]() for key in (main,other)]
    out=dict(answers[0])
    out.update(ai=True,message="\n\n".join(readers[k][0]+"\n"+r["message"] for k,r in zip((main,other),answers)))
    if answers[1].get("picks"):
        out["picks"]=answers[1]["picks"]
    return out
