"""
Top Vendeurs et page vendeur, calculés sans aucune requête vers Vinted.

Source : les annonces vendues de tous tes trackers (filtres d'achat, exploration, scans, traces vendeur)
et des pépites, avec leur vendeur (seller_id / seller_login). Une annonce vue par plusieurs trackers compte
une fois. Le classement ne couvre donc que les vendeurs vus dans ta collecte.

CA estimé = somme des derniers prix affichés des annonces vendues (le prix négocié est inconnu).
Une annonce retirée n'est jamais comptée comme vendue.
"""
import json
import statistics
from collections import Counter, OrderedDict, defaultdict
from datetime import timedelta

import tracker as T
import filtres as F
import scans as S

PERIODS = OrderedDict((("7", ("7 jours", 7)), ("14", ("14 jours", 14)), ("30", ("30 jours", 30)), ("90", ("3 mois", 90)),
                       ("180", ("6 mois", 180)), ("365", ("1 an", 365))))
GAMMES = (("petit", "Petit prix", 0, 30), ("milieu", "Milieu de gamme", 30, 100), ("premium", "Premium", 100, 300),
          ("luxe", "Luxe", 300, None))


def gamme(price):
    if price is None:
        return None, ""
    for key, label, lo, hi in GAMMES:
        if price >= lo and (hi is None or price < hi):
            return key, label
    return None, ""


def _photos(r):
    try:
        ph = json.loads(r["photos"] or "[]")
    except (ValueError, TypeError, KeyError, IndexError):
        ph = []
    return ph or ([r["photo"]] if r["photo"] else [])


def sales(con, since=None, seller_id=None):
    """Ventes dédoublonnées (une par annonce), filtres, exploration, scans, traces et pépites confondus."""
    where, args = ["status='sold'", "seller_id IS NOT NULL", "sold_at IS NOT NULL"], []
    if since:
        where.append("sold_at>=?")
        args.append(since)
    if seller_id is not None:
        where.append("seller_id=?")
        args.append(int(seller_id))
    out = {}
    for r in con.execute(f"""SELECT id, seller_id, seller_login, seller_pro, brand, catalog_id, price, currency, sold_at, first_seen,
                                    photos, photo, domain, title, url, size, condition, favs, status
                             FROM items WHERE {' AND '.join(where)} ORDER BY sold_at""", args):
        if r["id"] not in out:
            out[r["id"]] = dict(r)
    # Pépites : échantillons suivis par marque (vendeur connu, login dans la table des vendeurs si repéré)
    try:
        pw, pa = ["p.status='sold'", "p.seller_id IS NOT NULL", "p.sold_at IS NOT NULL"], []
        if since:
            pw.append("p.sold_at>=?")
            pa.append(since)
        if seller_id is not None:
            pw.append("p.seller_id=?")
            pa.append(int(seller_id))
        for r in con.execute(f"""SELECT p.id, p.seller_id, s.login AS seller_login, s.business AS seller_pro,
                                        b.name AS brand, p.catalog_id, p.price, p.currency, p.sold_at, p.first_seen, NULL AS photos,
                                        p.photo, 'www.vinted.fr' AS domain, p.title, p.url, NULL AS size,
                                        NULL AS condition, p.favs, p.status
                                 FROM pep_items p LEFT JOIN pep_brands b ON b.key=p.brand_key
                                 LEFT JOIN sellers s ON s.id=p.seller_id WHERE {' AND '.join(pw)}""", pa):
            if r["id"] not in out:
                out[r["id"]] = dict(r)
    except Exception:          # base sans les tables des pépites
        pass
    return list(out.values())


def logins(con, ids):
    out = {}
    ids = [int(i) for i in ids]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in con.execute(f"""SELECT seller_id, seller_login FROM items WHERE seller_id IN ({','.join('?' * len(part))})
                                 AND seller_login IS NOT NULL GROUP BY seller_id""", part):
            out[r[0]] = r[1]
    return out


