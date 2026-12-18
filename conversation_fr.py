"""Contexte court du carnet. Aucun texte libre ni ordre à rejouer."""
import re
from datetime import timedelta

import carnet
import coach
from copilot import plain

MEASURES = {
    "sales":"ventes", "revenue":"chiffre d affaires", "profit":"benefice",
    "basket":"panier moyen", "ratio":"pourcentage", "fees":"frais",
    "boost":"boosts", "purchases":"achats", "summary":"bilan",
}
STOCK = {"stock":"stock", "listed":"en ligne", "draft":"a publier"}
PERIOD_REF = re.compile(
    r"\b(?:(?:sur|pour|pendant|durant|a|dans) )?(?:(?:cette|la|une) (?:meme )?periode(?: la)?|"
    r"(?:ce|le) (?:meme )?(?:jour|mois|moment) la|le meme jour|le meme mois|la meme semaine|ces jours la)\b")
BACK = re.compile(r"(?:et )?(?:reviens|retourne|retour) (?:a |au |aux |sur )?(?:la |le |les |ma |mon )?"
                  r"(?:chiffres precedents|question precedente|chiffre precedent|calcul precedent|demande precedente|resultat precedent)")
HISTORY_LIMIT = 4


def frame(ctx, today, allow_pair=False):
    """N’accepter que des coordonnées de lecture. Les montants sont recalculés."""
    if not isinstance(ctx,dict):
        return None
    key,period,brand = (ctx.get(k,"") for k in ("key","period","brand"))
    if not all(isinstance(s,str) and len(s)<=100 for s in (key,period,brand)):
        return None
    if (ctx.get('pair') and not allow_pair) or key not in MEASURES or ctx.get("monthly") or plain(brand)!=brand:
        return None
    try:
        window=coach.period_for(period,today)
    except ValueError:
        return None
    if not window or window[2]!=period:
        return None
    result=dict(key=key,period=period,brand=brand,ranking=ctx.get("ranking") is True)
    if ctx.get("exclude") is True:
        result["exclude"]=True
    return result


def trail(ctx,today):
    history=ctx.get("history")
    if not isinstance(history,list):
        return []
    return [v for x in history[:HISTORY_LIMIT] if (v:=frame(x,today))]


def remember(prev,result,today):
    """Historique borné par conversation, porté par l’onglet et jamais partagé."""
    if result.get("clarify") or result.get("action") or result.get("ticket"):
        return result
    current=frame(result.get("context"),today)
    if not current:
        return result
    previous=frame(prev,today)
    history=trail(prev,today)
    if previous and current!=previous:
        history.insert(0,previous)
    if history:
        result["context"]["history"]=history[:HISTORY_LIMIT]
    return result


def ask(text):
    return dict(message=text,clarify=True,engine="direct")


def compare_brands(con,q,prev,today):
    rows=carnet.items(con)
    names={plain(r["brand"]):r["brand"] for r in rows if r.get("brand")}
    rest=" "+q+" "
    found=[]
    for name in sorted(names,key=len,reverse=True):
        if name and " "+name+" " in rest:
            found.append(name)
            rest=rest.replace(" "+name+" "," ")
    if len(found)<2:
        return None
    if len(found)!=2:
        return ask("Quelles sont les deux marques à comparer ?")
    rest=" ".join(rest.split())
    window=coach.period_for(rest,today)
    other=rest.replace(window[2],"",1) if window else rest
    allowed=coach.GRAMMAR | set("versus vs compare comparer ou qui le plus connu connus rentable gagne rapportent".split())
    key=coach.key_for(other) or str(prev.get("key",""))
    if key not in ("sales","profit","revenue","ratio","basket") or set(other.split())-allowed:
        return ask("Précise un seul indicateur et une période pour ces deux marques.")
    if not window and frame(prev,today,allow_pair=True):
        window=coach.period_for(prev["period"],today)
    a,b,tag=window or (today.replace(day=1),today,"ce mois")
    scores=[]
    for name in found:
        numbers=coach.stats([r for r in rows if plain(r.get("brand") or "")==name],a,b)
        value=numbers[key]
        label=coach.fmt(key,value) if numbers["sales"] else "aucune vente"
        if numbers["sales"] and key=="sales":
            label+=" vente" if value==1 else " ventes"
        if numbers["missing"] and key in ("profit","ratio"):
            label+=f" · {numbers['missing']} coût(s) inconnu(s)"
        scores.append((value,names[name]+" · "+label))
    scores.sort(key=lambda t:(t[0] is not None,t[0] or 0),reverse=True)
    return dict(topic=key,engine="direct",path="/dashboard",period=tag,
                message=f"{coach.LABELS[key]} du {a:%d/%m/%Y} au {b:%d/%m/%Y}\n"+"\n".join(t[1] for t in scores),
                context=dict(key=key,period=tag,pair=found))


