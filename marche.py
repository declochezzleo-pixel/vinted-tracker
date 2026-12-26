"""
Mesure du marché : vrais rythmes de vente des vendeurs et catégories qui se vendent le mieux.

Deux mesures, une seule file lente (une requête par tour, `marche_pause_s`) :

1. Vendeurs. Le profil public d'un vendeur (/api/v2/users/<id>) donne son nombre total d'articles vendus
   (`given_item_count`). En relevant ce compteur environ une fois par jour, on obtient son vrai rythme de
   ventes, toutes ventes confondues, et pas seulement les ventes que tes filtres ont vues. Les vendeurs les
   plus rapides ont aussi leur dressing lu une fois : types de pièces, marques et prix de ce qu'ils vendent.
   Seuls des compteurs sont gardés (jamais de coordonnées).

2. Catégories. L'exploration voit des annonces neuves de tous les types de vêtements. Un échantillon tiré au
   hasard est vérifié une fois vers 48 h (page de l'annonce), puis une seconde fois vers 7 jours. La part
   d'annonces vendues mesure la vitesse de vente d'une catégorie sans le biais de tes propres filtres.
"""
import json
import math
import random
import statistics
import time
from collections import Counter, defaultdict
from datetime import timedelta

import live as L
import tracker as T
import seller_pool

SCHEMA = """
CREATE TABLE IF NOT EXISTS mk_pause (id INTEGER PRIMARY KEY, until_at REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS mk_sellers (       -- vendeurs dont le compteur de ventes est suivi
    id INTEGER PRIMARY KEY, login TEXT, business INTEGER DEFAULT 0, country TEXT,
    given INTEGER, listed INTEGER, feedback INTEGER, rep REAL,
    first_at TEXT, checked_at TEXT, snaps INTEGER DEFAULT 0,
    rate REAL, rate_days REAL,                 -- ventes par jour mesurées, sur rate_days jours
    source TEXT, wardrobe_at TEXT, mix TEXT     -- dressing lu : types, marques, prix (JSON)
);
CREATE INDEX IF NOT EXISTS idx_mk_sellers_rate ON mk_sellers(rate);
CREATE TABLE IF NOT EXISTS mk_snaps (           -- relevés du compteur de ventes
    seller_id INTEGER NOT NULL, at TEXT NOT NULL, given INTEGER, listed INTEGER
);
CREATE INDEX IF NOT EXISTS idx_mk_snaps ON mk_snaps(seller_id, at);
CREATE TABLE IF NOT EXISTS mk_sample (          -- annonces de l'exploration vérifiées à 48 h puis à 7 jours
    item_id INTEGER PRIMARY KEY, first_seen TEXT NOT NULL, title TEXT, brand TEXT, price REAL, kind TEXT,
    seller_id INTEGER, st48 TEXT, at48 TEXT, st7 TEXT, at7 TEXT
);
CREATE INDEX IF NOT EXISTS idx_mk_sample_seen ON mk_sample(first_seen);
CREATE INDEX IF NOT EXISTS idx_items_tracker_seen ON items(tracker, first_seen);
CREATE INDEX IF NOT EXISTS idx_items_seller ON items(seller_id);
"""

DEFAULTS = {
    "marche_pause_s": 30,            # une requête toutes les N secondes (les niches restent prioritaires)
    "vendeurs_suivis_max": 1500,     # profils en attente du deuxième relevé
    "vendeurs_rythme_min": 0.15,     # en dessous (ventes / jour), un vendeur n'est plus relevé
    "categorie_echantillon_min": 25, # annonces vérifiées avant d'afficher un taux de vente
}
EXPLORATION = "__exploration__"
ROTATION = (("echantillon", 20), ("releve", 40), ("nouveau", 35), ("dressing", 5))
STATE = {"next_at": 0.0, "tick": 0, "requests": 0, "errors": 0, "last_action": None, "last_error": None,
         "wrr": {}}