def ranking(con, period="30", categories=(), brands=(), countries=(), gamme_key="", pro="", min_sales=1,
            sort="ca", limit=100):
    days = PERIODS.get(str(period), PERIODS["30"])[1]
    since = T.iso(T.now() - timedelta(days=days))
    cats = F.labels(con, "catalog")
    brand_keys = {S.norm(b) for b in brands if b}
    cat_ids = {str(c) for c in categories if c}
    rows = []
    for r in sales(con, since):
        if r["currency"] not in (None, "EUR") or not r["seller_id"]:
            continue
        if brand_keys and S.norm(r["brand"]) not in brand_keys:
            continue
        if cat_ids and str(r["catalog_id"] or "") not in cat_ids and not any(
                (cats.get(str(r["catalog_id"])) or "").startswith(cats.get(c, "\0")) for c in cat_ids):
            continue
        if countries and r["domain"] not in countries:
            continue
        rows.append(r)
    by = defaultdict(list)
    for r in rows:
        by[r["seller_id"]].append(r)
    names = logins(con, [k for k, v in by.items() if not any(x["seller_login"] for x in v)])
    pro_known = {}
    try:
        pro_known = {r[0]: r[1] for r in con.execute("SELECT id, business FROM sellers")}
    except Exception:
        pass
    out = []
    for sid, rs in by.items():
        ca = sum(r["price"] or 0 for r in rs)
        avg = ca / len(rs) if rs else None
        gk, gl = gamme(avg)
        if gamme_key and gk != gamme_key:
            continue
        is_pro = any(r["seller_pro"] for r in rs) or bool(pro_known.get(sid))
        known_pro = any(r["seller_pro"] is not None for r in rs) or sid in pro_known
        if pro == "pro" and not is_pro:
            continue
        if pro == "particulier" and (is_pro or not known_pro):
            continue
        if len(rs) < max(1, int(min_sales or 1)):
            continue
        niche = Counter((r["brand"], r["catalog_id"]) for r in rs if r["brand"] and r["brand"] != "Sans marque")
        (nb, nc), _ = niche.most_common(1)[0] if niche else ((None, None), 0)
        last = sorted(rs, key=lambda r: r["sold_at"], reverse=True)
        out.append({"id": sid, "login": next((r["seller_login"] for r in rs if r["seller_login"]), None) or names.get(sid)
                    or f"#{sid}", "flag": S.FLAGS.get(Counter(r["domain"] for r in rs).most_common(1)[0][0], ""),
                    "pro": is_pro, "sales": len(rs), "ca": ca, "avg": avg, "gamme": gk, "gamme_label": gl,
                    "niche_brand": nb, "niche_cat": (cats.get(str(nc)) or "").split(" › ")[-1] if nc else "",
                    "photos": [{"url": _photos(r)[0], "price": r["price"], "link": r["url"]}
                               for r in last if _photos(r)][:3],
                    "trend": list(S.per_day([{"sold_at": r["sold_at"]} for r in rs], min(days, 30)).values())})
    key = {"ca": lambda x: x["ca"], "ventes": lambda x: x["sales"], "prix": lambda x: x["avg"] or 0}.get(sort, lambda x: x["ca"])
    out.sort(key=lambda x: (key(x), x["sales"]), reverse=True)
    for i, x in enumerate(out, 1):
        x["rank"] = i
    return out[:limit], len(out)


def _window(rows, start, end, key="sold_at"):
    return [r for r in rows if r.get(key) and start <= r[key] < end]


def _pct_delta(cur, prev):
    if cur is None or prev in (None, 0):
        return None
    return (cur - prev) / prev


