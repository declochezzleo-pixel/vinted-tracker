"""
Scans de catégorie et traces vendeur : la partie « Opportunités » façon ResellTrack.

Un scan = une recherche Vinted large (catégories + prix + états + sites Vinted, marque facultative) qui
réutilise le moteur des trackers : c'est une ligne de `trackers` marquée kind='scan' (nom interne
« __scan__<id> », titre lisible dans meta). Ses annonces vont dans `items` comme celles d'un filtre, et
les ventes sont détectées de la même façon (annonce disparue des pages relues → page de l'annonce
ouverte → vendue / retirée / en vente). Une annonce retirée n'est jamais comptée comme vendue.

Une trace vendeur = kind='seller' (nom « __seller__<id> ») : le dressing public du vendeur est relu
régulièrement ; les annonces disparues sont vérifiées de la même façon, les nouvelles annonces, baisses de
prix et republications sont notées dans `trace_events`.

Rythme : une file à part, une action par tour (`scan_pause_s`), avec ses propres sessions Vinted (une par
site, comme pepites.py). Un 429 ici ne ralentit ni le flux direct ni l'analyse des filtres.

Données Vinted (déc. 2026) : la recherche ne renvoie ni brand_id ni catalog_id ni pays du vendeur.
  - catégorie : un scan à plusieurs catégories interroge chaque catégorie séparément (« tranche »), donc
    chaque annonce connaît sa catégorie ;
  - marque : identifiant retrouvé par le nom dans le catalogue local des marques (ref_labels) ;
  - pays : c'est le site Vinted interrogé (vinted.fr, vinted.de…), comme dans les filtres d'achat.
"""
import json
import math
import re
import secrets
import statistics
import time
import unicodedata
from collections import Counter, OrderedDict
from datetime import timedelta
from urllib.parse import urlencode, urlparse

import tracker as T
import filtres as F

SCHEMA = """
CREATE TABLE IF NOT EXISTS scan_slices (          -- tranche d'un scan (site × catégorie) : dernier passage
    tracker TEXT NOT NULL, slice TEXT NOT NULL, last_at TEXT, runs INTEGER DEFAULT 0,
    PRIMARY KEY (tracker, slice)
);
CREATE TABLE IF NOT EXISTS trace_events (         -- changements vus chez un vendeur suivi
    tracker TEXT NOT NULL, item_id INTEGER NOT NULL, kind TEXT NOT NULL,   -- nouvelle | baisse | republication
    old REAL, new REAL, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trace_events ON trace_events(tracker, at);
CREATE TABLE IF NOT EXISTS favorites (            -- scans, niches, modèles et vendeurs mis en favoris
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, key TEXT NOT NULL, label TEXT NOT NULL,
    folder TEXT DEFAULT '', data TEXT DEFAULT '{}', created_at TEXT NOT NULL, UNIQUE (kind, key)
);
CREATE TABLE IF NOT EXISTS fav_folders (name TEXT PRIMARY KEY, created_at TEXT NOT NULL);
"""

SCAN_PREFIX = "__scan__"
SELLER_PREFIX = "__seller__"
DEFAULTS = {
    "scan_pause_s": 20,            # une action (collecte d'une tranche ou vérifications) toutes les N s
    "scan_pages_max": 3,           # pages de 96 annonces relues par tranche et par passage
    "scan_repasse_minutes": 30,    # une tranche n'est relue qu'après N minutes
    "scan_verifs_par_tour": 6,     # pages d'annonces vérifiées par tour
    "scan_verif_heures": 12,       # contrôle de fond des annonces hors des pages relues
    "scan_fiable_jours": 5,        # « Résultats fiables » à partir de N jours…
    "scan_fiable_ventes": 30,      # … et N ventes détectées
    "trace_pages_max": 4,          # pages de dressing relues par passage
    "trace_repasse_minutes": 60,   # un dressing n'est relu qu'après N minutes
    "objectif_coef": 2,            # coefficient de revente visé par défaut (Modèles, fenêtre de filtre)
}
FLAGS = {"www.vinted.fr": "🇫🇷", "www.vinted.be": "🇧🇪", "www.vinted.de": "🇩🇪", "www.vinted.es": "🇪🇸",
         "www.vinted.it": "🇮🇹", "www.vinted.nl": "🇳🇱", "www.vinted.pt": "🇵🇹", "www.vinted.pl": "🇵🇱",
         "www.vinted.at": "🇦🇹", "www.vinted.lu": "🇱🇺", "www.vinted.co.uk": "🇬🇧"}
REGIONS = OrderedDict((
    ("ouest", ("Europe de l'Ouest", ["www.vinted.fr", "www.vinted.be", "www.vinted.de", "www.vinted.es",
                                     "www.vinted.it", "www.vinted.nl", "www.vinted.pt", "www.vinted.lu",
                                     "www.vinted.at"])),
    ("france", ("France", ["www.vinted.fr"])),
    ("europe", ("Toute l'Europe", [d for d, _ in F.PAYS])),
))
STATE = {"next_at": 0.0, "tick": 0, "requests": 0, "errors": 0, "last_action": None, "last_error": None}