_clients = {}


def cfg_get(cfg, key):
    try:
        return type(DEFAULTS[key])(cfg.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        return DEFAULTS[key]


def ensure(con):
    con.executescript(SCHEMA)


class Limited(Exception):
    def __init__(self, msg, wait=None):
        super().__init__(msg)
        self.wait = wait


def client(cfg, factory=None):
    v = _clients.get("fr")
    if v is None:
        v = (factory or T.Vinted)("www.vinted.fr", cfg)
        v.inline_retry = False
        _clients["fr"] = v
    return v


def _days(a, b):
    try:
        return (T.parse_iso(b) - T.parse_iso(a)).total_seconds() / 86400
    except (TypeError, ValueError):
        return None


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def wilson(k, n, z=1.28):
    """Borne basse prudente d'un taux : un petit échantillon ne passe pas devant un grand."""
    if not n:
        return 0.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - m) / d)


# ================================================================ vendeurs

def _rate(con, sid):
    """Ventes / jour entre le plus ancien relevé des 8 derniers jours et le dernier."""
    snaps = con.execute("SELECT at, given FROM mk_snaps WHERE seller_id=? ORDER BY at", (sid,)).fetchall()
    if len(snaps) < 2:
        return None, None
    last = snaps[-1]
    ref = next((s for s in snaps if _days(s["at"], last["at"]) <= 8), snaps[0])
    days = _days(ref["at"], last["at"])
    if not days or days < 0.75 or ref["given"] is None or last["given"] is None:
        return None, None
    return max(0, last["given"] - ref["given"]) / days, days


def store_profile(con, sid, user, stamp, source=None):
    """Enregistre les compteurs d'un profil (jamais les coordonnées) et recalcule son rythme."""
    given = user.get("given_item_count")
    listed = user.get("item_count")
    con.execute("""INSERT INTO mk_sellers (id, login, business, country, given, listed, feedback, rep, first_at, checked_at,
                       snaps, source) VALUES (?,?,?,?,?,?,?,?,?,?,0,?)
                   ON CONFLICT(id) DO UPDATE SET login=excluded.login, business=excluded.business,
                       country=excluded.country, given=excluded.given, listed=excluded.listed,
                       feedback=excluded.feedback, rep=excluded.rep, checked_at=excluded.checked_at""",
                (sid, user.get("login"), 1 if user.get("business") else 0, user.get("country_iso_code") or user.get("country_code"),
                 given, listed, user.get("feedback_count"), user.get("feedback_reputation"), stamp, stamp, source))
    con.execute("INSERT INTO mk_snaps (seller_id, at, given, listed) VALUES (?,?,?,?)", (sid, stamp, given, listed))
    rate, days = _rate(con, sid)
    con.execute("UPDATE mk_sellers SET snaps=snaps+1, rate=?, rate_days=? WHERE id=?", (rate, days, sid))


def fetch_profile(con, cfg, v, sid, source=None):
    r = v.user(sid)
    STATE["requests"] += 1
    stamp = T.iso(T.now())
    if r.status_code in (404, 410):
        # profil supprimé : on ne le relève plus
        con.execute("""INSERT INTO mk_sellers (id, first_at, checked_at, snaps, rate, source) VALUES (?,?,?,0,0,?)
                       ON CONFLICT(id) DO UPDATE SET checked_at=excluded.checked_at, rate=0""", (sid, stamp, stamp, source))
        con.commit()
        return {"action": "vendeur", "seller": f"#{sid}", "gone": True}
    if r.status_code != 200:
        raise Limited(f"HTTP {r.status_code}", T.retry_after(r))
    user = (r.json() or {}).get("user") or {}
    store_profile(con, sid, user, stamp, source)
    con.commit()
    row = con.execute("SELECT login, given, rate FROM mk_sellers WHERE id=?", (sid,)).fetchone()
    return {"action": "vendeur", "seller": row["login"] or f"#{sid}", "given": row["given"], "rate": row["rate"]}