def profile(con, seller_id, period="30"):
    """Page vendeur : tout ce que ta collecte sait de ce vendeur, sur la période et la précédente."""
    days = PERIODS.get(str(period), PERIODS["30"])[1]
    now = T.now()
    start, prev_start, end = T.iso(now - timedelta(days=days)), T.iso(now - timedelta(days=2 * days)), T.iso(now)
    all_sales = sales(con, prev_start, seller_id)
    cur = _window(all_sales, start, end)
    prev = _window(all_sales, prev_start, start)
    listed = {}
    for r in con.execute("""SELECT id, first_seen, price, brand, catalog_id, status FROM items WHERE seller_id=?
                            AND first_seen>=?""", (int(seller_id), prev_start)):
        listed.setdefault(r["id"], dict(r))
    listed = list(listed.values())
    trace = S.get(con, f"{S.SELLER_PREFIX}{int(seller_id)}")
    events = []
    if trace:
        events = [dict(r) for r in con.execute("SELECT * FROM trace_events WHERE tracker=? AND at>=?",
                                               (trace["name"], prev_start))]
    cats = F.labels(con, "catalog")

    def stats(rs, lst):
        ca = sum(r["price"] or 0 for r in rs)
        dl = [S.days(r["first_seen"], r["sold_at"]) for r in rs if r.get("first_seen")]
        return {"ca": ca, "sales": len(rs), "per_day": len(rs) / days, "basket": ca / len(rs) if rs else None,
                "delay": statistics.mean(dl) if dl else None, "pubs_day": len(lst) / days}
    lc = [r for r in listed if r["first_seen"] >= start]
    lp = [r for r in listed if r["first_seen"] < start]
    sc, sp = stats(cur, lc), stats(prev, lp)
    n = min(days, 365)
    daily_ca = OrderedDict(((now - timedelta(days=i)).astimezone().date().isoformat(), 0.0) for i in range(n - 1, -1, -1))
    daily_pub = OrderedDict((k, 0) for k in daily_ca)
    for r in cur:
        d = T.parse_iso(r["sold_at"]).astimezone().date().isoformat()
        if d in daily_ca:
            daily_ca[d] += r["price"] or 0
    for r in lc:
        d = T.parse_iso(r["first_seen"]).astimezone().date().isoformat()
        if d in daily_pub:
            daily_pub[d] += 1

    def tops(rs, key, sub):
        g = defaultdict(list)
        for r in rs:
            g[key(r)].append(r)
        g.pop(None, None)
        out = []
        for k, items in g.items():
            subs = Counter()
            subca = defaultdict(float)
            for r in items:
                subs[sub(r)] += 1
                subca[sub(r)] += r["price"] or 0
            subs.pop(None, None)
            out.append({"name": k, "sales": len(items), "ca": sum(r["price"] or 0 for r in items),
                        "subs": [{"name": s, "sales": c, "ca": subca[s]} for s, c in subs.most_common(6)]})
        out.sort(key=lambda x: (x["ca"], x["sales"]), reverse=True)
        return out[:10]
    cat_name = lambda r: (cats.get(str(r["catalog_id"])) or "").split(" › ")[-1] or None if r["catalog_id"] else None
    brand_name = lambda r: r["brand"] if r["brand"] and r["brand"] != "Sans marque" else None
    top_brands = tops(cur, brand_name, cat_name)
    top_cats = tops(cur, cat_name, brand_name)

    def series(rs, key, names):
        out = {}
        for nm in names:
            s = OrderedDict((k, 0.0) for k in daily_ca)
            for r in rs:
                if key(r) == nm:
                    d = T.parse_iso(r["sold_at"]).astimezone().date().isoformat()
                    if d in s:
                        s[d] += r["price"] or 0
            out[nm] = list(s.values())
        return out
    growth = None
    prev_b = Counter()
    for r in prev:
        prev_b[brand_name(r)] += r["price"] or 0
    for b in top_brands:
        g = b["ca"] - prev_b.get(b["name"], 0)
        if growth is None or g > growth["gain"]:
            growth = {"brand": b["name"], "gain": g}
    fastest = min(((S.days(r["first_seen"], r["sold_at"]), r) for r in cur if r.get("first_seen")),
                  key=lambda x: x[0], default=(None, None))
    biggest = max(cur, key=lambda r: r["price"] or 0, default=None)
    login = next((r["seller_login"] for r in all_sales if r.get("seller_login")), None)
    if not login:
        lr = con.execute("SELECT seller_login FROM items WHERE seller_id=? AND seller_login IS NOT NULL LIMIT 1",
                         (int(seller_id),)).fetchone()
        login = lr[0] if lr else (S.meta(trace).get("login") if trace else None)
    dom = Counter(r["domain"] for r in all_sales).most_common(1)
    domain = dom[0][0] if dom else (S.meta(trace).get("domain") if trace else "www.vinted.fr")
    ev = {"nouvelle": 0, "baisse": 0, "republication": 0}
    for e in events:
        if e["at"] >= start:
            ev[e["kind"]] = ev.get(e["kind"], 0) + 1
    pro = any(r.get("seller_pro") for r in all_sales)
    return {
        "id": int(seller_id), "login": login or f"#{seller_id}", "domain": domain, "flag": S.FLAGS.get(domain, ""),
        "pro": pro, "trace": trace["name"] if trace else None, "period": str(period), "days": days,
        "cur": sc, "prev": sp, "delta": {k: _pct_delta(sc[k], sp[k]) for k in sc},
        "daily_ca": daily_ca, "daily_pub": daily_pub, "top_brands": top_brands, "top_cats": top_cats,
        "brand_series": series(cur, brand_name, [b["name"] for b in top_brands[:5]]),
        "cat_series": series(cur, cat_name, [c["name"] for c in top_cats[:5]]),
        "events": ev, "events_day": {k: v / days for k, v in ev.items()},
        "fastest": fastest[1], "fastest_days": fastest[0], "biggest": biggest, "growth": growth,
        "cards": S.cards(cur), "url": f"https://{domain}/member/{int(seller_id)}",
        "niches": niche_table(cur, cats),
    }