def cfg_get(cfg, key):
    try:
        return type(DEFAULTS[key])(cfg.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        return DEFAULTS[key]


def ensure(con):
    con.executescript(SCHEMA)


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip()


def meta(row):
    return F.meta_of(row)


# ================================================================ scans : création

def region_of(domains):
    for key, (label, ds) in REGIONS.items():
        if sorted(ds) == sorted(domains):
            return key, label
    names = dict(F.PAYS)
    return None, ", ".join(names.get(d, d) for d in domains)


def criteria_from_form(f, multi):
    """Critères d'un scan depuis le formulaire (ou une URL Vinted collée, qui sert de base)."""
    base = None
    if (f.get("url") or "").strip():
        base = F.criteria_from_url(f["url"].strip())          # ValueError si ce n'est pas une recherche
    c = {"search_text": (f.get("search_text") or (base or {}).get("search_text") or "").strip(),
         "catalog": [x for x in multi.get("catalog", []) if x.isdigit()] or list((base or {}).get("catalog") or []),
         "brand": [], "status": [x for x in multi.get("status", []) if x.isdigit()] or list((base or {}).get("status") or []),
         "price_from": F._num(f.get("price_from")) if f.get("price_from") else (base or {}).get("price_from"),
         "price_to": F._num(f.get("price_to")) if f.get("price_to") else (base or {}).get("price_to"),
         "domains": [], "extra": list((base or {}).get("extra") or [])}
    c["brand_tokens"] = [x.strip() for x in multi.get("brand", []) if x.strip()]
    if base and base.get("brand"):
        c["brand"] = list(base["brand"])
    region = f.get("region") or ""
    if region in REGIONS:
        c["domains"] = list(REGIONS[region][1])
    else:
        c["domains"] = [d for d in multi.get("domain", []) if d in dict(F.PAYS)]
    if not c["domains"]:
        c["domains"] = [base["domain"]] if base else list(REGIONS["ouest"][1])
    return c


def resolve_brands(con, c):
    """« Carhartt #362 », « 362 » ou un nom connu → identifiants ; renvoie la liste des noms inconnus."""
    known = {v.lower(): k for k, v in F.labels(con, "brand").items()}
    unknown = []
    for token in c.pop("brand_tokens", []):
        m = re.fullmatch(r"(.+?)\s*#(\d+)", token)
        vid = m.group(2) if m else (token if token.isdigit() else known.get(token.lower()))
        if vid:
            if vid not in c["brand"]:
                c["brand"].append(vid)
        else:
            unknown.append(token)
    return unknown


def validate(c):
    errors = []
    if not (c["catalog"] or c["search_text"] or c["brand"]):
        errors.append("Choisis au moins une catégorie (ou une recherche, ou une marque).")
    lo, hi = c.get("price_from"), c.get("price_to")
    if lo is not None and hi is not None and lo > hi:
        errors.append("Le prix minimum dépasse le prix maximum.")
    if len(c["catalog"]) > 12:
        errors.append("12 catégories au plus par scan (chaque catégorie est relue séparément).")
    return errors


def default_title(con, c):
    cats = F.labels(con, "catalog")
    parts = []
    if c.get("search_text"):
        parts.append(c["search_text"].capitalize())
    if c.get("catalog"):
        names = [cats.get(str(i), "#" + str(i)).split(" › ")[-1] for i in c["catalog"]]
        parts.append(", ".join(names[:2]) + (f" +{len(names) - 2}" if len(names) > 2 else ""))
    if c.get("brand"):
        bl = F.labels(con, "brand")
        parts.append(", ".join(bl.get(str(b), "#" + str(b)) for b in c["brand"][:2]))
    title = " · ".join(parts) or "Scan"
    if c.get("price_from") is not None and c.get("price_to") is not None:
        title += f" {c['price_from']:g}–{c['price_to']:g} €"
    elif c.get("price_from") is not None:
        title += f" ≥ {c['price_from']:g} €"
    elif c.get("price_to") is not None:
        title += f" ≤ {c['price_to']:g} €"
    return f"{title} · {region_of(c['domains'])[1]}"[:90]


def scan_url(c, domain=None):
    """URL Vinted du scan (premier site) : sert à « Ajouter aux filtres » et au lien Vinted."""
    crit = {"domain": domain or c["domains"][0], "search_text": c.get("search_text") or "",
            "catalog": c.get("catalog") or [], "brand": c.get("brand") or [], "status": c.get("status") or [],
            "size": [], "color": [], "price_from": c.get("price_from"), "price_to": c.get("price_to"),
            "extra": c.get("extra") or []}
    return F.url_from_criteria(crit)


def create(con, c, title=None, mode="niche"):
    ensure(con)
    name = SCAN_PREFIX + secrets.token_hex(4)
    m = {"title": (title or "").strip()[:90] or default_title(con, c), "mode": mode if mode in ("niche", "vendeur") else "niche",
         "criteria": c}
    stamp = T.iso(T.now())
    con.execute("""INSERT INTO trackers (name, url, created_at, live, active, kind, meta, updated_at, folder)
                   VALUES (?,?,?,0,1,'scan',?,?, '')""",
                (name, scan_url(c), stamp, json.dumps(m, ensure_ascii=False), stamp))
    con.commit()
    return name


def update(con, name, c, title=None, mode=None):
    row = get(con, name)
    m = meta(row)
    old_slices = set(slices(m.get("criteria") or {}))
    m["criteria"] = c
    if title:
        m["title"] = title.strip()[:90]
    if mode in ("niche", "vendeur"):
        m["mode"] = mode
    con.execute("UPDATE trackers SET url=?, meta=?, updated_at=? WHERE name=?",
                (scan_url(c), json.dumps(m, ensure_ascii=False), T.iso(T.now()), name))
    gone = old_slices - set(slices(c))
    for s in gone:
        con.execute("DELETE FROM scan_slices WHERE tracker=? AND slice=?", (name, s))
    con.commit()


def get(con, name):
    return con.execute("SELECT * FROM trackers WHERE name=? AND kind IN ('scan','seller')", (name,)).fetchone()


def delete(con, name):
    row = get(con, name)
    if not row:
        return False
    for table, col in (("trackers", "name"), ("items", "tracker"), ("scan_slices", "tracker"),
                       ("trace_events", "tracker")):
        con.execute(f"DELETE FROM {table} WHERE {col}=?", (name,))
    con.execute("DELETE FROM favorites WHERE (kind='scan' AND key=?) OR (kind IN ('niche','modele') AND key LIKE ?)",
                (name, name + "|%"))
    con.commit()
    return True


def list_scans(con):
    ensure(con)
    return con.execute("SELECT * FROM trackers WHERE kind='scan' ORDER BY created_at DESC").fetchall()


def slices(c):
    """Tranches d'un scan : « domaine|catégorie » (catégorie vide = pas de catégorie)."""
    cats = c.get("catalog") or [""]
    return [f"{d}|{k}" for d in c.get("domains") or ["www.vinted.fr"] for k in cats]


def slice_params(c, sl):
    domain, cat = sl.split("|", 1)
    crit = dict(c)
    crit["catalog"] = [cat] if cat else []
    _, params = T.url_to_params(scan_url(crit, domain))
    return domain, (int(cat) if cat else None), params


# ================================================================ moteur (file séparée)

_clients = {}


def client(domain, cfg, factory=None):
    v = _clients.get(domain)
    if v is None:
        v = (factory or T.Vinted)(domain, cfg)
        v.inline_retry = False            # pas d'attente bloquante : la pause est gérée par la file
        _clients[domain] = v
    return v


class Limited(Exception):
    """Vinted freine (429) ou refuse : la file fait une pause, le reste de l'outil continue."""

    def __init__(self, msg, wait=None):
        super().__init__(msg)
        self.wait = wait


def _http(r):
    if r.status_code != 200:
        raise Limited(f"HTTP {r.status_code}", T.retry_after(r))


_brand_ids = {"at": 0.0, "map": {}}


def brand_ids(con, ttl=600):
    """Nom de marque (normalisé) → identifiant Vinted, d'après le catalogue local des marques."""
    if time.time() - _brand_ids["at"] > ttl or not _brand_ids["map"]:
        mp = {}
        for r in con.execute("SELECT vid, name FROM ref_labels WHERE kind='brand' ORDER BY n ASC"):
            mp[norm(r["name"])] = int(r["vid"]) if str(r["vid"]).isdigit() else None
        _brand_ids.update(at=time.time(), map=mp)
    return _brand_ids["map"]


def _enrich(con, d, it, catalog_id=None):
    if catalog_id and not d.get("catalog_id"):
        d["catalog_id"] = catalog_id
    if not d.get("brand_id") and d.get("brand") and d["brand"] != "Sans marque":
        d["brand_id"] = brand_ids(con).get(norm(d["brand"]))
    d["business"] = 1 if ((it.get("user") or {}).get("business") or it.get("is_business_user")) else 0
    return d


def _store(con, tracker, domain, d, stamp):
    new = T.insert_item(con, tracker, domain, d, stamp)
    if not new:
        con.execute("""UPDATE items SET catalog_id=COALESCE(catalog_id, ?), brand_id=COALESCE(brand_id, ?)
                       WHERE id=? AND tracker=?""", (d.get("catalog_id"), d.get("brand_id"), d["id"], tracker))
    return new


def collect_slice(con, cfg, row, sl, factory=None):
    """Relit les pages d'une tranche : nouvelles annonces, annonces encore en ligne, disparues à vérifier."""
    c = meta(row).get("criteria") or {}
    domain, cat, params = slice_params(c, sl)
    v = client(domain, cfg, factory)
    stamp = T.iso(T.now())
    seen, organic, new, complete = set(), [], 0, False
    for page in range(1, cfg_get(cfg, "scan_pages_max") + 1):
        params["page"] = page
        r = v.search(params)
        STATE["requests"] += 1
        if r.status_code != 200:
            if page == 1:
                _http(r)
            break
        js = r.json() or {}
        items = js.get("items") or []
        if not items:
            complete = True
            break
        for it in items:
            try:
                d = _enrich(con, T.parse_item(it, v.base), it, cat)
            except (KeyError, TypeError, ValueError):
                continue
            seen.add(d["id"])
            if not it.get("promoted"):
                organic.append(d["id"])
            new += _store(con, row["name"], domain, d, stamp)
        pg = js.get("pagination") or {}
        if pg.get("total_pages") and pg.get("current_page", page) >= pg["total_pages"]:
            complete = True
            break
    if seen:
        con.executemany("""UPDATE items SET last_seen=?, missing=0, status='active'
                           WHERE tracker=? AND id=? AND status IN ('active','reserved','hidden')""",
                        [(stamp, row["name"], i) for i in seen])
        floor = None if complete else (min(organic) if organic else min(seen))
        where, args = "tracker=? AND domain=? AND status IN ('active','reserved','hidden')", [row["name"], domain]
        if cat:
            where += " AND catalog_id=?"
            args.append(cat)
        missing = [r[0] for r in con.execute(f"SELECT id FROM items WHERE {where}", args)
                   if r[0] not in seen and (floor is None or r[0] > floor)]
        con.executemany("UPDATE items SET missing=1 WHERE tracker=? AND id=?", [(row["name"], i) for i in missing])
    else:
        missing = []
    con.execute("""INSERT INTO scan_slices (tracker, slice, last_at, runs) VALUES (?,?,?,1)
                   ON CONFLICT(tracker, slice) DO UPDATE SET last_at=excluded.last_at, runs=runs+1""",
                (row["name"], sl, stamp))
    m = meta(row)
    if not m.get("first_pass_at"):
        m["first_pass_at"] = stamp
        con.execute("UPDATE trackers SET meta=? WHERE name=?", (json.dumps(m, ensure_ascii=False), row["name"]))
    con.commit()
    return {"action": "scan", "scan": m.get("title"), "slice": sl, "new": new, "seen": len(seen),
            "missing": len(missing)}


def next_slice(con, cfg):
    """Tranche la plus en retard parmi les scans actifs (jamais lue d'abord)."""
    due = T.iso(T.now() - timedelta(minutes=cfg_get(cfg, "scan_repasse_minutes")))
    best = None
    for row in con.execute("SELECT * FROM trackers WHERE kind='scan' AND COALESCE(active,1)=1"):
        c = meta(row).get("criteria") or {}
        last = {r["slice"]: r["last_at"] or "" for r in con.execute(
            "SELECT slice, last_at FROM scan_slices WHERE tracker=?", (row["name"],))}
        for sl in slices(c):
            at = last.get(sl, "")
            if at <= due and (best is None or at < best[0]):
                best = (at, row, sl)
    return best


# ---------------------------------------------------------------- traces vendeur

def parse_profile(text, con=None):
    """Identifiant de vendeur depuis une URL de profil (…/member/123-login), un nombre, ou un login déjà vu."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Colle le login ou l'URL du profil Vinted du vendeur.")
    m = re.search(r"/member/(?:general/)?(\d+)(?:-([\w.\-]+))?", text)
    if m:
        u = urlparse(text if text.startswith("http") else "https://" + text.lstrip("/"))
        host = u.netloc.lower() if u.netloc else "www.vinted.fr"
        host = host if host.startswith("www.") else "www." + host
        return int(m.group(1)), m.group(2), host if host in dict(F.PAYS) else "www.vinted.fr"
    if text.isdigit():
        return int(text), None, "www.vinted.fr"
    login = text.lstrip("@")
    if con is not None:
        r = con.execute("""SELECT seller_id, seller_login, domain FROM items WHERE seller_login=? COLLATE NOCASE
                           AND seller_id IS NOT NULL LIMIT 1""", (login,)).fetchone()
        if r:
            return int(r["seller_id"]), r["seller_login"], r["domain"] or "www.vinted.fr"
    raise ValueError(f"Vendeur « {login} » jamais vu dans ta collecte : colle l'URL de son profil Vinted "
                     "(…/member/123456-login), qui contient son identifiant.")


def create_trace(con, seller_id, login=None, domain="www.vinted.fr", tag=""):
    ensure(con)
    name = f"{SELLER_PREFIX}{int(seller_id)}"
    if get(con, name):
        return name, False
    if not login:
        r = con.execute("SELECT seller_login FROM items WHERE seller_id=? AND seller_login IS NOT NULL LIMIT 1",
                        (int(seller_id),)).fetchone()
        login = r[0] if r else None
    m = {"title": login or f"Vendeur {seller_id}", "seller_id": int(seller_id), "login": login, "tag": tag.strip()[:30],
         "domain": domain}
    stamp = T.iso(T.now())
    con.execute("""INSERT INTO trackers (name, url, created_at, live, active, kind, meta, updated_at, folder)
                   VALUES (?,?,?,0,1,'seller',?,?, '')""",
                (name, f"https://{domain}/member/{int(seller_id)}", stamp, json.dumps(m, ensure_ascii=False), stamp))
    con.commit()
    return name, True


def list_traces(con):
    ensure(con)
    return con.execute("SELECT * FROM trackers WHERE kind='seller' ORDER BY created_at DESC").fetchall()


def _wardrobe_item(it):
    """Les annonces du dressing ont une marque et une taille en texte : on les ramène au format de la recherche."""
    it = dict(it)
    if isinstance(it.get("brand"), str):
        it["brand_title"] = it.get("brand_title") or it["brand"]
        it.pop("brand")
    if isinstance(it.get("size"), str):
        it["size_title"] = it.get("size_title") or it["size"]
        it.pop("size")
    return it


def collect_trace(con, cfg, row, factory=None):
    """Relit le dressing d'un vendeur suivi. Nouvelles annonces, baisses de prix et republications notées ;
    les annonces disparues sont vérifiées ensuite (vendue / retirée)."""
    m = meta(row)
    domain = m.get("domain") or "www.vinted.fr"
    v = client(domain, cfg, factory)
    stamp = T.iso(T.now())
    first = not m.get("first_pass_at")
    known = {r["id"]: r for r in con.execute("SELECT id, price, title, status FROM items WHERE tracker=?", (row["name"],))}
    gone_titles = {}
    for r in known.values():
        if r["status"] in ("sold", "gone"):
            gone_titles.setdefault(norm_title(r["title"]), r["id"])
    seen, new, events, complete = set(), 0, [], False
    for page in range(1, cfg_get(cfg, "trace_pages_max") + 1):
        r = v.wardrobe(m["seller_id"], page=page)
        STATE["requests"] += 1
        if r.status_code in (404, 410) and page == 1:
            con.execute("UPDATE trackers SET active=0 WHERE name=?", (row["name"],))
            con.commit()
            return {"action": "trace", "seller": m.get("title"), "error": "profil introuvable"}
        if r.status_code != 200:
            if page == 1:
                _http(r)
            break
        js = r.json() or {}
        items = js.get("items") or []
        if not items:
            complete = True
            break
        for it in items:
            if it.get("is_closed") or it.get("is_sold"):
                continue          # vendue avant le suivi : date de vente inconnue, pas comptée
            try:
                d = _enrich(con, T.parse_item(_wardrobe_item(it), v.base), it)
            except (KeyError, TypeError, ValueError):
                continue
            d["seller_id"] = d.get("seller_id") or m["seller_id"]
            d["seller_login"] = d.get("seller_login") or m.get("login")
            seen.add(d["id"])
            old = known.get(d["id"])
            if old is None:
                new += _store(con, row["name"], domain, d, stamp)
                if not first:
                    kind = "republication" if norm_title(d["title"]) in gone_titles else "nouvelle"
                    events.append((row["name"], d["id"], kind, None, d["price"], stamp))
            elif d["price"] is not None and old["price"] is not None and d["price"] < old["price"] - 0.01:
                con.execute("UPDATE items SET price=? WHERE id=? AND tracker=?", (d["price"], d["id"], row["name"]))
                events.append((row["name"], d["id"], "baisse", old["price"], d["price"], stamp))
        pg = js.get("pagination") or {}
        if (pg.get("total_pages") and page >= pg["total_pages"]) or len(items) < 90:
            complete = True
            break
    con.executemany("INSERT INTO trace_events (tracker, item_id, kind, old, new, at) VALUES (?,?,?,?,?,?)", events)
    if seen:
        con.executemany("""UPDATE items SET last_seen=?, missing=0, status='active'
                           WHERE tracker=? AND id=? AND status IN ('active','reserved','hidden')""",
                        [(stamp, row["name"], i) for i in seen])
        floor = None if complete else min(seen)
        missing = [i for i, r in known.items() if r["status"] in ("active", "reserved", "hidden")
                   and i not in seen and (floor is None or i > floor)]
        con.executemany("UPDATE items SET missing=1 WHERE tracker=? AND id=?", [(row["name"], i) for i in missing])
    m["first_pass_at"] = m.get("first_pass_at") or stamp
    m["last_read"] = stamp
    con.execute("UPDATE trackers SET meta=? WHERE name=?", (json.dumps(m, ensure_ascii=False), row["name"]))
    con.commit()
    return {"action": "trace", "seller": m.get("title"), "new": new, "events": len(events), "seen": len(seen)}


def next_trace(con, cfg):
    due = T.iso(T.now() - timedelta(minutes=cfg_get(cfg, "trace_repasse_minutes")))
    best = None
    for row in con.execute("SELECT * FROM trackers WHERE kind='seller' AND COALESCE(active,1)=1"):
        at = meta(row).get("last_read") or ""
        if at <= due and (best is None or at < best[0]):
            best = (at, row)
    return best[1] if best else None


# ---------------------------------------------------------------- vérification des ventes

def verify(con, cfg, factory=None):
    """Ouvre la page des annonces disparues (puis, en fond, des plus anciennes) des scans et traces."""
    due = T.iso(T.now() - timedelta(hours=cfg_get(cfg, "scan_verif_heures")))
    rows = con.execute(f"""SELECT id, domain, MAX(missing) AS m FROM items
                           WHERE status IN ('active','reserved','hidden') AND tracker IN ({T.OTHER_TRACKERS_SQL})
                             AND (missing=1 OR (COALESCE(last_seen, first_seen) < ? AND COALESCE(last_checked,'') < ?))
                           GROUP BY id ORDER BY m DESC, COALESCE(last_checked,'') LIMIT ?""",
                       (due, due, cfg_get(cfg, "scan_verifs_par_tour"))).fetchall()
    if not rows:
        return None
    out = {}
    for row in rows:
        v = client(row["domain"], cfg, factory)
        st = T.check_one(v, row["id"], con)
        STATE["requests"] += 1
        if v.last_status == 429:
            raise Limited("HTTP 429")
        stamp = T.iso(T.now())
        if st is None:
            con.execute("UPDATE items SET last_checked=? WHERE id=?", (stamp, row["id"]))
            out["indéterminé"] = out.get("indéterminé", 0) + 1
        elif st == "sold":
            con.execute("""UPDATE items SET status='sold', sold_at=?, last_checked=?, missing=0
                           WHERE id=? AND status!='sold'""", (stamp, stamp, row["id"]))
        else:
            con.execute("UPDATE items SET status=?, last_checked=?, missing=0 WHERE id=?", (st, stamp, row["id"]))
        if st:
            out[st] = out.get(st, 0) + 1
        con.commit()
    return {"action": "verification", "checked": len(rows), "result": out}


def run_once(con, cfg, factory=None, force=False):
    """Une action par tour : collecte d'une tranche de scan, d'un dressing suivi, ou vérifications.
    Les vérifications passent une fois sur deux, sinon dès qu'il n'y a rien d'autre à faire."""
    ensure(con)
    now = time.time()
    if not force and now < STATE["next_at"]:
        return {"ran": False, "reason": "pause"}
    pause = float(cfg_get(cfg, "scan_pause_s"))
    STATE["tick"] += 1
    try:
        # passage des annonces suivies trop longtemps en « invendue », comme pour les filtres
        cutoff = T.iso(T.now() - timedelta(days=cfg["duree_suivi_jours"]))
        con.execute(f"""UPDATE items SET status='unsold' WHERE status IN ('active','reserved','hidden')
                        AND first_seen < ? AND tracker IN ({T.OTHER_TRACKERS_SQL})""", (cutoff,))
        order = ["verifier", "collecter"] if STATE["tick"] % 2 == 0 else ["collecter", "verifier"]
        res = None
        for step in order:
            if step == "verifier":
                res = verify(con, cfg, factory)
            else:
                nxt = next_slice(con, cfg)
                trace = next_trace(con, cfg)
                if nxt and (trace is None or STATE["tick"] % 3):
                    res = collect_slice(con, cfg, nxt[1], nxt[2], factory)
                elif trace is not None:
                    res = collect_trace(con, cfg, trace, factory)
            if res is not None:
                break
        STATE.update(next_at=time.time() + pause, last_action=res, last_error=None)
        return {"ran": res is not None, **(res or {"reason": "rien à faire"})}
    except Limited as e:
        STATE["errors"] += 1
        STATE.update(next_at=time.time() + max(pause, 120, min(e.wait or 0, 900)), last_error=str(e))
        return {"ran": True, "error": str(e)}
    except Exception as e:           # réseau : nouvelle session au prochain tour
        STATE["errors"] += 1
        _clients.clear()
        STATE.update(next_at=time.time() + max(pause, 60), last_error=str(e)[:120])
        return {"ran": True, "error": str(e)[:120]}


# ================================================================ analyse

def norm_title(title):
    """Titre comparable (republications) : minuscules, sans accents, chiffres ni ponctuation."""
    t = norm(title)
    t = re.sub(r"\d+", " ", t)
    return re.sub(r"[^a-z]+", " ", t).strip()


def days(a, b):
    return (T.parse_iso(b) - T.parse_iso(a)).total_seconds() / 86400


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def dedupe(rows, include_reposts=False):
    """Republications : même vendeur + même titre (chiffres et tailles retirés), mise en ligne après la
    disparition de la précédente. Sans l'option, seule la première annonce compte (une republication n'est pas
    une nouvelle offre). Deux annonces identiques en ligne en même temps (deux tailles) comptent toutes les deux."""
    if include_reposts:
        return list(rows)
    last = {}
    out = []
    for r in sorted(rows, key=lambda r: (r["first_seen"], r["id"])):
        if not r["seller_id"]:
            out.append(r)
            continue
        key = (r["seller_id"], norm_title(r["title"]))
        prev = last.get(key)
        if prev is not None and prev["status"] in ("gone", "sold", "unsold") and \
                (prev["last_seen"] or prev["first_seen"]) < r["first_seen"]:
            continue              # republication : la précédente avait disparu quand celle-ci est apparue
        last[key] = r
        out.append(r)
    return out


def scan_rows(con, name, include_reposts=False):
    rows = con.execute("SELECT * FROM items WHERE tracker=?", (name,)).fetchall()
    return dedupe(rows, include_reposts)


def status(con, cfg, row, rows=None):
    """« Collecte en cours · J+X · N annonces suivies » puis « Résultats fiables »."""
    rows = rows if rows is not None else scan_rows(con, row["name"])
    age = max(0, int(days(row["created_at"], T.iso(T.now()))))
    sold = sum(1 for r in rows if r["status"] == "sold")
    reliable = age >= cfg_get(cfg, "scan_fiable_jours") and sold >= cfg_get(cfg, "scan_fiable_ventes")
    text = "Résultats fiables" if reliable else f"Collecte en cours · J+{age} · {len(rows)} annonces suivies"
    return {"reliable": reliable, "text": text, "age": age, "n": len(rows), "sold": sold}


def per_day(rows, n=14, key="sold_at"):
    today = T.now().astimezone().date()
    out = OrderedDict(((today - timedelta(days=i)).isoformat(), 0) for i in range(n - 1, -1, -1))
    for r in rows:
        v = r[key] if key in r.keys() else None
        if not v:
            continue
        d = T.parse_iso(v).astimezone().date().isoformat()
        if d in out:
            out[d] += 1
    return out


def niche_score(sold, total, avg_price, cfg=None):
    """Même logique que le score marque (taux de vente pondéré par le volume) + bonus de prix moyen."""
    if not total:
        return 0
    rate = sold / total
    base = 100 * rate * min(1.0, (math.log1p(sold) / math.log1p(20)))
    price = min(1.0, max(0.0, ((avg_price or 0) - 15) / 135))       # 15 € → 0, 150 € → 1
    return round(0.8 * base + 20 * price)


def badge(score, n):
    if n < 5:
        return "faible", "Faible"
    if score >= 45:
        return "bonne", "Bonne niche"
    if score >= 25:
        return "surveiller", "À surveiller"
    return "faible", "Faible"


def sell_days(r):
    return days(r["first_seen"], r["sold_at"]) if r["status"] == "sold" and r["sold_at"] else None


def gender(cat_path):
    root = (cat_path or "").split(" › ")[0]
    return root if root in ("Femmes", "Hommes", "Enfants") else (root or "Autre")


def sell_rate_window(rows, start, end):
    """Part des annonces en vente au début de la fenêtre qui se sont vendues pendant la fenêtre."""
    alive = [r for r in rows if r["first_seen"] < end and not (r["status"] in ("sold",) and r["sold_at"] and r["sold_at"] < start)
             and not (r["status"] in ("gone", "unsold") and (r["last_checked"] or r["last_seen"] or "") < start)]
    sold = [r for r in alive if r["status"] == "sold" and r["sold_at"] and start <= r["sold_at"] < end]
    return len(sold) / len(alive) if alive else None


def overview(con, cfg, row, rows):
    cats = F.labels(con, "catalog")
    sold = [r for r in rows if r["status"] == "sold"]
    now = T.now()
    w1, w2 = T.iso(now - timedelta(days=7)), T.iso(now - timedelta(days=14))
    cur, prev = sell_rate_window(rows, w1, T.iso(now)), sell_rate_window(rows, w2, w1)

    def top(key, n=6):
        c = Counter(key(r) for r in sold)
        c.pop(None, None)
        c.pop("", None)
        return c.most_common(n)
    return {
        "total": len(rows), "sold": len(sold), "rate": len(sold) / len(rows) if rows else None,
        "rate_delta": (cur - prev) if cur is not None and prev is not None else None,
        "speed": med([sell_days(r) for r in sold]), "avg_price": mean([r["price"] for r in rows]),
        "avg_sold": mean([r["price"] for r in sold]), "per_day": per_day(sold),
        "brands": top(lambda r: r["brand"] if r["brand"] != "Sans marque" else None),
        "sizes": top(lambda r: r["size"]),
        "genders": top(lambda r: gender(cats.get(str(r["catalog_id"]))) if r["catalog_id"] else None),
        "gone": sum(1 for r in rows if r["status"] == "gone"),
    }


def first_pass(row):
    return meta(row).get("first_pass_at") or row["created_at"]


def niches(con, cfg, row, rows):
    """Niche = marque × catégorie. Libellés via le catalogue local (ref_labels)."""
    cats = F.labels(con, "catalog")
    bids = brand_ids(con)
    stamp = T.iso(T.now())
    obs = max(1.0, days(row["created_at"], stamp))
    fp = first_pass(row)
    since_fp = max(1.0, days(fp, stamp))
    backfill_end = T.iso(T.parse_iso(fp) + timedelta(minutes=30))
    groups = {}
    for r in rows:
        if r["brand"] in (None, "", "Sans marque"):
            continue
        groups.setdefault((norm(r["brand"]), r["catalog_id"]), []).append(r)
    out = []
    for (bkey, cat), rs in groups.items():
        sold = [r for r in rs if r["status"] == "sold"]
        brand = Counter(r["brand"] for r in rs).most_common(1)[0][0]
        bid = next((r["brand_id"] for r in rs if r["brand_id"]), None) or bids.get(bkey)
        avg = mean([r["price"] for r in sold]) if sold else mean([r["price"] for r in rs])
        sc = niche_score(len(sold), len(rs), avg, cfg)
        cls, label = badge(sc, len(rs))
        cat_label = cats.get(str(cat), "") if cat else ""
        out.append({
            "key": f"{bkey}|{cat or ''}", "brand": brand, "brand_id": bid, "catalog_id": cat,
            "catalog": cat_label.split(" › ")[-1] if cat_label else "Toutes catégories", "catalog_path": cat_label,
            "score": sc, "badge": cls, "badge_label": label, "avg_price": avg, "n": len(rs), "sold": len(sold),
            "rate": len(sold) / len(rs), "sales_day": len(sold) / obs,
            "adds_day": sum(1 for r in rs if r["first_seen"] > backfill_end) / since_fp,
            "sell_days": med([sell_days(r) for r in sold]),
            "photo": next((json.loads(r["photos"] or "[]") or [r["photo"]] for r in sorted(
                sold or rs, key=lambda r: r["sold_at"] or r["first_seen"], reverse=True) if r["photo"]), [None])[0],
        })
    out.sort(key=lambda x: (x["score"], x["sold"]), reverse=True)
    return out


def cards(rows, limit=600):
    """Cartes de vente (même composant que la fiche tracker)."""
    now = T.now()
    out = []
    sold = sorted((r for r in rows if r["status"] == "sold"), key=lambda r: r["sold_at"] or "", reverse=True)
    for r in sold[:limit]:
        try:
            photos = json.loads(r["photos"] or "[]")
        except ValueError:
            photos = []
        if not photos and r["photo"]:
            photos = [r["photo"]]
        out.append({"id": r["id"], "title": r["title"], "brand": r["brand"], "size": r["size"], "cond": r["condition"],
                    "price": r["price"], "url": r["url"], "photos": photos[:3], "favs": r["favs"],
                    "flag": FLAGS.get(r["domain"], ""),
                    "ago": (now - T.parse_iso(r["sold_at"])).total_seconds() / 86400 if r["sold_at"] else None,
                    "in": days(r["first_seen"], r["sold_at"]) if r["sold_at"] else None})
    return out


def flux_rows(rows, brand_key=None, catalog_id=None, ids=None):
    out = []
    for r in rows:
        if brand_key is not None and norm(r["brand"]) != brand_key:
            continue
        if catalog_id is not None and (r["catalog_id"] or None) != catalog_id:
            continue
        if ids is not None and r["id"] not in ids:
            continue
        out.append(r)
    return out


# ---------------------------------------------------------------- prix d'achat (objectif)

def buy_price(resale, coef, cfg):
    """Prix d'achat max pour revendre `resale` avec le coefficient visé, après frais de protection acheteur
    (même formule que la recommandation des filtres) : total payé = prix × (1 + frais %) + frais fixe."""
    if not resale or not coef or coef <= 0:
        return None
    fee_pct = float(cfg.get("frais_protection_pct", 5)) / 100
    fee_fix = float(cfg.get("frais_protection_fixe", 0.7))
    p = int((resale / coef - fee_fix) / (1 + fee_pct))
    return p if p > 0 else None


def margin(resale, price, cfg):
    if resale is None or price is None:
        return None
    fee_pct = float(cfg.get("frais_protection_pct", 5)) / 100
    fee_fix = float(cfg.get("frais_protection_fixe", 0.7))
    return resale - (price * (1 + fee_pct) + fee_fix)


# ---------------------------------------------------------------- favoris

def fav_toggle(con, kind, key, label, data=None, folder=""):
    ensure(con)
    if con.execute("SELECT 1 FROM favorites WHERE kind=? AND key=?", (kind, key)).fetchone():
        con.execute("DELETE FROM favorites WHERE kind=? AND key=?", (kind, key))
        con.commit()
        return False
    con.execute("INSERT INTO favorites (kind, key, label, folder, data, created_at) VALUES (?,?,?,?,?,?)",
                (kind, key, label[:120], folder or "", json.dumps(data or {}, ensure_ascii=False), T.iso(T.now())))
    con.commit()
    return True


def fav_keys(con, kind):
    ensure(con)
    return {r[0] for r in con.execute("SELECT key FROM favorites WHERE kind=?", (kind,))}


def fav_list(con):
    ensure(con)
    return con.execute("SELECT * FROM favorites ORDER BY folder COLLATE NOCASE, created_at DESC").fetchall()


def fav_folders(con):
    ensure(con)
    names = {r[0] for r in con.execute("SELECT name FROM fav_folders")}
    names |= {r[0] for r in con.execute("SELECT DISTINCT folder FROM favorites WHERE folder!=''")}
    return sorted(names, key=str.lower)


def folder_create(con, name):
    name = (name or "").strip()[:40]
    if not name:
        raise ValueError("Donne un nom au dossier.")
    con.execute("INSERT OR IGNORE INTO fav_folders (name, created_at) VALUES (?,?)", (name, T.iso(T.now())))
    con.commit()
    return name


def folder_rename(con, old, new):
    new = (new or "").strip()[:40]
    if not new:
        raise ValueError("Donne un nom au dossier.")
    con.execute("DELETE FROM fav_folders WHERE name=?", (old,))
    con.execute("INSERT OR IGNORE INTO fav_folders (name, created_at) VALUES (?,?)", (new, T.iso(T.now())))
    con.execute("UPDATE favorites SET folder=? WHERE folder=?", (new, old))
    con.commit()


def folder_delete(con, name):
    """Supprime le dossier ; ses favoris restent, sans dossier."""
    con.execute("DELETE FROM fav_folders WHERE name=?", (name,))
    con.execute("UPDATE favorites SET folder='' WHERE folder=?", (name,))
    con.commit()


def fav_move(con, fav_id, folder):
    con.execute("UPDATE favorites SET folder=? WHERE id=?", ((folder or "").strip()[:40], int(fav_id)))
    con.commit()


def fav_delete(con, fav_id):
    con.execute("DELETE FROM favorites WHERE id=?", (int(fav_id),))
    con.commit()


# ---------------------------------------------------------------- export

def csv_bytes(header, rows):
    import csv
    import io
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    num = lambda x: "" if x is None else (f"{x:.2f}".replace(".", ",") if isinstance(x, float) else x)
    for r in rows:
        w.writerow([num(x) for x in r])
    return buf.getvalue().encode("utf-8")


def export_scan(con, name, include_reposts=False):
    rows = scan_rows(con, name, include_reposts)
    local = lambda x: T.parse_iso(x).astimezone().strftime("%d/%m/%Y %H:%M") if x else ""
    cats = F.labels(con, "catalog")
    out = []
    for r in sorted(rows, key=lambda r: r["first_seen"], reverse=True):
        out.append([r["title"], r["brand"], cats.get(str(r["catalog_id"]), "") if r["catalog_id"] else "", r["size"],
                    r["condition"], r["price"], {"sold": "vendue", "gone": "retirée", "unsold": "invendue"}.get(
                        r["status"], "en vente"), local(r["first_seen"]), local(r["sold_at"]),
                    (sell_days(r) * 24) if sell_days(r) is not None else None, r["seller_login"] or "",
                    dict(F.PAYS).get(r["domain"], r["domain"]), r["url"]])
    return csv_bytes(["Titre", "Marque", "Catégorie", "Taille", "État", "Prix estimé (€)", "Statut", "Vu le", "Vendu le",
                      "Vendu en (h)", "Vendeur", "Site", "Lien"], out)


def urlq(**kw):
    return urlencode({k: v for k, v in kw.items() if v not in (None, "")})