def next_refresh(con, cfg):
    due = T.iso(T.now() - timedelta(hours=22))
    return con.execute("""SELECT id FROM mk_sellers WHERE checked_at < ? AND given IS NOT NULL
                          AND (snaps < 2 OR rate >= ?) ORDER BY checked_at, rate DESC LIMIT 1""",
                       (due, cfg_get(cfg, "vendeurs_rythme_min"))).fetchone()


def tracked(con, cfg):
    return con.execute("""SELECT COUNT(*) FROM mk_sellers WHERE given IS NOT NULL AND (snaps < 2 OR rate >= ?)""",
                       (cfg_get(cfg, "vendeurs_rythme_min"),)).fetchone()[0]


def next_candidate(con, cfg):
    """Alterner ventes de l’échantillon et dressings actifs hors filtres personnels."""
    # Limiter les relevés en attente, sans arrêter la découverte au 1 500e profil.
    pending = con.execute("SELECT COUNT(*) FROM mk_sellers WHERE given IS NOT NULL AND snaps=1").fetchone()[0]
    if pending >= cfg_get(cfg, "vendeurs_suivis_max"):
        return None
    # Un créneau de découverte sur quatre aux vendeurs des marques de niche.
    # Garde le même budget de requêtes et laisse les relectures prioritaires.
    slots = con.execute("SELECT COUNT(*) FROM mk_sellers").fetchone()[0]
    if slots % 4 == 0 and con.execute("SELECT 1 FROM sqlite_master WHERE name='pep_items'").fetchone():
        start, end = T.iso(T.now() - timedelta(days=14)), T.iso(T.now())
        niche = con.execute("""WITH sales AS (
              SELECT p.seller_id, p.brand_key, p.sold_at FROM pep_items p
              JOIN pep_brands b ON b.key=p.brand_key
              WHERE b.status='observation' AND p.status='sold' AND p.seller_id>0
                AND p.sold_at BETWEEN ? AND ? AND p.currency='EUR' AND p.price>=?)
            SELECT s.seller_id FROM sales s
            WHERE s.brand_key IN (SELECT brand_key FROM sales GROUP BY brand_key
                                  HAVING COUNT(DISTINCT seller_id)>=2)
              AND NOT EXISTS (SELECT 1 FROM mk_sellers m WHERE m.id=s.seller_id)
            GROUP BY s.seller_id ORDER BY COUNT(DISTINCT s.brand_key) DESC,
              MAX(s.sold_at) DESC, s.seller_id LIMIT 1""",
            (start, end, float(cfg.get("opportunite_prix_min", 25)))).fetchone()
        if niche:
            return (niche[0], "niches")
    queued = seller_pool.candidate(con)
    if queued:
        return queued
    since = T.iso(T.now() - timedelta(days=14))
    def sampled():
        row = con.execute("""SELECT s.seller_id FROM mk_sample s LEFT JOIN mk_sellers m ON m.id=s.seller_id
            WHERE s.first_seen>=? AND (s.st48='sold' OR s.st7='sold') AND s.seller_id>0 AND m.id IS NULL
            GROUP BY s.seller_id ORDER BY COUNT(DISTINCT s.item_id) DESC,MAX(s.first_seen) DESC LIMIT 1""",
            (since,)).fetchone()
        return (row[0], "echantillon") if row else None

    def discovery(at=None):
        # Fenêtre bornée à un instant aléatoire : aucune lecture complète du catalogue.
        at = at or T.iso(T.now() - timedelta(seconds=random.uniform(600, 3 * 86400)))
        row = con.execute("""WITH batch AS (
            SELECT seller_id,brand,id FROM items WHERE tracker=? AND first_seen>=?
            AND currency='EUR' AND price>=? AND seller_id>0 ORDER BY first_seen LIMIT 3000)
            SELECT b.seller_id FROM batch b LEFT JOIN mk_sellers m ON m.id=b.seller_id
            WHERE m.id IS NULL GROUP BY b.seller_id
            ORDER BY COUNT(DISTINCT b.brand) DESC, COUNT(DISTINCT b.id) DESC, random() LIMIT 1""",
            (EXPLORATION, at, float(cfg.get("opportunite_prix_min", 25)))).fetchone()
        return (row[0], "exploration") if row else None

    count = con.execute("SELECT COUNT(*) FROM mk_sellers WHERE source IN ('echantillon','exploration')").fetchone()[0]
    candidate = (discovery() or sampled()) if count % 2 else (sampled() or discovery())
    if not candidate:
        candidate = discovery(T.iso(T.now() - timedelta(days=3)))
    if candidate:
        return candidate
    # Anciennes bases sans échantillon de marché.
    row = con.execute("""SELECT i.seller_id FROM items i LEFT JOIN mk_sellers m ON m.id=i.seller_id
        WHERE i.status='sold' AND i.sold_at>=? AND i.seller_id>0 AND m.id IS NULL
        AND (i.tracker=? OR NOT EXISTS (SELECT 1 FROM items WHERE tracker=? LIMIT 1))
        GROUP BY i.seller_id ORDER BY COUNT(DISTINCT i.id) DESC, MAX(i.sold_at) DESC LIMIT 1""",
        (since, EXPLORATION, EXPLORATION)).fetchone()
    return (row[0], "ventes") if row else None


