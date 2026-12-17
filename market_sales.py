"""Historique commun des ventes. Les lectures du direct ne déclenchent aucun appel réseau."""
from collections import Counter, defaultdict
from datetime import timedelta
from functools import lru_cache
import threading
import time

import live as L
import niches as N
import pepites as P
import tracker as T


_lock = threading.Lock()


@lru_cache(maxsize=24000)
def product_key(brand, title, catalog):
    """Le public inconnu reste un groupe séparé. Jamais de repli sur la marque seule."""
    name = P.norm(brand)
    if not name or name == "sans marque":
        return None
    sig = N.signature({"brand": brand, "title": title, "catalog_id": catalog})
    return (name, *sig) if sig else None


def _sold(con, start, end):
    rows = con.execute("""SELECT id,brand,brand_id,title,catalog_id,seller_id,price,sold_at,
                  size,condition,photo,tracker FROM items WHERE status='sold'
                  AND price>0 AND coalesce(currency,'EUR')='EUR'
                  AND (sold_at BETWEEN ? AND ? OR sold_at IS NULL)
                  ORDER BY sold_at DESC, id DESC, tracker""", (start, end))
    yield from rows
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='pep_items'").fetchone():
        yield from con.execute("""SELECT p.id,b.name AS brand,b.brand_id,p.title,p.catalog_id,
             p.seller_id,p.price,p.sold_at,p.size,p.condition,p.photo,NULL AS tracker
             FROM pep_items p JOIN pep_brands b ON p.brand_key=b.key
             WHERE p.status='sold' AND p.price>0 AND p.currency='EUR'
             AND p.sold_at BETWEEN ? AND ?""", (start, end))


def _build(con, now):
    by_id = {}
    groups = defaultdict(list)
    for row in _sold(con, T.iso(now-timedelta(days=30)), T.iso(now)):
        if not L.valid_price(row["price"]):
            continue
        old = by_id.get(row["id"])
        if old is not None:
            if row["tracker"]:
                old["sources"].add(row["tracker"])
            if row["sold_at"] and (not old["sold_at"] or row["sold_at"] < old["sold_at"]):
                old.update(sold_at=row["sold_at"], price=row["price"])
            for field in ("brand_id","catalog_id","seller_id","photo","condition","size"):
                old[field] = old[field] or row[field]
            continue
        item = dict(row)
        name = item.pop("tracker")
        item["sources"] = {name} if name else set()
        by_id[item["id"]] = item
    for item in by_id.values():
        key = product_key(item["brand"], item["title"], item["catalog_id"])
        if key:
            groups[key].append(item)
    for sales in groups.values():
        sales.sort(key=lambda i: (i["sold_at"] or "", i["id"]), reverse=True)
    return dict(groups)


def index(con, warm=False):
    """Partager l'index des ventes entre lecteurs, sans publier de transaction non validée."""
    path = con.execute("PRAGMA database_list").fetchone()[2]
    if not path or con.in_transaction:
        return _build(con, T.now())
    def fresh():
        entry = L._est_cache.get(path)
        if entry and time.monotonic() - entry[0] < (30 if warm else 75):
            return entry[1]
    result = fresh()
    if result is not None:
        return result
    with _lock:
        result = fresh()
        if result is None:
            result = _build(con, T.now())
            if len(L._est_cache) >= 8:
                L._est_cache.clear()
            L._est_cache[path] = (time.monotonic(), result)
        return result


def comparable(con, tracker, brand, title, item_id, catalog_id, brand_id=None, condition=None, groups=None):
    key = product_key(brand, title, catalog_id)
    if key is None:
        return []
    if groups is None:
        groups = index(con)
    result = []
    for sale in groups.get(key, ()):
        local = tracker in sale["sources"]
        if sale["id"] == item_id or (not local and not sale["sold_at"]):
            continue
        if brand_id and sale["brand_id"] and str(brand_id) != str(sale["brand_id"]):
            continue
        if condition and sale["condition"] and not local and P.norm(condition) != P.norm(sale["condition"]):
            continue
        sample = {k:sale[k] for k in ("id","brand","title","price","sold_at","size","condition","catalog_id","seller_id")}
        sample["outside"] = not local
        result.append(sample)
        if len(result) == 30:
            break
    return result


