"""Affiner les annonces du flux sans quitter la conversation."""
import re
from decimal import Decimal
import json

import filtres
import pilotage
from assistant_actions import money, message
from commandes_copilote import normalized, PRICE, preview
from copilot import plain, eur


def price_cap(total,cfg):
    lo,hi=0,round(total*100)
    while lo<hi:
        mid=(lo+hi+1)//2
        if pilotage.cost(dict(price=Decimal(mid)/100,currency="EUR"),cfg)<=round(total*100):
            lo=mid
        else:
            hi=mid-1
    return lo/100


def exclusions(con):
    result={}
    for name,meta in con.execute("SELECT name,meta FROM trackers WHERE meta LIKE '%vt_exclude%'"):
        try:
            val=json.loads(meta).get("vt_exclude")
            if isinstance(val,str) and val:
                result[name]=val
        except (ValueError,AttributeError):
            continue
    return result


def excluded(row,terms):
    text=plain(row.get("title","")+" "+row.get("brand",""))
    if terms=="noir":
        return bool(re.search(r"\b(?:noire?s?|black)\b",text))
    return bool(terms and terms in text)


def for_display(con,rows):
    exclude=exclusions(con)
    return [r for r in rows if not excluded(r,exclude.get(r.get("tracker","")))]


def list_matches(con,cfg,fields):
    query=fields["query"]
    budget=money(fields["budget"],positive=True) if fields.get("budget") else None
    gain=money(fields["min_gain"]) if fields.get("min_gain") else None
    avoid=fields.get("exclude")
    tokens=plain(query).split()
    if not tokens:
        return message("Précise les mots-clés.")
    rows=[]
    for r in for_display(con,pilotage.stream(con,cfg)):
        if not r.get("url") or r.get("paid") is None or excluded(r,avoid):
            continue
        text=plain(" ".join(str(r.get(k) or "") for k in ("title","brand","size","condition","tracker")))
        if not all(token in text for token in tokens):
            continue
        if budget is not None and r["paid"]>round(budget*100):
            continue
        if gain is not None and (r.get("gain") is None or r["gain"]<round(gain*100)):
            continue
        rows.append(r)
    rows.sort(key=lambda r:(bool(r.get("reasons")), -(r.get("gain") if r.get("gain") is not None else -10**8)))
    notes=[f"{len(rows)} annonce(s) du flux · {query}"]
    if budget is not None:
        notes.append(f"coût estimé ≤ {eur(budget)}")
    if gain is not None:
        notes.append(f"marge estimée ≥ {eur(gain)}")
    if avoid:
        notes.append("sans « "+avoid+" » dans le titre ou la marque")
    picks=[]
    for r in rows[:3]:
        suffix=" · à vérifier" if r.get("reasons") else ""
        if r.get("gain") is not None:
            suffix+=f" · marge estimée {eur(r['gain']/100)}"
        picks.append(dict(label=f"{r['title'][:45]} · {eur(r['paid']/100)}{suffix}",url=r["url"]))
    ctx=dict(key="recherche",fields=fields,ids=[str(r["id"]) for r in rows[:3]])
    options=["Crée un filtre avec cette recherche"]
    if not avoid:
        options.append("Ouvre les résultats")
    return message(" · ".join(notes)+".\nSélection récente de 60 annonces maximum. Prix non garantis.",
                   context=ctx,picks=picks,options=options)


def follow(con,cfg,payload):
    ctx=payload.get("context",{})
    if ctx.get("key")!="recherche":
        return None
    f=ctx.get("fields")
    if (not isinstance(f,dict) or not f.get("query") or
        any(k not in ("query","budget","min_gain","exclude") or not isinstance(v,str) or len(v)>60 for k,v in f.items())):
        return message("Précise une nouvelle recherche.")
    f=f.copy()
    text=normalized(payload["question"])
    q=plain(text)
    if q in ("ouvre les resultats","affiche le resultat","voir les annonces","ouvre la selection"):
        if f.get("exclude"):
            return message("Pour conserver les exclusions, utilise les annonces sélectionnées dans la conversation.",context=ctx)
        return message("Ouverture du flux.",context=ctx,action=dict(kind="search",fields=f))
    m=re.fullmatch(r"(?:et )?(?:enleve|retire|exclus|sans|pas de) (?:(?:les |le |la |modeles? |vestes? |couleur )*)([a-z]{3,24})(?: et (?:cree|fais)(?: moi)? un filtre.*)?",q)
    combine=bool(m and " et " in q)
    if m:
        f["exclude"]="noir" if m[1].startswith("noir") else m[1]
    if combine or re.fullmatch(r"(?:cree|fais|prepare)(?: moi)? (?:un |le )?filtre(?: avec (?:ca|cela|le reste|cette recherche|ces criteres))?",q):
        fields={"search_text":f["query"]}
        if f.get("budget"):
            cap=price_cap(money(f["budget"],positive=True),cfg)
            if cap<.01:
                return message("Le budget ne couvre pas les frais configurés.")
            fields["price_to"]=f"{cap:.2f}"
        draft=preview("filter",fields)
        if f.get("exclude"):
            draft["context"]["fields"]["exclude"]=f["exclude"]
            draft["options"]=["Annule le brouillon"]
        if f.get("min_gain"):
            draft["notice"]="La marge minimale ne s’applique qu’à la sélection du flux, pas au filtre Vinted."
        return draft
    if m:
        return list_matches(con,cfg,f)
    edit=re.fullmatch(r"(?:et |non |mets |plutot |budget |avec |a |jusqu'a |sous |maximum |marge |minimum |une |de |max |mini )*"+PRICE+
                      r"(?: maximum| max| frais compris| tout compris| de marge| minimum| minimum de marge)*",text)
    if edit:
        f["min_gain" if "marge" in text else "budget"]=edit[1].replace(",",".")
        return list_matches(con,cfg,f)
    return None
