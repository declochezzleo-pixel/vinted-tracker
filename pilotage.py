"""Décisions locales. Tous les montants de cette couche sont en centimes."""
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta, date
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
from urllib.parse import urlsplit, urlencode
import math
import carnet
import estimation_revente as E
from purchase.analysis import evaluate, norm, stock_report
from purchase.safety import trusted, cents


def money(n):
    if n is None:
        return "—"
    return f"{n/100:,.2f} €".replace(",", " ").replace(".", ",")


def cost(row, cfg):
    if row.get("currency") != "EUR":
        return None
    d = lambda x: Decimal(str(x))
    price = cents(row["price"])
    try:
        protected = cents(row.get("total"))
    except ValueError:
        protected = 0
    if protected < price:
        rate = max(d(0),d(cfg.get("frais_protection_pct",5)))
        fixed = max(d(0),d(cfg.get("frais_protection_fixe",.7)))
        protected = int((price*(1+rate/100)+fixed*100).quantize(d(1),rounding=ROUND_HALF_UP))
    shipping = max(d(0),d(cfg.get("niche_livraison_eur",0)))
    return protected + int((shipping*100).quantize(d(1),rounding=ROUND_HALF_UP))


def age_label(days):
    if days is None or days < 15:
        return ""
    if days < 30:
        return "À surveiller"
    if days < 45:
        return "À examiner"
    return "Action conseillée" if days < 60 else "Prioritaire"


def history(items):
    groups = defaultdict(list)
    for i in items:
        brand = norm(i.get("brand"))
        if brand and i["status"] == "vendu" and carnet.profit(i) is not None:
            groups[brand].append(i)
    result = {}
    for brand, rows in groups.items():
        margin = [carnet.profit(i) for i in rows]
        errors = []
        for i in rows:
            try:
                raw=int(i.get("forecast") or 0)
                if 0<raw<=99999999 and i["sale_price"]>0:
                    errors.append((i["sale_price"]*100-raw)/raw)
            except (TypeError,ValueError,OverflowError):
                continue
        # Ne jamais augmenter le prix de référence sur la seule foi du carnet.
        discount = min(.25,max(0,-median(errors))) if len(errors)>=5 else 0
        result[brand] = (len(rows),sum(m>0 for m in margin),discount)
    return result


def targets(cfg):
    amount=max(1500,round(Decimal(str(cfg.get("alerte_marge_min_eur",15)))*100))
    rate=max(Decimal(25),Decimal(str(cfg.get("alerte_marge_min_pct",25))))
    if not rate.is_finite() or rate>10000:
        raise ValueError("Objectif invalide")
    return amount,rate


def ceilings(floor,cfg):
    """Plafond tout compris et prix de l'annonce, arrondis par défaut au centime."""
    amount,rate=targets(cfg)
    total=max(0,min(floor-amount,int(Decimal(floor)*100/(100+rate))))
    lo,hi=0,total
    while lo<hi:
        mid=(lo+hi+1)//2
        if cost(dict(price=Decimal(mid)/100,currency="EUR"),cfg)<=total:
            lo=mid
        else:
            hi=mid-1
    return total,lo


def adjusted(row,sales,stock,paid,warning,today,cfg,personal,feedback):
    """Conserver les refus du contrôle initial, même si le sous-groupe paraît meilleur."""
    base=evaluate(row,sales,stock,paid,warning,today)
    key,matching=E.precision(row,sales,today)
    report=evaluate(row,matching,stock,paid,warning,today)
    reasons=report["reasons"]
    brand=norm(row["brand"])
    n,won,discount=personal.get(brand,(0,0,0))
    fit=feedback.get((brand,key)) or feedback.get((brand,""))
    if fit:
        discount=max(discount,min(.25,-fit["bias"]))
        if fit["bias"]<-.25:
            reasons.append("Écart habituel supérieur à 25 % · estimation à revoir")
    if E.DEFECT.search(norm(row["title"])):
        if not any(r.startswith("Défaut") for r in reasons):
            reasons.append("Défaut ou lot à vérifier")
    if " / " in key:
        reasons.append("Plusieurs modèles dans le titre")
    if base["floor"] is not None and report["floor"] is not None:
        report["floor"]=min(report["floor"],base["floor"])
    apply_margin(report,paid,discount,cfg)
    for reason in base["reasons"]:
        if reason not in reasons and not (reason.startswith("Marge") and any(r.startswith("Marge") for r in reasons)):
            reasons.append(reason)
    if warning or not row.get("seller_id") or " / " in key:
        report.update(gain=None,median=None,floor=None,high=None)
    note=f"{won} ventes rentables sur {n} dans ton carnet pour cette marque." if n>=3 else ""
    if discount:
        note+=f" Décote prudente de {discount:.0%} selon tes écarts passés."
    report.update(model=key,personal=note.strip(),familiar=n>=3 and won*3>=n*2,
                  feedback=fit,discount=round(discount*100,1),base_count=base["count"],
                  examples=[(s["sold_at"][:10],cents(s["price"])) for s in matching[:5]])
    return report,matching