def niche_table(rows, cats):
    g = defaultdict(list)
    for r in rows:
        if r["brand"] and r["brand"] != "Sans marque":
            g[(r["brand"], r["catalog_id"])].append(r)
    out = []
    for (b, c), rs in g.items():
        ca = sum(r["price"] or 0 for r in rs)
        dl = [S.days(r["first_seen"], r["sold_at"]) for r in rs if r.get("first_seen")]
        out.append({"brand": b, "catalog": (cats.get(str(c)) or "").split(" › ")[-1] if c else "—", "sales": len(rs),
                    "ca": ca, "avg": ca / len(rs), "delay": statistics.median(dl) if dl else None})
    out.sort(key=lambda x: (x["ca"], x["sales"]), reverse=True)
    return out


def trace_card(con, row):
    """Carte d'une trace vendeur : ventes sur 24 h, photos des dernières ventes, tendance, changements."""
    m = S.meta(row)
    now = T.now()
    rows = con.execute("SELECT * FROM items WHERE tracker=?", (row["name"],)).fetchall()
    sold = sorted((r for r in rows if r["status"] == "sold"), key=lambda r: r["sold_at"] or "", reverse=True)
    day = T.iso(now - timedelta(days=1))
    week = T.iso(now - timedelta(days=7))
    changes = con.execute("SELECT COUNT(*) FROM trace_events WHERE tracker=? AND at>=?", (row["name"], week)).fetchone()[0]
    return {"name": row["name"], "kind": "vendeur", "title": m.get("title"), "tag": m.get("tag") or "Vendeur",
            "seller_id": m.get("seller_id"), "created": row["created_at"], "sold_24": sum(1 for r in sold if r["sold_at"] >= day),
            "photos": [_photos(r)[0] for r in sold if _photos(r)][:6], "trend": list(S.per_day(sold).values()),
            "changes": changes, "n": len(rows), "active": bool(row["active"]),
            "link": f"/opportunities/seller?id={m.get('seller_id')}"}


def niche_trace_card(con, row):
    now = T.now()
    day = T.iso(now - timedelta(days=1))
    sold = con.execute("""SELECT * FROM items WHERE tracker=? AND status='sold' AND sold_at IS NOT NULL
                          ORDER BY sold_at DESC LIMIT 400""", (row["name"],)).fetchall()
    week = T.iso(now - timedelta(days=7))
    new7 = con.execute("SELECT COUNT(*) FROM items WHERE tracker=? AND first_seen>=?", (row["name"], week)).fetchone()[0]
    from urllib.parse import quote
    return {"name": row["name"], "kind": "niche", "title": row["name"], "tag": row["folder"] or "Niche",
            "created": row["created_at"], "sold_24": sum(1 for r in sold if r["sold_at"] >= day),
            "photos": [_photos(r)[0] for r in sold if _photos(r)][:6], "trend": list(S.per_day(sold).values()),
            "changes": new7, "n": None, "active": bool(row["active"] if row["active"] is not None else 1),
            "link": f"/t?name={quote(row['name'])}"}