def next_wardrobe(con, cfg):
    """Dressing des vendeurs les plus rapides, lu une fois par semaine."""
    old = T.iso(T.now() - timedelta(days=7))
    return con.execute("""SELECT id, login FROM mk_sellers WHERE rate >= ? AND (wardrobe_at IS NULL OR wardrobe_at < ?)
                          ORDER BY rate DESC LIMIT 1""", (max(0.5, cfg_get(cfg, "vendeurs_rythme_min")), old)).fetchone()


def read_wardrobe(con, cfg, v, row):
    r = v.wardrobe(row["id"])
    STATE["requests"] += 1
    stamp = T.iso(T.now())
    if r.status_code in (404, 410):
        con.execute("UPDATE mk_sellers SET wardrobe_at=?, mix=NULL WHERE id=?", (stamp, row["id"]))
        con.commit()
        return {"action": "dressing", "seller": row["login"], "items": 0}
    if r.status_code != 200:
        raise Limited(f"HTTP {r.status_code}", T.retry_after(r))
    items = (r.json() or {}).get("items") or []
    con.execute("UPDATE mk_sellers SET wardrobe_at=?, mix=? WHERE id=?",
                (stamp, json.dumps(wardrobe_mix(items, v.base), ensure_ascii=False), row["id"]))
    con.commit()
    return {"action": "dressing", "seller": row["login"], "items": len(items)}


def wardrobe_mix(items, base="https://www.vinted.fr"):
    """Ce que vend un vendeur : types de pièces, marques, prix médian et quelques photos."""
    kinds, brands, prices, photos = Counter(), Counter(), [], []
    for it in items:
        brand = it.get("brand") if isinstance(it.get("brand"), str) else (it.get("brand_title") or "")
        kind = L.product(it.get("title"), brand)
        if kind:
            kinds[kind] += 1
        if brand and brand.lower() != "sans marque":
            brands[brand.strip()] += 1
        p = it.get("price")
        try:
            prices.append(float(p.get("amount") if isinstance(p, dict) else p))
        except (TypeError, ValueError, AttributeError):
            pass
        ph = it.get("photo") or (it.get("photos") or [None])[0]
        if isinstance(ph, dict) and ph.get("url") and len(photos) < 4:
            url = it.get("url") or (base + it["path"] if it.get("path") else None)
            photos.append({"url": ph["url"], "link": url, "price": prices[-1] if prices else None})
    return {"n": len(items), "kinds": kinds.most_common(5), "brands": brands.most_common(5),
            "price": med(prices), "photos": photos}