def decision(report,cfg):
    # Le prix plafond ne donne jamais l'autorisation de passer commande.
    hard=any(not r.startswith("Marge") for r in report["reasons"])
    floor=report["floor"]
    level="Faible"
    total=listed=None
    if floor is not None and not hard:
        level="Modérée"
        if (report["model"] and report["count"]>=10 and report["sellers"]>=5
            and (report["high"]-floor)*100<=report["median"]*25):
            level="Élevée"
        total,listed=ceilings(floor,cfg)
    amount,pct=targets(cfg)
    report.update(confidence=level,max_total=total,max_price=listed,
                  goal=amount,roi=float(pct),
                  fixed=max(0,round(float(cfg.get("frais_protection_fixe",.7))*100)),
                  rate_bp=max(0,round(float(cfg.get("frais_protection_pct",5))*100)))
    if total is None:
        report["action"]="À vérifier"
    elif not listed:
        report["action"]="Marge insuffisante"
    elif report["paid"]>total or report["price"]>listed or report["reasons"]:
        report["action"]="À négocier"
        if not report["reasons"]:
            report["reasons"].append("Marge trop juste avec les frais configurés")
    else:
        report["action"]="Dans tes objectifs"


def indicative(row,groups,today,report):
    """Repère pour le flux uniquement. Aucun effet sur les décisions d'achat."""
    import market_sales
    key=market_sales.product_key(row["brand"],row["title"],row["catalog_id"])
    if not key:
        report["estimate_reason"]="Marque ou type de pièce non identifié"
        return None
    if not row.get("seller_id") or not row.get("condition") or " / " in report["model"] or E.DEFECT.search(norm(row["title"])):
        report["estimate_reason"]="Fiche ambiguë ou incomplète"
        return None
    # L'index impose déjà marque, type de pièce, public et modèle connu.
    pool={}
    for s in groups.get(key,()):
        if not s.get("sold_at") or not s.get("seller_id") or not s.get("id"):
            continue
        if str(s["id"])==str(row["id"]) or str(s["seller_id"])==str(row["seller_id"]):
            continue
        if any(row.get(k) and s.get(k) and str(row[k])!=str(s[k]) for k in ("catalog_id","brand_id")):
            continue
        if norm(s["condition"])!=norm(row["condition"]) or E.DEFECT.search(norm(s["title"])):
            continue
        if E.model(s["title"],s["brand"])!=report["model"]:
            continue
        try:
            if not 0 <= (today-date.fromisoformat(s["sold_at"][:10])).days <= 30:
                continue
            price=cents(s["price"])
        except (ValueError,TypeError):
            continue
        pool.setdefault(str(s["id"]),(s,price))
    # Un seul prix par vendeur. Préférer une taille identique si possible.
    for exact in (True,False):
        sample={}
        for s,price in pool.values():
            if exact and (not row.get("size") or norm(row["size"])!=norm(s["size"])):
                continue
            sample.setdefault(str(s["seller_id"]),(s["sold_at"][:10],price))
        n=len(sample)
        if n<3:
            continue
        prices=sorted(p for _,p in sample.values())
        low,mid,high=prices[(n-1)//4],int(median(prices)),prices[3*(n-1)//4]
        if n<5:
            low,high=prices[0],prices[-1]
        if low<=0 or high>low*3:
            report["estimate_reason"]="Prix trop dispersés pour estimer"
            return None
        level="Modérée" if exact and n>=8 and high-low<=mid*.35 else "Faible"
        floor=int(Decimal(low)*(100-Decimal(str(report["discount"])))/100)
        return dict(floor=int(floor),gain=int(floor)-report["paid"],confidence=level,
                    count=n,exact_size=exact,kind=key[2],median=mid,examples=list(sample.values())[:5])
    report["estimate_reason"]=f"{n} sur 3 vendeurs comparables requis · 30 j"
    return None


def compare(con, row, groups, stock, personal, cfg, today,feedback=None,seasons=None):
    import live
    import market_sales
    paid = cost(row,cfg)
    if paid is None:
        return None
    kind, warning = live.classify(row["title"],row["brand"],row["catalog_id"])
    sales = market_sales.comparable(con,row["tracker"],row["brand"],row["title"],row["id"],
        row["catalog_id"],brand_id=row.get("brand_id"),condition=row["condition"],groups=groups)
    report,matching=adjusted(row,sales,stock,paid,warning or not kind,today,cfg,personal,feedback or {})
    valid=trusted(row.get("url"),row["id"])
    if not valid:
        report["reasons"].append("Lien non vérifié")
    timing=season=None
    if report["floor"] is not None and report["sellers"]>=3:
        timing=E.elapsed(con,matching)
        season=E.seasonal(con,row,today,report["model"],seasons if seasons is not None else {})
    photo = row.get("photo") or ""
    if not photo.startswith("https://") or not (urlsplit(photo).hostname or "").endswith((".vinted.net",".vinted.fr",".vinted.com")):
        photo = ""
    report.update(id=row["id"],title=row["title"] or "Sans titre",brand=row["brand"] or "",
        size=row.get("size") or "",condition=row.get("condition") or "",tracker=row["tracker"],
        url=row["url"] if valid else "",photo=photo,kind=kind or "",
        shipping=float(cfg.get("niche_livraison_eur",0)),seen=row["live_at"],price=cents(row["price"]),
        timing=timing,days=timing["middle"] if timing else None,season=season)
    with live.feed_changed:
        timing=live.feed_timings.get(row["id"])
    if timing:
        report.update(received_ms=round(timing[0]*1000),read_gap=timing[1])
    if row.get("published_epoch"):
        report["published_ms"]=round(row["published_epoch"]*1000)
    decision(report,cfg)
    return report


def stream(con,cfg,hours=24,limit=60,tracker=None):
    import market_sales
    import server
    items = carnet.items(con)
    stock, personal = stock_report(items), history(items)
    now = datetime.now(timezone.utc)
    since = (now-timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sql = """SELECT i.* FROM items i
        WHERE i.live_seen=1 AND i.status='active' AND i.currency='EUR' AND i.live_at>=?"""
    args = [since]
    if tracker:
        sql += " AND i.tracker=?"
        args.append(tracker)
    rows = con.execute(sql+" ORDER BY i.live_seq DESC LIMIT ?", (*args,limit)).fetchall()
    if not rows:
        return []
    repeats = server.repost_ids(con,rows)
    groups = market_sales.index(con)
    feedback, seasons = E.calibration(items,now.date()), {}
    result, known = [], set()
    for r in rows:
        if r["id"] in known:
            continue
        known.add(r["id"])
        try:
            entry = compare(con,dict(r),groups,stock,personal,cfg,now.date(),feedback,seasons)
        except (ValueError,TypeError,KeyError,ArithmeticError):
            continue
        if not entry:
            continue
        if entry["floor"] is None:
            entry["indicative"]=indicative(dict(r),groups,now.date(),entry)
        if r["id"] in repeats:
            entry["reasons"].append("Republication possible")
        entry["repeat"] = r["id"] in repeats
        if entry["repeat"]:
            decision(entry,cfg)
        result.append(entry)
    return result


def rank(row):
    return (row["familiar"],row["gain"] or 0,row["sellers"],row["count"])


def opportunities(con,cfg,budget=None):
    rows = stream(con,cfg)
    refused, picks = Counter(), []
    for row in rows:
        if budget is not None and row["paid"]>budget:
            refused["Hors budget"] += 1
        elif row["reasons"]:
            refused[row["reasons"][0]] += 1
        else:
            picks.append(row)
    return sorted(picks,key=rank,reverse=True),refused,len(rows)


def priorities(items,today):
    stock = [i for i in items if i["status"]!="vendu"]
    pending = sum(i["status"]=="a_publier" for i in stock)
    missing = sum(i["status"]=="vendu" and (i.get("sold_at") or "")[:7]==today.isoformat()[:7]
                  and carnet.profit(i) is None for i in items)
    old = stock_report(items,today)["old"]
    out = []
    if missing:
        out.append((f"Compléter les coûts de {missing} vente(s) du mois","ventes&periode=mois&vue=incompletes"))
    if pending:
        out.append((f"Publier {pending} article(s)","stock&statut=a_publier"))
    if old:
        out.append((f"Examiner {len(old)} article(s) en stock depuis 30 jours ou plus","stock&vue=ancien&tri=ancien"))
    return out


def reconcile(con):
    """Un rapprochement ne suppose aucune égalité entre ventes et virements."""
    trs = carnet.transfers(con)
    pending = [i for i in trs if not i["received_at"]]
    keys = Counter((i["date"],i["amount"]) for i in trs)
    return dict(waiting=sum(round(i["amount"]*100) for i in pending),
                received=sum(round(i["amount"]*100) for i in trs if i["received_at"]),
                duplicates=sum(v-1 for v in keys.values() if v>1),
                invalid=sum(bool(i["received_at"] and i["received_at"]<i["date"]) for i in trs))


def apply_margin(report,paid,discount,cfg):
    if report["floor"] is not None:
        report["floor"] = math.floor(Decimal(report["floor"])*(1-Decimal(str(discount))))
        report["gain"] = report["floor"]-paid
        amount,rate=targets(cfg)
        if report["gain"] < max(amount,paid*rate/100):
            if not any(x.startswith("Marge") for x in report["reasons"]):
                report["reasons"].append("Marge sous ton objectif")