def support(sales):
    sellers = Counter(s["seller_id"] for s in sales if s.get("seller_id"))
    return {"vendors":len(sellers), "outside":sum(bool(s.get("outside")) for s in sales),
            "diverse":len(sellers) >= 3 and max(sellers.values()) * 2 <= len(sales)}


def pieces(con, cfg, mine, big, *, seller=None, brand="", days=30, groups=None):
    """Sélection de prix observés, distincte du classement par taux de vente des niches.

    En ouvrant un dressing on se limite aux pièces vendues par ce vendeur,
    puis on recoupe avec les AUTRES vendeurs du même produit.
    """
    from statistics import median
    if groups is None:
        groups = index(con)
    now = T.now()
    start, end = T.iso(now-timedelta(days=days)), T.iso(now)
    recent = T.iso(now-timedelta(days=7))
    minimum = float(cfg.get("opportunite_prix_min", 25))
    search = P._plain(brand)
    blocked = {P._plain(k) for k in big}
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='pep_brands'").fetchone():
        blocked.update(P._plain(r[0]) for r in con.execute(
            "SELECT key FROM pep_brands WHERE status IN (" + ",".join("?"*len(P.EXCLUES)) + ")", P.EXCLUES))
    out = []
    for (name, sex, kind, model), group in groups.items():
        if len(group) < 2 or (search and search not in P._plain(name)):
            continue
        if not (seller or search) and (name in mine or P._plain(name) in blocked
                                        or P.filtre_nom(name, cfg) or P.imitation(name, cfg)):
            continue
        sample = [s for s in group if s["seller_id"] and s["sold_at"] and start <= s["sold_at"] <= end]
        sellers = Counter(s["seller_id"] for s in sample)
        if len(sellers) < 2 or (seller and seller not in sellers):
            continue
        bids = {s["brand_id"] for s in sample if s["brand_id"]}
        if len(bids)>1:
            continue
        prices = sorted(s["price"] for s in sample)
        mid = median(prices)
        if not (seller or search) and mid < minimum:
            continue
        floor, high = prices[(len(prices)-1)//4], prices[3*(len(prices)-1)//4]
        diverse = len(sellers)>=3 and max(sellers.values())*2 <= len(sample)
        stable = (high-floor)/mid <= .6
        cap = N.buy_limit(floor, cfg) if len(sample)>=5 and diverse and stable else None
        label = sample[0]["brand"]
        title = " · ".join(x for x in (label,kind,model,sex if sex in N.ROOT_IDS else "") if x)
        row = dict(name=title, brand=label, brand_id=next(iter(bids), None), sex=sex,
                   type=kind, detail=model, buy=cap or None, price=mid, floor=floor,
                   high=high, sold=len(sample), sellers=len(sellers), recent=sum(s["sold_at"]>=recent for s in sample),
                   latest=sample[0]["sold_at"], diverse=diverse, stable=stable,
                   examples=sample[:6], vendors=list(sellers)[:6], own=sellers[seller] if seller else 0,
                   catalogs=N.catalogs([dict(s, status="sold") for s in sample]) or list(N.kind_catalogs(kind, sex)))
        row["create"], row["vinted"] = N.links(row)
        out.append(row)
    # La fiabilité du prix précède le volume. Une marque ne monopolise pas la sélection.
    out.sort(key=lambda r:(bool(r["buy"]),r["diverse"],r["stable"],r["recent"]>0,
                           min(r["sellers"],10),r["latest"]), reverse=True)
    if search or seller:
        return out
    seen = set()
    unique = []
    for r in out:
        key = P._plain(r["brand"])
        if key not in seen:
            unique.append(r)
            seen.add(key)
    return unique