# ================================================================ catégories

def kind_of(title, brand):
    """Type de pièce lisible (« veste en cuir », « pull », « jean enfant »…) ou None."""
    return L.product(title, brand)


def next_sample(con, cfg):
    """Une annonce à vérifier : d'abord celles vues il y a 7 à 9 jours et encore en vente à 48 h (2e passage),
    une fois sur trois ; sinon une annonce neuve de l'exploration âgée de 48 à 72 h, prise au hasard."""
    now = T.now()
    if STATE["tick"] % 3 == 0:
        row = con.execute("""SELECT item_id, first_seen FROM mk_sample WHERE st48 IN ('active','reserved') AND st7 IS NULL
                             AND first_seen BETWEEN ? AND ? ORDER BY first_seen LIMIT 1""",
                          (T.iso(now - timedelta(days=9)), T.iso(now - timedelta(days=7)))).fetchone()
        if row:
            return row["item_id"], 7
    lo, hi = now - timedelta(hours=72), now - timedelta(hours=48)
    pmin = float(cfg.get("opportunite_prix_min", 25)) * 0.6
    starts = [T.iso(lo + timedelta(seconds=random.random() * (hi - lo).total_seconds())) for _ in range(3)]
    for at in starts + [T.iso(lo)]:
        for r in con.execute("""SELECT id, first_seen, title, brand, price, seller_id, status, sold_at FROM items
                                WHERE tracker=? AND first_seen>=? AND first_seen<? AND price>=? AND currency='EUR'
                                ORDER BY first_seen LIMIT 30""", (EXPLORATION, at, T.iso(hi), pmin)):
            kind = kind_of(r["title"], r["brand"])
            if not kind or con.execute("SELECT 1 FROM mk_sample WHERE item_id=?", (r["id"],)).fetchone():
                continue
            con.execute("""INSERT INTO mk_sample (item_id, first_seen, title, brand, price, kind, seller_id)
                           VALUES (?,?,?,?,?,?,?)""", (r["id"], r["first_seen"], r["title"], r["brand"], r["price"],
                                                     kind, r["seller_id"]))
            return r["id"], 48
    return None


def check_sample(con, cfg, v, item_id, stage):
    st = T.check_one(v, item_id, con)
    STATE["requests"] += 1
    if v.last_status == 429:
        con.rollback()
        raise Limited("HTTP 429", None)
    stamp = T.iso(T.now())
    col = "48" if stage == 48 else "7"
    con.execute(f"UPDATE mk_sample SET st{col}=?, at{col}=? WHERE item_id=?", (st or "inconnu", stamp, item_id))
    # même information pour le reste de l'outil (Marques de niche, Top Vendeurs)
    if st == "sold":
        con.execute("""UPDATE items SET status='sold', sold_at=?, last_checked=?, missing=0
                       WHERE id=? AND status!='sold'""", (stamp, stamp, item_id))
    elif st:
        con.execute("UPDATE items SET status=?, last_checked=? WHERE id=? AND status!='sold'", (st, stamp, item_id))
    con.commit()
    return {"action": "echantillon", "stage": stage, "status": st or "inconnu"}


# ================================================================ file

def next_action(cfg, state=None):
    state = STATE["wrr"] if state is None else state
    total = sum(w for _, w in ROTATION)
    for a, w in ROTATION:
        state[a] = state.get(a, 0) + w
    best = max(ROTATION, key=lambda x: (state.get(x[0], 0), x[1]))[0]
    state[best] -= total
    return best


