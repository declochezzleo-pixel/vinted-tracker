"""Comparables et incertitude. Données locales uniquement, prix en centimes."""
from collections import Counter
from datetime import date, datetime, timedelta
from statistics import median
import math
import re
from purchase.analysis import norm
from purchase.safety import cents

# Termes de modèles, jamais déduits de la seule marque.
EXTRA = {
    "barbour": ("border","international","bristol","durham","spey","solway zipper","gamefair"),
    "ralph lauren": ("harrington","bayport","bi swing","swing top"),
    "polo ralph lauren": ("harrington","bayport","bi swing","swing top"),
    "patagonia": ("retro x","better sweater","nano puff","down sweater","synchilla"),
    "filson": ("mackinaw cruiser","tin cloth","short lined cruiser"),
    "saint james": ("minquiers","meridien","binic","matelot"),
    "adidas": ("samba","gazelle","spezial","campus","stan smith"),
    "nike": ("air force 1","dunk","air max 90","air max 95","air max 97","air max 1"),
    "sezane": ("gaspard","barry","othello","emile","achille"),
    "levi s": ("501","502","505","511","512","550","568"),
}
DEFECT = re.compile(r"\b(?:accroc|trou|troue|trouee|tache|tachee|abime|abimee|defaut|dechire|dechiree|reparer|casse|cassee|replica|replique|copie|fake|contrefacon|lot|hs|damaged|stain|broken)s?\b")


def model(title,brand):
    import live
    name = norm(brand)
    text = " "+norm(title).replace("moth tech","mothtech")+" "
    base = getattr(live,"MODELS",{}).get(str(brand or "").strip().casefold(),())
    matches = {w for w in (*base,*EXTRA.get(name,())) if " "+norm(w)+" " in text}
    return " / ".join(sorted(matches))


def precision(row, sales, today):
    """Sous-ensemble strict de la sélection du marché, une observation par annonce."""
    key = model(row["title"],row["brand"])
    size = norm(row.get("size"))
    selected = {}
    for sale in sales:
        try:
            sid = str(sale["id"])
            sold = date.fromisoformat(sale["sold_at"][:10])
            if (not sale["id"] or sid==str(row["id"]) or not sale.get("seller_id")
                or str(sale["seller_id"])==str(row.get("seller_id"))
                or norm(sale.get("brand"))!=norm(row["brand"])
                or not size or norm(sale.get("size"))!=size
                or not row["condition"] or norm(sale.get("condition"))!=norm(row["condition"])
                or not row["catalog_id"] or sale.get("catalog_id")!=row["catalog_id"]
                or not 0 <= (today-sold).days <= 30 or sale.get("currency","EUR")!="EUR"
                or not sale.get("title") or DEFECT.search(norm(sale["title"]))
                or model(sale["title"],sale["brand"])!=key):
                continue
            cents(sale["price"])
            selected.setdefault(sid,sale)
        except (ValueError,TypeError,KeyError):
            continue
    return key,list(selected.values())


def elapsed(con,sales):
    """Délai de détection à vente uniquement. Aucun délai inventé pour une annonce non datée."""
    if len(sales)<5:
        return None
    ids = {str(s["id"]):s["sold_at"] for s in sales}
    marks = ",".join("?" for _ in ids)
    rows = con.execute(f"""SELECT id,MIN(first_seen) FROM items
        WHERE id IN ({marks}) AND status='sold' GROUP BY id""",tuple(ids))
    days = []
    for sid, first in rows:
        try:
            end = datetime.fromisoformat(ids[str(sid)].replace("Z","+00:00"))
            begin = datetime.fromisoformat(first.replace("Z","+00:00"))
            span = (end-begin).total_seconds()
            if span>0:
                days.append(math.ceil(span/86400))
        except (ValueError,TypeError,AttributeError,KeyError):
            continue
    if len(days)<5:
        return None
    days.sort()
    return dict(n=len(days),low=days[(len(days)-1)//4],high=days[3*(len(days)-1)//4],
                middle=round(median(days)))


def seasonal(con,row,today,key,cache):
    """Contexte annuel comparable. Aucune prime de prix et aucun effet sur le paiement."""
    if not key:
        return None
    import market_sales
    signature = market_sales.product_key(row["brand"],row["title"],row["catalog_id"])
    if not signature:
        return None
    cache_key=(signature,key,norm(row["condition"]),norm(row["size"]),row["catalog_id"],row.get("seller_id"))
    if cache_key in cache:
        return cache[cache_key]
    cache[cache_key]=None
    # Même saison l'an passé, comparée aux deux périodes voisines de 90 jours.
    ref = today-timedelta(days=365)
    rows = con.execute("""SELECT id,title,price,sold_at,seller_id,size,condition,brand,catalog_id
        FROM items WHERE brand=? COLLATE NOCASE AND catalog_id=? AND currency='EUR'
        AND status='sold' AND sold_at>=? AND sold_at<? ORDER BY sold_at DESC LIMIT 2001""",
        (row["brand"],row["catalog_id"],str(ref-timedelta(days=135)),str(ref+timedelta(days=135)))).fetchall()
    if len(rows)>2000:
        return None
    groups=[[],[],[]]
    seen=set()
    for r in rows:
        if (r["id"] in seen or r["id"]==row["id"] or not r["seller_id"]
            or str(r["seller_id"])==str(row.get("seller_id"))
            or norm(r["size"])!=norm(row["size"]) or norm(r["condition"])!=norm(row["condition"])
            or DEFECT.search(norm(r["title"])) or model(r["title"],r["brand"])!=key
            or market_sales.product_key(r["brand"],r["title"],r["catalog_id"])!=signature):
            continue
        try:
            bucket=((date.fromisoformat(r["sold_at"][:10])-ref).days+135)//90
            price=cents(r["price"])
        except (TypeError,ValueError):
            continue
        if 0<=bucket<3:
            groups[bucket].append((price,r["seller_id"]))
            seen.add(r["id"])
    medians=[]
    for group in groups:
        counts=Counter(seller for _,seller in group)
        if len(group)<8 or len(counts)<4 or max(counts.values())*2>len(group):
            return None
        medians.append(median(p for p,_ in group))
    delta=round(100*(medians[1]/median([medians[0],medians[2]])-1))
    cache[cache_key]=dict(delta=delta,n=len(seen))
    return cache[cache_key]


def calibration(inventory, today):
    """Écart signé et erreur absolue sur les prévisions antérieures à la vente."""
    groups={}
    for i in inventory:
        if i.get("status")!="vendu" or not i.get("brand") or not i.get("forecast"):
            continue
        try:
            sold=date.fromisoformat(i["sold_at"][:10])
            if not 0 <= (today-sold).days <= 365:
                continue
            raw=int(i["forecast"])
            if not 0 < raw <= 99999999:
                continue
            actual=cents(i["sale_price"])
        except (ValueError,TypeError,KeyError,OverflowError):
            continue
        brand=norm(i["brand"])
        model_key=model(i.get("name"),i["brand"])
        for k in {(brand,""),(brand,model_key)}:
            groups.setdefault(k,[]).append((sold,(actual-raw)/raw,abs(actual-raw)))
    result={}
    for k,data in groups.items():
        if len(data)<5:
            continue
        data=sorted(data,key=lambda d:d[0],reverse=True)[:30]
        result[k]=dict(n=len(data),bias=median(x[1] for x in data),
                       error=round(median(x[2] for x in data)),scope="modèle" if k[1] else "marque")
    return result
