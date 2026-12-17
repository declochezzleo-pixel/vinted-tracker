"""Décisions locales. Tous les montants de cette couche sont en centimes."""
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta, date
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
from urllib.parse import urlsplit, urlencode
import math
import carnet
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
        errors = [(i["sale_price"]*100-i["forecast"])/i["forecast"] for i in rows
                  if i.get("forecast") and i["forecast"]>0 and i["sale_price"]>0]
        # Ne jamais augmenter le prix de référence sur la seule foi du carnet.
        discount = min(.25,max(0,-median(errors))) if len(errors)>=5 else 0
        result[brand] = (len(rows),sum(m>0 for m in margin),discount)
    return result


def compare(con, row, groups, stock, personal, cfg, today):
    import live
    import market_sales
    paid = cost(row,cfg)
    if paid is None:
        return None
    kind, warning = live.classify(row["title"],row["brand"],row["catalog_id"])
    sales = market_sales.comparable(con,row["tracker"],row["brand"],row["title"],row["id"],
        row["catalog_id"],brand_id=row.get("brand_id"),condition=row["condition"],groups=groups)
    report = evaluate(row,sales,stock,paid,warning or not kind,today)
    n,won,discount = personal.get(norm(row["brand"]),(0,0,0))
    apply_margin(report,paid,discount,cfg)
    evidence, durations = {}, []
    for s in sales:
        try:
            sold = date.fromisoformat(s["sold_at"][:10])
            if not (0 <= (today-sold).days <= 30 and s.get("id") and s.get("seller_id")
                    and str(s["seller_id"])!=str(row.get("seller_id"))
                    and norm(s["brand"])==norm(row["brand"]) and s["catalog_id"]==row["catalog_id"]
                    and norm(s["condition"])==norm(row["condition"])):
                continue
            evidence[str(s["id"])] = (sold,cents(s["price"]))
        except (ValueError,TypeError,KeyError):
            continue
    for sid,(sold,_) in list(evidence.items())[:12]:
        first = con.execute("SELECT MIN(first_seen) FROM items WHERE id=? AND status='sold'",(sid,)).fetchone()[0]
        if first:
            try:
                span = (sold-date.fromisoformat(first[:10])).days
                if span>=0:
                    durations.append(span)
            except ValueError:
                pass
    if not trusted(row.get("url"),row["id"]):
        report["reasons"].append("Lien non vérifié")
    note = f"{won} ventes rentables sur {n} dans ton carnet pour cette marque." if n>=3 else ""
    if discount:
        note += f" Décote prudente de {discount:.0%} selon tes écarts passés."
    if warning or not kind:
        report.update(gain=None,median=None,floor=None,high=None)
    photo = row.get("photo") or ""
    if not photo.startswith("https://") or not (urlsplit(photo).hostname or "").endswith((".vinted.net",".vinted.fr",".vinted.com")):
        photo = ""
    report.update(id=row["id"],title=row["title"] or "Sans titre",brand=row["brand"] or "",
        size=row.get("size") or "",condition=row.get("condition") or "",tracker=row["tracker"],
        url=row["url"] if trusted(row.get("url"),row["id"]) else "",photo=photo,
        shipping=cfg.get("niche_livraison_eur",0),seen=row["live_at"],price=cents(row["price"]),
        personal=note, familiar=n>=3 and won*3>=n*2, days=round(median(durations)) if len(durations)>=5 else None,
        examples=[(s.isoformat(),p) for s,p in list(evidence.values())[:5]])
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
    result, known = [], set()
    for r in rows:
        if r["id"] in known:
            continue
        known.add(r["id"])
        try:
            entry = compare(con,dict(r),groups,stock,personal,cfg,now.date())
        except (ValueError,TypeError,KeyError,ArithmeticError):
            continue
        if not entry:
            continue
        if r["id"] in repeats:
            entry["reasons"].append("Republication possible")
        entry["repeat"] = r["id"] in repeats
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
        report["floor"] = math.floor(report["floor"]*(1-discount))
        report["gain"] = report["floor"]-paid
        if report["gain"] < max(1500,paid*.25,round(float(cfg.get("alerte_marge_min_eur",15))*100),
                                paid*float(cfg.get("alerte_marge_min_pct",25))/100):
            if not any(x.startswith("Marge") for x in report["reasons"]):
                report["reasons"].append("Marge sous ton objectif")