def run_once(con, cfg, factory=None, force=False):
    """Une requête par tour. Si l'action choisie n'a rien à faire, la suivante est essayée."""
    ensure(con)
    if not force and not STATE["next_at"]:
        pause_row = con.execute("SELECT until_at,reason FROM mk_pause WHERE id=1 AND until_at>?", (time.time(),)).fetchone()
        if pause_row:
            STATE.update(next_at=pause_row[0], last_error=pause_row[1])
    if not force and time.time() < STATE["next_at"]:
        return {"ran": False, "reason": "pause"}
    pause = float(cfg_get(cfg, "marche_pause_s"))
    STATE["tick"] += 1
    first = next_action(cfg)
    order = [first] + [a for a in ("releve", "nouveau", "echantillon", "dressing") if a != first]
    try:
        v = client(cfg, factory)
        res = None
        for action in order:
            if action == "echantillon":
                nxt = next_sample(con, cfg)
                if nxt:
                    res = check_sample(con, cfg, v, *nxt)
            elif action == "releve":
                row = next_refresh(con, cfg)
                if row:
                    res = fetch_profile(con, cfg, v, row["id"])
            elif action == "nouveau":
                cand = next_candidate(con, cfg)
                if cand:
                    res = fetch_profile(con, cfg, v, cand[0], cand[1])
            elif action == "dressing":
                row = next_wardrobe(con, cfg)
                if row:
                    res = read_wardrobe(con, cfg, v, row)
            if res is not None:
                break
        STATE.update(next_at=time.time() + pause, last_action=res, last_error=None)
        return {"ran": res is not None, **(res or {"reason": "rien à faire"})}
    except Limited as e:
        STATE["errors"] += 1
        # Vinted freine : cette file s'efface 15 min pour laisser passer Marques de niche et le flux direct.
        STATE.update(next_at=time.time() + max(pause, 900, min(e.wait or 0, 1800)), last_error=str(e))
        with con:
            con.execute("INSERT OR REPLACE INTO mk_pause VALUES (1,?,?)", (STATE["next_at"], str(e)))
        return {"ran": True, "error": str(e)}
    except Exception as e:           # réseau : nouvelle session au prochain tour
        STATE["errors"] += 1
        _clients.clear()
        STATE.update(next_at=time.time() + max(pause, 60), last_error=str(e)[:120])
        return {"ran": True, "error": str(e)[:120]}


# ================================================================ lecture pour les pages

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
    except (ValueError, TypeError):
        ph = []
    return ph or ([r["photo"]] if r["photo"] else [])


def brand_family(name):
    key = " ".join((name or "").casefold().split())
    if "ralph lauren" in key or key in ("rrl", "double rl"):
        return "ralph lauren"
    return key