def relative_period(q,prev,today):
    """« Le jour d'avant » est relatif à la dernière réponse, pas à aujourd'hui."""
    q=re.sub(r"\b(?:la )?veille\b","jour d avant",q)
    q=re.sub(r"\b(?:le )?lendemain\b","jour suivant",q)
    q=re.sub(r"^(?:la )?meme (?:question|demande|chose) (?:pour |sur )?","et ",q)
    step=re.search(r"\b(?:le )?(jour|mois|semaine) (d avant|d apres|suivante?|precedente?)\b",q)
    if not step or not frame(prev,today,allow_pair=True):
        return q
    a,b,_=coach.period_for(prev["period"],today)
    forward=step[2] in ("d apres","suivant","suivante")
    anchor=b+timedelta(days=1) if forward else a-timedelta(days=1)
    if a.year<2000:
        raise ValueError("Précise une date.")
    if step[1]=="mois":
        anchor=(b.replace(day=28)+timedelta(days=4) if forward else a.replace(day=1)-timedelta(days=1))
        tag=f"{coach.MONTHS[anchor.month-1]} {anchor.year}"
    elif step[1]=="semaine":
        monday=anchor-timedelta(days=anchor.weekday())
        sunday=min(today,monday+timedelta(days=6))
        if monday>today:
            raise ValueError("La période demandée est à venir.")
        tag=(f"du {monday.day} {coach.MONTHS[monday.month-1]} {monday.year} "
             f"au {sunday.day} {coach.MONTHS[sunday.month-1]} {sunday.year}")
    else:
        tag=f"{anchor.day} {coach.MONTHS[anchor.month-1]} {anchor.year}"
    prefix=re.sub(r"\b(?:si (?:on|tu) passes?|passons|passe|on passe|va) (?:a|au|a la) $","",q[:step.start()])
    return "et "+prefix+tag+q[step.end():]


def resolve(con,cfg,payload,today):
    """Traiter les références explicites avant la recherche d’un titre de pièce."""
    prev=payload["context"]
    if payload.get("article") or prev.get("key")=="brouillon":
        return None
    q=coach.normalize(payload["question"].replace("%"," pourcentage "))
    if BACK.fullmatch(q):
        history=trail(prev,today)
        if not history:
            return ask("Je n’ai pas de calcul précédent dans cette conversation.")
        saved=history[0]
        rows=carnet.items(con)
        if saved["brand"] and not any(plain(r.get("brand") or "")==saved["brand"] for r in rows):
            return ask("La marque de ce calcul ne figure plus dans le carnet.")
        return coach.respond(con,cfg,dict(question="idem",context=saved),today)
    if re.search(r"\b(?:impots?|cotisations?|urssaf|tva|net apres|fiscalite|supprime|efface|active|desactive|commande|envoie|confirme|modifie|ajoute|cree|note|enregistre|cherche|trouve|ouvre|affiche|va|montre|amene|emmene|aller|retourne|prepare|direction|acceder|consulter|afficher|ramene|redirige|conduis|annule|mets|corrige|remplace|automatique)\b",q):
        return None
    if re.search(r"\b(?:ou|versus|vs|compare|comparer|entre)\b",q):
        pair=compare_brands(con,q,prev,today)
        if pair:
            return pair
    original=q
    try:
        q=relative_period(q,prev,today)
    except (ValueError,OverflowError):
        return ask("La période demandée n’est pas disponible.")
    ref=PERIOD_REF.search(q)
    if ref:
        if not frame(prev,today,allow_pair=True):
            return ask("De quelle période parles-tu ? Indique par exemple « hier » ou « ce mois-ci ».")
        q="et "+PERIOD_REF.sub("",q).strip()
        if coach.period_for(q,today):
            return ask("Quelle période faut-il garder ?")
    if isinstance(prev.get("key"),str) and prev["key"] in STOCK and re.match(r"^(?:et|idem|pareil|plutot|uniquement|juste)\b",q):
        brand,_,rest=coach.identify_brand(q,carnet.items(con))
        if brand and not set(rest.split())-set("et idem pareil plutot uniquement juste chez sur pour avec en de du la le les".split()):
            q="et "+STOCK[prev["key"]]+" "+brand
    if prev.get("pair") and "global" not in q.split() and re.match(r"^(?:et|idem|pareil|plutot)\b",q):
        names=prev["pair"]
        if isinstance(names,list) and len(names)==2 and all(isinstance(n,str) and n and plain(n)==n and len(n)<=80 for n in names):
            stored={plain(r.get("brand") or "") for r in carnet.items(con)}
            if set(names)<=stored and not any(" "+n+" " in " "+q+" " for n in stored if n):
                return compare_brands(con,names[0]+" vs "+names[1]+" "+q,prev,today)
    if q==original and not ref and not re.search(r"\b(?:sauf|sans|hors|excepte|en excluant|a part|benefice|marge|stock|ventes|a publier|en ligne|panier moyen|chiffre d affaires|mon ca|combien de ca|pourcentage|periode|idem|plutot|seulement)\b",q):
        return None
    if re.search(r"\b(?:plus de|au moins|top|par mois|a perte|compare|versus|vs|comment|pourquoi|depuis \d+ jours|sur les deux|projection|si je|par jour|par euro|dormants?|objectif|diagnostic|evolution|baisse|par rapport au mois)\b",q):
        return None
    if not ref and re.search(r"\b(?:m a|m as|m ont|detail de|mon article|cette piece|ma veste)\b",q):
        return None
    if not ref and prev.get("key") in ("choix","piece","introuvable","simulation") and not re.search(r"\b(?:sans|sauf|hors)\b",q):
        return None
    # Faute d'un critère reconnu, laisser la recherche de pièce et le modèle essayer.
    result=coach.respond(con,cfg,dict(payload,question=q if ref or q!=original else payload["question"]),today)
    if result.get("topic") in (*MEASURES,*STOCK) and not result.get("clarify"):
        return dict(result,engine="direct")
    if ref or q!=original or ({"stock","sauf","sans","hors","excepte","excluant"} & set(q.split()) and result.get("clarify")):
        return result
    return None
