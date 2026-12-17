"""Analyse locale et explicable. Les estimations ne sont pas des prix de vente garantis."""
from collections import Counter
from datetime import date, datetime, timezone, timedelta
from statistics import median
import re
import unicodedata


def norm(text):
    return " ".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", str(text or "").casefold())
                               .encode("ascii","ignore").decode()))


def stock_report(items, today=None):
    today = today or date.today()
    stock = [i for i in items if i["status"] != "vendu"]
    units, cost = Counter(), Counter()
    old, missing = [], 0
    for i in stock:
        brand = norm(i.get("brand"))
        units[brand] += 1
        value = i.get("buy_price")
        if i.get("buy_unknown") or value is None:
            missing += 1
        else:
            cost[brand] += round(value*100)
        try:
            age = (today-date.fromisoformat(i["added_at"])).days
        except (ValueError, KeyError, TypeError):
            continue
        if age >= 30:
            old.append((age, str(i.get("name") or "Article")))
    return dict(units=units, cost=cost, total=sum(cost.values()), old=sorted(old,reverse=True),
                missing=missing, count=len(stock))


def evaluate(item, sales, stock, paid, warning="", today=None):
    from .safety import cents
    today = today or date.today()
    reasons, sample = [], {}
    brand = norm(item.get("brand"))
    title = norm(item.get("title"))
    if item.get("status") != "active" or item.get("currency") != "EUR":
        reasons.append("Disponibilité ou devise non vérifiée")
    if brand in ('', 'sans marque') or not title or not item.get("catalog_id") or not item.get("size") or not item.get("condition"):
        reasons.append("Fiche incomplète")
    if warning:
        reasons.append("Catégorie ou titre ambigu")
    if re.search(r"\b(accroc|trou|troue|tache|tachee|abime|abimee|defaut|dechire|dechiree|reparer|cass[eé]|replica|replique|copie|fake|contrefacon|lot|hs|damaged|stain|broken)\b", title):
        reasons.append("Défaut, lot ou authenticité à vérifier")
    if not item.get("seller_id"):
        reasons.append("Vendeur non identifié")
    for s in sales:
        try:
            sold = date.fromisoformat(s["sold_at"][:10])
            price = cents(s["price"])
        except (TypeError, KeyError, ValueError):
            continue
        if (not s.get("id") or str(s["id"]) == str(item["id"]) or not s.get("seller_id")
                or str(s["seller_id"]) == str(item.get("seller_id"))
                or norm(s.get("brand")) != brand or norm(s.get("condition")) != norm(item.get("condition"))
                or s.get("catalog_id") != item.get("catalog_id") or not 0 <= (today-sold).days <= 30):
            continue
        sample[str(s["id"])] = (price, str(s["seller_id"]))
    sellers = Counter(seller for _, seller in sample.values())
    prices = sorted(p for p, _ in sample.values())
    n = len(prices)
    if n < 5:
        reasons.append("Moins de 5 ventes comparables sur 30 jours")
    if len(sellers) < 3 or max(sellers.values(),default=0)*2 > n:
        reasons.append("Ventes trop concentrées chez quelques vendeurs")
    if stock["units"][brand] >= 3 or (stock["count"] >= 5 and stock["total"] > 0
                                      and stock["cost"][brand]*100 >= stock["total"]*35):
        reasons.append("Stock déjà concentré sur cette marque")
    result = dict(median=None, high=None, reasons=reasons, count=n, sellers=len(sellers), paid=paid, floor=None, gain=None)
    if n >= 5:
        low, high, mid = prices[(n-1)//4], prices[3*(n-1)//4], median(prices)
        gain = low-paid
        result.update(floor=low, gain=gain, median=int(mid), high=high)
        if (high-low)*100 > mid*40:
            reasons.append("Prix de revente trop dispersés")
        if gain < max(1500, paid*.25):
            reasons.append("Marge prudente sous 15 € ou 25 % du coût")
        if paid*4 < mid:
            reasons.append("Prix atypiquement bas")
    return result


def assess(con, item, stock, paid, groups=None, *, controls=None):
    import live
    import market_sales
    kind, warning = live.classify(item["title"], item["brand"], item["catalog_id"])
    sales = market_sales.comparable(con, item["tracker"], item["brand"], item["title"],
          item["id"], item["catalog_id"], brand_id=item.get("brand_id"),
          condition=item["condition"], groups=groups)
    if controls is not None:
        import pilotage
        cfg,inventory = controls
        today=datetime.now(timezone.utc).date()
        report,_ = pilotage.adjusted(item,sales,stock,paid,warning or not kind,today,
            cfg,pilotage.history(inventory),pilotage.E.calibration(inventory,today))
        return report
    return evaluate(item, sales, stock, paid, warning or not kind)


def veto(con, job, rule, paid):
    """Refus de paiement en cas de doute. Aucun accès à Vinted."""
    from .safety import cents
    try:
        import carnet
        rows = [dict(r) for r in con.execute("SELECT * FROM items WHERE id=?", (job["item_id"],))]
        if not rows:
            return "Annonce absente du suivi"
        item = rows[0]
        for r in rows:
            if any(r[k] != item[k] for k in ("brand","title","price","currency","condition","catalog_id","size","seller_id","status")):
                return "Informations contradictoires"
        if cents(item["price"]) != cents(job["price_eur"]):
            return "Prix modifié"
        for key in ("brand","size","condition"):
            if norm(item[key]) != norm(job.get(key)) or (rule.get(key) and norm(rule[key]) != norm(item[key])):
                return "Critère modifié ou absent"
        if rule.get("category"):
            from filtres import CATALOGUE
            labels = dict(CATALOGUE).get(str(item["catalog_id"]), ())
            if not labels or norm(rule["category"]) not in {str(item["catalog_id"]), *(norm(v) for v in labels)}:
                return "Catégorie de la règle non vérifiée"
        keywords = norm(rule.get("keywords")).split()
        if not set(keywords).issubset(set(norm(item["title"]).split())):
            return "Mots-clés de la règle absents"
        if norm(item["title"]) != norm(job.get("title")):
            return "Titre modifié"
        if rule.get("seller_country") and norm(job.get("seller_country")) != norm(rule["seller_country"]):
            return "Pays du vendeur non vérifié"
        if rule.get("min_seller_rating") is not None and not (
                job.get("seller_rating") is not None and 0 <= rule["min_seller_rating"] <= job["seller_rating"] <= 5):
            return "Note du vendeur insuffisante ou inconnue"
        # Lecture seule. carnet.items appelle ensure(), donc hors de la transaction de réservation.
        import pilotage, tracker
        inventory = carnet.items(con)
        cfg = tracker.load_config()
        stock = stock_report(inventory)
        report = assess(con, item, stock, paid)
        discount = pilotage.history(inventory).get(norm(item["brand"]), (0,0,0))[2]
        pilotage.apply_margin(report, paid, discount, cfg)
        if not report["reasons"]:
            report = assess(con,item,stock,paid,controls=(cfg,inventory))
        return " · ".join(report["reasons"])
    except Exception:
        return "Données insuffisantes pour une vérification fiable"


def shortlist(con, cfg, budget=None):
    from pilotage import opportunities
    return opportunities(con, cfg, budget)