def seller_ranking(con, cfg, kind="", brand="", gamme_key="", pro="", sort="rythme", limit=100, discover=False):
    """Sélection par compteur cumulé, ou rythme mesurable après deux relevés."""
    ensure(con)
    if discover:
        rows = con.execute("""SELECT * FROM mk_sellers WHERE given>0 AND snaps>0 AND listed>0
                              AND checked_at>=? ORDER BY given DESC, id LIMIT 1500""",
                           (T.iso(T.now() - timedelta(days=14)),)).fetchall()
    else:
        rows = con.execute("""SELECT * FROM mk_sellers WHERE rate IS NOT NULL AND given IS NOT NULL
                              ORDER BY rate DESC LIMIT 1500""").fetchall()
    out = []
    ids = [r["id"] for r in rows]
    seen = defaultdict(list)
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for it in con.execute(f"""SELECT id, seller_id, title, brand, price, photo, photos, url, status, sold_at,
                                         MAX(tracker='__exploration__') AS general
                                  FROM items WHERE seller_id IN ({','.join('?' * len(part))})
                                  GROUP BY id ORDER BY first_seen DESC""", part):
            if len(seen[it["seller_id"]]) < 60:
                seen[it["seller_id"]].append(it)
    for r in rows:
        try:
            mix = json.loads(r["mix"]) if r["mix"] else None
        except ValueError:
            mix = None
        items = seen.get(r["id"], [])
        if discover:
            # Privilégier les pièces du catalogue général quand elles sont disponibles.
            general = [i for i in items if i["general"]]
            if general:
                items = general
        kinds = Counter(k for k in (kind_of(i["title"], i["brand"]) for i in items) if k)
        brands = Counter(i["brand"].strip() for i in items if i["brand"] and i["brand"] != "Sans marque")
        if mix:
            if discover and mix.get("brands"):
                brands.clear()
            for k, n in mix.get("kinds") or []:
                kinds[k] += n
            for b, n in mix.get("brands") or []:
                brands[b] += n
        price = (mix or {}).get("price") or med([i["price"] for i in items])
        gk, gl = gamme(price)
        if pro == "pro" and not r["business"]:
            continue
        if pro == "particulier" and r["business"]:
            continue
        if gamme_key and gk != gamme_key:
            continue
        if kind and not any(k.startswith(kind) for k in kinds):
            continue
        if brand and brand_family(brand) not in {brand_family(b) for b in brands}:
            continue
        photos = list((mix or {}).get("photos") or [])
        for i in items:
            if len(photos) >= 4:
                break
            ph = _photos(i)
            if ph:
                photos.append({"url": ph[0], "link": i["url"], "price": i["price"]})
        out.append({"id": r["id"], "login": r["login"] or f"#{r['id']}", "pro": bool(r["business"]),
                    "country": r["country"] or "", "rate": r["rate"], "rate_days": r["rate_days"],
                    "month": (r["rate"] or 0) * 30, "ca": r["rate"] * 30 * price if price and r["rate"] is not None else None,
                    "given": r["given"], "listed": r["listed"], "feedback": r["feedback"], "rep": r["rep"],
                    "price": price, "gamme": gk, "gamme_label": gl, "kinds": [k for k, _ in kinds.most_common(3)],
                    "brands": [b for b, _ in brands.most_common(3)], "photos": photos[:4],
                    "wardrobe": bool(mix)})
    if discover:
        out.sort(key=lambda x: (x["given"], x["listed"], -x["id"]), reverse=True)
        if not brand:
            counts = Counter()
            selected = []
            for item in out:
                family = brand_family(item["brands"][0]) if item["brands"] else ""
                if counts[family] < 3:
                    selected.append(item)
                    counts[family] += 1
            out = selected
        for n, item in enumerate(out, 1):
            item["rank"] = n
        return out[:limit], len(out)
    key = {"rythme": lambda x: (x["rate"], x["given"] or 0), "total": lambda x: (x["given"] or 0, x["rate"]),
           "ca": lambda x: (x["ca"] or 0, x["rate"]), "prix": lambda x: (x["price"] or 0, x["rate"])}.get(sort)
    out.sort(key=key or (lambda x: (x["rate"], x["given"] or 0)), reverse=True)
    for n, x in enumerate(out, 1):
        x["rank"] = n
    return out[:limit], len(out)


def seller_counts(con, cfg):
    ensure(con)
    r = con.execute("""SELECT COUNT(*) AS n, SUM(rate IS NOT NULL) AS measured, MAX(checked_at) AS last,
                       SUM(checked_at >= ?) AS today FROM mk_sellers WHERE given IS NOT NULL""",
                    (T.iso(T.now() - timedelta(days=1)),)).fetchone()
    return {"coverage": seller_pool.coverage(con), "profiles": r["n"] or 0, "measured": r["measured"] or 0, "last": r["last"], "today": r["today"] or 0,
            "tracked": tracked(con, cfg)}


def categories(con, cfg, days=14, min_sample=None):
    """Catégories de vêtements : vitesse (échantillon vérifié), volume de ventes vues, prix et délais."""
    ensure(con)
    min_sample = min_sample or cfg_get(cfg, "categorie_echantillon_min")
    since = T.iso(T.now() - timedelta(days=days))
    g = defaultdict(lambda: {"n48": 0, "s48": 0, "n7": 0, "s7": 0, "sold": {}, "asked": []})
    for r in con.execute("SELECT * FROM mk_sample WHERE first_seen>=? AND st48 IS NOT NULL AND st48!='inconnu'", (since,)):
        c = g[r["kind"]]
        if r["price"] is not None:
            c["asked"].append(r["price"])
        if r["st48"] == "gone":
            continue                     # retirée : ni vendue ni invendue
        c["n48"] += 1
        c["s48"] += r["st48"] == "sold"
        if r["st48"] == "sold":
            c["n7"] += 1
            c["s7"] += 1
        elif r["st7"] in ("sold", "active", "reserved"):
            c["n7"] += 1
            c["s7"] += r["st7"] == "sold"
    # ventes repérées par tout l'outil (filtres, exploration, échantillon), une fois par annonce
    for r in con.execute("""SELECT id, title, brand, price, first_seen, sold_at, photo, photos, url, catalog_id, status
                            FROM items WHERE status='sold' AND sold_at>=? AND price>0""", (since,)):
        kind = kind_of(r["title"], r["brand"])
        if kind and r["id"] not in g[kind]["sold"]:
            g[kind]["sold"][r["id"]] = r
    out = []
    pmin = float(cfg.get("opportunite_prix_min", 25))
    for kind, c in g.items():
        sold = list(c["sold"].values())
        if c["n48"] < min_sample and len(sold) < 3:
            continue
        prices = [r["price"] for r in sold]
        delays = [d for d in (_days(r["first_seen"], r["sold_at"]) for r in sold) if d is not None and d >= 0]
        brands = Counter(r["brand"].strip() for r in sold if r["brand"] and r["brand"] != "Sans marque")
        rate = c["s48"] / c["n48"] if c["n48"] >= min_sample else None
        rate7 = c["s7"] / c["n7"] if c["n7"] >= min_sample else None
        photos = []
        for r in sorted(sold, key=lambda r: r["sold_at"], reverse=True):
            ph = _photos(r)
            if ph:
                photos.append({"url": ph[0], "link": r["url"], "price": r["price"]})
            if len(photos) == 4:
                break
        out.append({"kind": kind, "sample": c["n48"], "sold48": c["s48"], "rate": rate,
                    "score": wilson(c["s48"], c["n48"]) if rate is not None else None,
                    "sample7": c["n7"], "rate7": rate7, "sales": len(sold), "per_day": len(sold) / days,
                    "price": med(prices), "asked": med(c["asked"]), "delay": med(delays),
                    "brands": brands.most_common(5), "photos": photos, "cheap": (med(prices) or med(c["asked"]) or 0) < pmin,
                    "rows": sold})
    return out


def empty_category(kind):
    return {"kind": kind, "sample": 0, "sold48": 0, "rate": None, "score": None, "sample7": 0, "rate7": None,
            "sales": 0, "per_day": 0, "price": None, "asked": None, "delay": None, "brands": [], "photos": [],
            "cheap": False, "rows": []}


def sort_categories(rows, sort="vitesse"):
    key = {"vitesse": lambda x: (x["score"] is not None, x["score"] or 0, x["sales"]),
           "ventes": lambda x: (x["sales"], x["score"] or 0),
           "prix": lambda x: (x["price"] or x["asked"] or 0, x["sales"])}.get(sort)
    return sorted(rows, key=key or (lambda x: (x["score"] or 0, x["sales"])), reverse=True)


def sample_counts(con):
    ensure(con)
    r = con.execute("""SELECT COUNT(*) AS n, SUM(st48 IS NOT NULL AND st48!='inconnu') AS checked,
                       SUM(st48='sold') AS sold, SUM(at48 >= ?) AS today FROM mk_sample""",
                    (T.iso(T.now() - timedelta(days=1)),)).fetchone()
    return {"sample": r["checked"] or 0, "sold": r["sold"] or 0, "today": r["today"] or 0}
