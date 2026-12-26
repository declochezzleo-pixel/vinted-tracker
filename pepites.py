"""
Pépites : marques pointues, désirables et rentables, moins connues que tes marques de référence.

Découverte par les vendeurs (l'essentiel) :
  On part de `marques_reference` (Our Legacy, Auralee, Lemaire…) et des pépites déjà confirmées. Action
  « vendeurs » : une recherche par marque (brand_ids, plus récentes d'abord) donne les vendeurs qui la
  vendent. Action « dressing » : on lit le dressing public d'un vendeur (une requête) et on compte les
  marques qu'il vend. Une marque candidate a un score de co-occurrence : le nombre de vendeurs « de goût »
  distincts qui la vendent, pondéré par la qualité de chaque vendeur (part de marques de référence ou de
  pépites dans son dressing). Elle n'est mesurée qu'à partir de `pepite_cooc_min` vendeurs. Les pépites
  confirmées deviennent à leur tour des sources de vendeurs : la boucle s'améliore toute seule. La
  découverte par mots-clés reste, à 10 % des tours, toujours au-dessus de `pepite_prix_recherche_min`.

Filtres anti-bruit, avant toute mesure :
  - générique : nom de `marques_generiques` (mot entier) ou de moins de 3 caractères, sauf liste blanche ;
  - non_reference : Vinted ne connaît pas la marque (recherche de marques par nom, une requête). Une marque
    reconnue entre dans le catalogue local (ref_labels kind='brand') avec son identifiant officiel ;
  - boutique : moins de `pepite_vendeurs_min` vendeurs distincts dans l'échantillon, premier vendeur au-delà
    de `pepite_part_vendeur_max` des annonces, ou plus de la moitié en « neuf avec étiquette » chez ≤ 3
    vendeurs (revendeur pro, dropshipping) ;
  - grand public (au-delà de `pepite_offre_max` annonces), trop confidentielle, trop bon marché : comme avant.

Mesure de la demande : on suit un échantillon d'annonces et on sait lesquelles se vendent. La vérification
se fait par marque : une recherche des pages 1-2 ; une annonce suivie encore présente est en vente, sans
requête de plus. Seules celles qui ont disparu (et qui auraient dû apparaître) ouvrent leur page.

Score sur 100, expliqué composante par composante (poids dans `pepite_poids`) : demande (borne basse de
Wilson à 90 % de la part vendue en 7 jours), vitesse, argent (€ vendus par semaine), niveau de prix,
prime de revente, goût (co-occurrence). La rareté ajoute au plus 10 % et ne fait jamais passer une marque
devant une marque plus demandée.

Rythme : une action par tour, espacée de `pepite_pause_s`, en rotation pondérée (`pepite_rotation`),
avec sa propre session Vinted (un 429 ici ne ralentit ni le flux direct ni l'analyse).
"""
import json
import math
import random
import re
import statistics
import time
import unicodedata
from collections import Counter
from datetime import timedelta
from urllib.parse import urlencode

import tracker as T

DOMAIN = "www.vinted.fr"
# Marques grand public exclues d'office (en plus du seuil d'offre). Modifiable dans config.json.
GRAND_PUBLIC = (
    "nike", "adidas", "jordan", "puma", "reebok", "new balance", "asics", "converse", "vans", "fila", "kappa",
    "carhartt", "carhartt wip", "dickies", "the north face", "patagonia", "columbia", "levi's", "lee", "wrangler",
    "ralph lauren", "polo ralph lauren", "lacoste", "tommy hilfiger", "calvin klein", "hugo boss", "boss",
    "zara", "h&m", "mango", "bershka", "pull & bear", "pull&bear", "stradivarius", "primark", "shein", "kiabi",
    "decathlon", "uniqlo", "asos", "jules", "celio", "promod", "camaïeu", "c&a", "gap", "esprit", "vero moda",
    "jack & jones", "only", "sézane", "the kooples", "zadig & voltaire", "sandro", "maje", "ba&sh",
    "stone island", "moncler", "burberry", "gucci", "louis vuitton", "dior", "chanel", "prada",
    "timberland", "dr. martens", "ugg", "superdry", "napapijri", "champion", "fred perry", "guess",
    "michael kors", "longchamp", "ellesse", "umbro", "le coq sportif", "salomon", "quechua", "disney",
    "lauren ralph lauren", "polo by ralph lauren", "tommy jeans", "levis", "barbour", "schott", "schott nyc",
    "armor lux", "petit bateau", "aigle", "k-way", "eastpak", "kickers", "clarks", "birkenstock", "veja",
    # chaînes et enseignes à bas prix : énormément d'offre, aucune marge
    "gémo", "gemo", "jennyfer", "pimkie", "okaïdi", "okaidi", "obaïdi", "sergent major", "tape à l'œil",
    "tape à l'oeil", "tao", "orchestra", "chaps", "cache cache", "bonobo", "naf naf", "etam", "undiz",
    "kaporal", "pepe jeans", "jacadi", "du pareil au même", "dpam", "vertbaudet", "cyrillus", "monoprix",
    "tex", "in extenso", "la redoute", "grain de malice", "morgan", "breal", "devred", "brice", "springfield",
    "new look", "forever 21", "lefties", "springfield", "s.oliver", "tom tailor", "benetton", "united colors of benetton",
    "ikks", "desigual", "vila", "pieces", "jdy", "object", "noisy may", "name it", "lc waikiki", "defacto",
)
STATE = {"next_at": 0, "requests": 0, "errors": 0, "last_action": None, "last_error": None, "tick": 0, "wrr": {}}

# Statuts : candidat | observation | grand_public | confidentielle | trop_bon_marche | introuvable | reference
#           | non_reference | boutique | generique | rejetee   (les quatre derniers : exclues, avec leur raison)
EXCLUES = ("non_reference", "boutique", "generique", "rejetee", "contrefacon")
RAISONS = {"non_reference": "Marque inconnue du catalogue officiel Vinted",
           "generique": "Nom générique, pas une marque",
           "rejetee": "Exclue à la main (« Ce n'est pas une bonne marque »)"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS pep_brands (
    key TEXT PRIMARY KEY,            -- nom normalisé
    name TEXT NOT NULL,
    brand_id INTEGER,                -- identifiant Vinted officiel
    market_count INTEGER DEFAULT 0,  -- annonces vues dans la collecte et l'exploration
    supply INTEGER,                  -- annonces de la marque sur Vinted
    supply_exact INTEGER DEFAULT 1,
    supply_at TEXT,
    sample_at TEXT,
    status TEXT DEFAULT 'candidat',
    first_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pep_items (
    id INTEGER PRIMARY KEY,
    brand_key TEXT NOT NULL,
    title TEXT, price REAL, favs INTEGER, url TEXT,
    first_seen TEXT NOT NULL,        -- première fois que l'outil voit l'annonce
    status TEXT DEFAULT 'active',    -- active | sold | gone | reserved
    sold_at TEXT, checked_at TEXT
);
CREATE TABLE IF NOT EXISTS pep_queries (     -- recherches par mots-clés, notées selon ce qu'elles rapportent
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,              -- base | categorie | type
    label TEXT NOT NULL,
    params TEXT NOT NULL,            -- paramètres d'URL Vinted (JSON)
    page INTEGER DEFAULT 1,
    runs INTEGER DEFAULT 0,
    brands_new INTEGER DEFAULT 0,
    last_run TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sellers (         -- vendeurs repérés chez les marques de référence et les pépites
    id INTEGER PRIMARY KEY,
    login TEXT,
    score_gout REAL DEFAULT 0,       -- part de marques de référence / pépites dans son dressing (0-1)
    last_read TEXT,                  -- dernière lecture du dressing (NULL = à lire)
    via TEXT DEFAULT '[]',           -- marques sources par lesquelles on l'a trouvé (JSON)
    n_items INTEGER DEFAULT 0,
    n_ref INTEGER DEFAULT 0,
    business INTEGER DEFAULT 0,      -- vendeur professionnel : ignoré
    malus REAL DEFAULT 0,            -- baisse après « Ce n'est pas une bonne marque »
    found_at TEXT
);
CREATE TABLE IF NOT EXISTS seller_brands (
    seller_id INTEGER NOT NULL,
    brand_key TEXT NOT NULL,
    n INTEGER DEFAULT 0,
    PRIMARY KEY (seller_id, brand_key)
);
CREATE TABLE IF NOT EXISTS pep_sources (     -- marques dont on cherche les vendeurs
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    brand_id INTEGER,
    lookup_at TEXT,
    last_run TEXT,
    page INTEGER DEFAULT 1,
    runs INTEGER DEFAULT 0,
    sellers_new INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pep_outside (
    key TEXT PRIMARY KEY, kind TEXT, sellers INTEGER, listings INTEGER, price REAL, score REAL
);
CREATE TABLE IF NOT EXISTS pep_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS idx_pep_items_brand ON pep_items(brand_key);
CREATE INDEX IF NOT EXISTS idx_pep_items_check ON pep_items(status, checked_at);
CREATE INDEX IF NOT EXISTS idx_seller_brands_brand ON seller_brands(brand_key);
"""

COLONNES = (("pep_items", "size", "TEXT"), ("pep_items", "condition", "TEXT"), ("pep_items", "shade", "TEXT"),
            ("pep_brands", "source_query", "TEXT"), ("pep_items", "catalog_id", "INTEGER"),
            ("pep_brands", "reason", "TEXT"),              # raison d'une exclusion, affichée
            ("pep_brands", "lookup_at", "TEXT"),           # vérification dans le catalogue officiel
            ("pep_brands", "favourites", "INTEGER"),       # favoris de la marque sur Vinted
            ("pep_brands", "cooc", "REAL DEFAULT 0"),      # co-occurrence pondérée par le goût des vendeurs
            ("pep_brands", "cooc_n", "INTEGER DEFAULT 0"), # vendeurs de goût distincts qui la vendent
            ("pep_brands", "sellers", "INTEGER"),          # vendeurs distincts dans l'échantillon
            ("pep_brands", "top_share", "REAL"),           # part du premier vendeur dans l'échantillon
            ("pep_brands", "verified_at", "TEXT"),         # dernière vérification par marque
            ("pep_brands", "confirmed", "INTEGER DEFAULT 0"),  # pépite classée (devient source de vendeurs)
            ("pep_brands", "user_flag", "TEXT"),           # reference | rejet (boutons de la page)
            ("pep_items", "seller_id", "INTEGER"),
            ("pep_items", "nwt", "INTEGER DEFAULT 0"),     # neuf avec étiquette
            ("pep_items", "photo", "TEXT"),
            ("pep_items", "currency", "TEXT DEFAULT 'EUR'"),
            ("pep_brands", "requested_at", "TEXT"))


def norm(name):
    return re.sub(r"\s+", " ", str(name or "").strip().lower())


def _plain(s):
    """Nom comparable : minuscules, sans accents ni ponctuation (Stüssy = stussy, A.P.C. = apc)."""
    s = unicodedata.normalize("NFKD", norm(s))
    return re.sub(r"[^a-z0-9&]+", "", "".join(c for c in s if not unicodedata.combining(c)))


def listed_at(it):
    """Date de mise en ligne (secondes) : horodatage de la photo principale, faute d'autre champ."""
    for v in (it.get("created_at_ts"), ((it.get("photo") or {}).get("high_resolution") or {}).get("timestamp")):
        try:
            if v:
                return float(v)
        except (TypeError, ValueError):
            pass
    return None


def ensure(con):
    con.executescript(SCHEMA)
    for table, col, typ in COLONNES:
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            try:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            except Exception:       # ajoutée entre-temps par un autre fil
                pass
    con.execute("CREATE INDEX IF NOT EXISTS idx_pep_brands_cooc ON pep_brands(status, cooc_n)")
    if not con.execute("SELECT 1 FROM pep_meta WHERE key='migration_v2'").fetchone():
        migrate(con, T.load_config())
    if not con.execute("SELECT 1 FROM pep_meta WHERE key='migration_v3'").fetchone():
        filtre_fraude(con, T.load_config())


def mainstream(cfg):
    extra = cfg.get("marques_grand_public")
    names = list(GRAND_PUBLIC) + (extra if isinstance(extra, list) else [])   # la config ajoute, ne remplace pas
    return {norm(n) for n in names}


def references(cfg):
    refs = cfg.get("marques_reference")
    return [str(n) for n in refs] if isinstance(refs, list) else list(T.DEFAULT_CONFIG["marques_reference"])


def _meta(con, key, default=0):
    """Valeur numérique de pep_meta. La colonne est en TEXT : « 1797287341 » revient en texte et doit être
    reconvertie (sinon « now - _meta(...) » plante à chaque tour)."""
    r = con.execute("SELECT value FROM pep_meta WHERE key=?", (key,)).fetchone()
    if not r or r[0] is None:
        return default
    try:
        x = float(r[0])
    except (TypeError, ValueError):
        return r[0]
    return int(x) if x.is_integer() else x


def _bump(con, key, n=1):
    con.execute("""INSERT INTO pep_meta (key, value) VALUES (?, ?)
                   ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+?""", (key, n, n))


# ---------------------------------------------------------------- filtres anti-bruit (sans requête)

def filtre_nom(name, cfg):
    """None si le nom peut être une marque, sinon la raison. « Atelier Noir » : générique (mot « atelier »)."""
    key = norm(name)
    white = {norm(x) for x in (cfg.get("marques_liste_blanche") or [])}
    if key in white:
        return None
    if len(_plain(key)) < 3:
        return "Nom de moins de 3 caractères"
    gens = cfg.get("marques_generiques")
    gens = gens if isinstance(gens, list) else T.DEFAULT_CONFIG["marques_generiques"]
    padded = f" {re.sub(r'[^0-9a-zà-ÿœ&]+', ' ', key).strip()} "
    for g in gens:
        g = norm(g)
        if g and f" {g} " in padded:
            return f"Nom générique (« {g} »)"
    return None


def is_nwt(condition):
    c = (condition or "").lower()
    return "neuf avec" in c or "new with tag" in c


def diversite(sample, cfg):
    """Diversité des vendeurs d'un échantillon [(seller_id, neuf_avec_etiquette)].
    Renvoie (raison d'exclusion ou None, vendeurs distincts, part du premier vendeur)."""
    sample = [(s, bool(n)) for s, n in sample if s is not None]
    if not sample:
        return "Aucun vendeur identifié dans l'échantillon", 0, None
    counts = Counter(s for s, _ in sample)
    n, top = len(sample), counts.most_common(1)[0][1] / len(sample)
    nwt = [s for s, x in sample if x]
    vmin = int(cfg.get("pepite_vendeurs_min", 15))
    pmax = float(cfg.get("pepite_part_vendeur_max", 0.25))
    if len(nwt) > 0.5 * n and len(set(nwt)) <= 3:
        return (f"{round(100 * len(nwt) / n)} % de neuf avec étiquette chez {len(set(nwt))} vendeur(s) : "
                "revendeur pro ou dropshipping"), len(counts), top
    if len(counts) < vmin:
        return f"{len(counts)} vendeurs distincts seulement (minimum {vmin})", len(counts), top
    if top > pmax:
        return f"Un seul vendeur a {round(100 * top)} % des annonces (maximum {round(100 * pmax)} %)", len(counts), top
    return None, len(counts), top


# Mots qui, collés au nom d'une marque connue, signalent une copie : « UGG premium », « Nike quality ».
MOTS_IMITATION = ("premium", "qualite", "quality", "replica", "replique", "copie", "copy", "dupe", "inspired",
                  "inspiration", "fake", "factory", "1:1", "aaa")
TITRES_SUSPECTS = re.compile(r"(?<![a-z0-9])(replica|r[ée]plique|copie|dupe|inspired|1[:/]1|aaa\+?|fake|"
                             r"haute qualit[ée]|top qualit[ée]|qualit[ée] (premium|sup[ée]rieure)|premium quality)"
                             r"(?![a-z0-9])")
_TAILLES = re.compile(r"(?<![a-z])(taille|size|tg|eu|fr|uk|us|t|xxs|xs|s|m|l|xl|xxl|xxxl|\d+[a-z]*)(?![a-z])")
# Types de produits moins prioritaires : ils noyaient les vêtements (sacs à main, bijoux, montres).
TYPES_SECONDAIRES = ("sac", "sac à main", "sac à dos", "sac banane", "bijoux", "montre", "lunettes")


def _mots(s):
    return re.sub(r"[^0-9a-zà-ÿœ&:]+", " ", norm(s)).split()


_FAMOUS = {}


def _famous(cfg):
    """Grandes marques et références, des plus longues aux plus courtes (« polo ralph lauren » avant « ralph lauren »)."""
    extra = cfg.get("marques_grand_public")
    sig = (tuple(map(str, extra)) if isinstance(extra, list) else (), tuple(references(cfg)))
    if sig not in _FAMOUS:
        names = mainstream(cfg) | {norm(n) for n in references(cfg)}
        _FAMOUS.clear()
        _FAMOUS[sig] = [b for b in sorted(names, key=len, reverse=True) if len(_plain(b)) >= 3]
    return _FAMOUS[sig]


def imitation(name, cfg, official=None):
    """Nom qui reprend une grande marque ou une marque de référence avec un mot de copie (« UGG premium »),
    ou qui la reprend sans exister dans le catalogue officiel Vinted (`official` : clés connues). None sinon."""
    key = norm(name)
    famous = _famous(cfg)
    if key in famous:
        return None
    words = " " + " ".join(_mots(key)) + " "
    hit = next((b for b in famous if f" {b} " in words), None)
    if not hit:
        return None
    rest = [w for w in words.replace(f" {hit} ", " ").split()]
    bad = next((w for w in rest if w in MOTS_IMITATION or (w.isalpha() and _plain(w) in MOTS_IMITATION)), None)
    if bad:
        return f"Nom qui imite {hit.title()} (« {bad} ») : contrefaçon probable"
    if official is not None and len(_plain(hit)) >= 4 and key not in official and not _collab(key):
        return f"Reprend le nom de {hit.title()} sans être une marque du catalogue Vinted : contrefaçon probable"
    return None


def _collab(key):
    """« MM6 Maison Margiela », « Nike x Off-White », « C9 by Champion » : lignes et collaborations, pas des copies."""
    return bool(re.search(r"(^| )(x|by|pour|for|&)( |$)", key))


def _titre_type(title):
    """Titre sans tailles ni chiffres : deux annonces clonées (même article, autre taille) donnent le même."""
    t = " ".join(_mots(title))
    return re.sub(r"\s+", " ", _TAILLES.sub(" ", t)).strip()


def suspect(sample, cfg=None, name=None, cote=None):
    """Signes de dropshipping ou de contrefaçon dans un échantillon d'annonces d'une même marque.
    sample : dicts {title, price, nwt, business?}. Renvoie la raison, ou None.
    - annonces clonées : moins de 40 % de titres différents (une fois tailles et chiffres retirés) ;
    - titres « réplique », « 1:1 », « qualité premium »… sur au moins 25 % des annonces ;
    - même prix sur au moins la moitié des annonces, avec au moins 30 % de neuf avec étiquette ;
    - plus de 40 % d'annonces de vendeurs professionnels ;
    - nom qui reprend une grande marque, vendu à moins de la moitié de sa cote (`cote` : clé → prix médian)."""
    sample = [d for d in sample if d]
    n = len(sample)
    prices = [float(d["price"]) for d in sample if d.get("price")]
    nwt_share = sum(1 for d in sample if d.get("nwt")) / n if n else 0
    if name and cote and len(prices) >= 5 and nwt_share >= 0.3 and not _collab(norm(name)):
        words = " " + " ".join(_mots(name)) + " "
        for b, ref in cote.items():
            if ref and norm(name) != b and f" {b} " in words and statistics.median(prices) < 0.5 * ref:
                return (f"Reprend le nom de {b.title()} à {statistics.median(prices):g} € en médiane, moins de la "
                        f"moitié de sa cote ({ref:g} €) : contrefaçon probable")
    if n < 10:
        return None
    titles = {_titre_type(d.get("title")) for d in sample}
    if len(titles) < 0.4 * n:
        return (f"{n} annonces pour {len(titles)} titres différents : annonces clonées "
                "(dropshipping ou contrefaçon)")
    sus = sum(1 for d in sample if TITRES_SUSPECTS.search(norm(d.get("title"))))
    if sus >= 0.25 * n:
        return f"{round(100 * sus / n)} % des titres parlent de réplique, de « 1:1 » ou de « qualité premium » : contrefaçon"
    if len(prices) >= 10:
        p, k = Counter(prices).most_common(1)[0]
        nwt = sum(1 for d in sample if d.get("nwt"))
        if k >= 0.5 * len(prices) and nwt >= 0.3 * n:
            return (f"{round(100 * k / len(prices))} % des annonces au même prix ({p:g} €), en grande partie neuves "
                    "avec étiquette : dropshipping")
    biz = [d for d in sample if d.get("business") is not None]
    if len(biz) >= 10:
        pro = sum(1 for d in biz if d["business"])
        if pro > 0.4 * len(biz):
            return f"{round(100 * pro / len(biz))} % d'annonces de vendeurs professionnels : boutique"
    return None


def _new_brand_status(key, name, cfg, big):
    if key in big:
        return "grand_public", None
    if key in {norm(n) for n in references(cfg)}:
        return "reference", None       # marque de référence : source de vendeurs, jamais candidate
    why = filtre_nom(name, cfg)
    if why:
        return "generique", why
    fake = imitation(name, cfg)
    return ("contrefacon", fake) if fake else ("candidat", None)


_COTE = {"at": 0, "val": {}}


def cote_marques(con, cfg, ttl=3600):
    """Prix médian vendu des grandes marques dans la collecte (au moins 5 ventes). Mis en cache une heure."""
    if time.time() - _COTE["at"] < ttl:
        return _COTE["val"]
    big, prices = mainstream(cfg), {}
    try:
        for b, p in con.execute("""SELECT LOWER(TRIM(brand)), MAX(price) FROM items WHERE status='sold' AND price > 0
                                   GROUP BY id"""):
            k = norm(b)
            if k in big:
                prices.setdefault(k, []).append(p)
    except Exception:
        pass
    _COTE["val"] = {k: statistics.median(v) for k, v in prices.items() if len(v) >= 5}
    _COTE["at"] = time.time()
    return _COTE["val"]


def filtre_fraude(con, cfg):
    """Repasse les marques dans les filtres contrefaçon / dropshipping (sans requête Vinted), avec les annonces
    déjà connues : collecte, exploration et échantillons suivis. Ne touche ni aux grandes marques, ni aux
    références, ni aux marques marquées à la main."""
    cote = cote_marques(con, cfg, ttl=0)
    samples = {}
    try:
        for b, t, p, c in con.execute("""SELECT brand, MAX(title), MAX(price), MAX(condition) FROM items
                                         WHERE brand IS NOT NULL GROUP BY id"""):
            samples.setdefault(norm(b), []).append({"title": t, "price": p, "nwt": is_nwt(c)})
    except Exception:
        pass
    for k, t, p, nwt in con.execute("SELECT brand_key, title, price, nwt FROM pep_items"):
        samples.setdefault(k, []).append({"title": t, "price": p, "nwt": bool(nwt)})
    n = 0
    for r in con.execute("""SELECT key, name FROM pep_brands WHERE status NOT IN ('grand_public','reference','rejetee',
                            'contrefacon') AND user_flag IS NULL""").fetchall():
        why = imitation(r["name"], cfg) or suspect(samples.get(r["key"], []), cfg, r["name"], cote)
        if why:
            con.execute("UPDATE pep_brands SET status='contrefacon', reason=? WHERE key=?", (why, r["key"]))
            n += 1
    con.execute("INSERT OR REPLACE INTO pep_meta (key, value) VALUES ('migration_v3', ?)", (T.iso(T.now()),))
    con.commit()
    return n


# ---------------------------------------------------------------- migration (une fois)

def migrate(con, cfg):
    """Repasse toutes les marques existantes dans les nouveaux filtres (sans requête Vinted).
    - nom générique ou trop court → generique ;
    - identifiant officiel trouvé dans le catalogue local (ref_labels) par le nom ;
    - échantillon de la collecte assez grand et un seul vendeur dominant → boutique ;
    - marques en observation sans identité officielle → re-candidates (vérifiées avant toute mesure)."""
    big = mainstream(cfg)
    catalog = {}
    for vid, name in con.execute("SELECT vid, name FROM ref_labels WHERE kind='brand'"):
        if str(vid).isdigit():
            catalog.setdefault(norm(name), int(vid))
    # échantillon vendeurs dans la collecte : une annonce comptée une fois
    sample = {}
    try:
        for r in con.execute("""SELECT LOWER(TRIM(brand)) k, seller_id, MAX(condition) c FROM items
                                WHERE brand IS NOT NULL AND seller_id IS NOT NULL GROUP BY id"""):
            sample.setdefault(norm(r[0]), []).append((r[1], is_nwt(r[2])))
    except Exception:
        pass
    vmin = int(cfg.get("pepite_vendeurs_min", 15))
    refs = {norm(n) for n in references(cfg)}
    rows = con.execute("SELECT key, name, status, brand_id FROM pep_brands").fetchall()
    for r in rows:
        key, status, reason = r["key"], r["status"], None
        bid = r["brand_id"] or catalog.get(key)
        if status == "grand_public" or key in big:
            status = "grand_public"
        elif key in refs:
            status = "reference"
        elif filtre_nom(r["name"], cfg):
            status, reason = "generique", filtre_nom(r["name"], cfg)
        elif len(sample.get(key, ())) >= vmin and diversite(sample[key], cfg)[0]:
            status, reason = "boutique", diversite(sample[key], cfg)[0] + " (collecte)"
        elif status == "observation" and not bid:
            status = "candidat"
        con.execute("UPDATE pep_brands SET status=?, reason=?, brand_id=? WHERE key=?", (status, reason, bid, key))
    if int(cfg.get("pepite_resolues_min", 25)) < 25:
        T.save_config({"pepite_resolues_min": 25})
    con.execute("INSERT OR REPLACE INTO pep_meta (key, value) VALUES ('migration_v2', ?)", (T.iso(T.now()),))
    con.commit()


# ---------------------------------------------------------------- 1. repérer les marques (sans requête)

def sync_brands(con, cfg):
    """Marques vues dans la collecte et l'exploration → candidates. Aucune requête Vinted."""
    ensure(con)
    rows = con.execute("""SELECT brand, MAX(brand_id) AS bid, COUNT(DISTINCT id) AS n FROM items
                          WHERE brand IS NOT NULL AND TRIM(brand) != '' AND LOWER(brand) != 'sans marque'
                          GROUP BY LOWER(TRIM(brand))""").fetchall()
    big = mainstream(cfg)
    stamp = T.iso(T.now())
    for r in rows:
        key = norm(r["brand"])
        if not key:
            continue
        status, reason = _new_brand_status(key, r["brand"], cfg, big)
        con.execute("""INSERT INTO pep_brands (key, name, brand_id, market_count, status, reason, first_seen)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(key) DO UPDATE SET market_count=excluded.market_count,
                       brand_id=COALESCE(pep_brands.brand_id, excluded.brand_id)""",
                    (key, r["brand"].strip(), r["bid"], r["n"], status, reason, stamp))
    if big:
        con.execute(f"UPDATE pep_brands SET status='grand_public' WHERE key IN ({','.join('?' * len(big))})", tuple(big))
    con.commit()


def add_brand(con, name, cfg, big, source, stamp):
    """Ajoute une marque vue (dressing, recherche) si elle est nouvelle. Renvoie True si nouvelle."""
    key = norm(name)
    if not key or key == "sans marque":
        return False
    status, reason = _new_brand_status(key, name, cfg, big)
    cur = con.execute("""INSERT OR IGNORE INTO pep_brands (key, name, market_count, status, reason, first_seen,
                         source_query) VALUES (?,?,1,?,?,?,?)""", (key, str(name).strip(), status, reason, stamp, source))
    return cur.rowcount == 1


# ---------------------------------------------------------------- 2. identité officielle (une requête)

def _http(r):
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}", T.retry_after(r))


def lookup(con, v, name, loose=False):
    """Cherche la marque dans le catalogue officiel Vinted. Renvoie {id, title, item_count, favourite_count}
    ou None. Toute marque trouvée entre dans ref_labels (le catalogue local se complète au fil de l'eau)."""
    r = v.brands(name)
    STATE["requests"] += 1
    _http(r)
    found = [b for b in (r.json() or {}).get("brands") or [] if isinstance(b, dict) and b.get("id")]
    want = _plain(name)
    hit = next((b for b in found if _plain(b.get("title")) == want), None)
    if hit is None and loose:      # marques de référence : « Arc'teryx Veilance » → la plus proche
        hit = next((b for b in found if want.startswith(_plain(b.get("title"))) or _plain(b.get("title")).startswith(want)),
                   None)
    if hit is not None and hit.get("is_visible_in_listings") is False:
        hit = None
    for b in found:
        con.execute("""INSERT INTO ref_labels (kind, vid, name, n) VALUES ('brand', ?, ?, 0)
                       ON CONFLICT(kind, vid) DO NOTHING""", (str(int(b["id"])), b.get("title") or name))
    return hit


def identify(con, cfg, v, row):
    """Vérifie l'identité officielle d'une candidate : brand_id, offre exacte, favoris."""
    hit = lookup(con, v, row["name"])
    stamp = T.iso(T.now())
    if hit is None:
        con.execute("UPDATE pep_brands SET status='non_reference', reason=?, lookup_at=? WHERE key=?",
                    (RAISONS["non_reference"], stamp, row["key"]))
        con.commit()
        return {"action": "identite", "brand": row["name"], "status": "non_reference"}
    supply = int(hit.get("item_count") or 0)
    status = row["status"]
    if supply > int(cfg.get("pepite_offre_max", 15000)):
        status = "grand_public"
    elif supply < int(cfg.get("pepite_offre_min", 300)):
        status = "confidentielle"     # trop peu d'annonces pour acheter régulièrement ; re-vérifiée plus tard
    elif status == "confidentielle":
        status = "candidat"
    con.execute("""UPDATE pep_brands SET brand_id=?, supply=?, supply_exact=1, supply_at=?, favourites=?, lookup_at=?,
                   status=?, reason=NULL WHERE key=?""",
                (int(hit["id"]), supply, stamp, hit.get("favourite_count"), stamp, status, row["key"]))
    con.commit()
    return {"action": "identite", "brand": row["name"], "status": status, "supply": supply}


# ---------------------------------------------------------------- 3. mesurer et échantillonner

def brand_params(brand_id, page=1, **extra):
    _, p = T.url_to_params(f"https://{DOMAIN}/catalog?brand_ids[]={int(brand_id)}")
    return dict(p, order="newest_first", per_page=96, page=page, **extra)


def prix_min(cfg):
    return float(cfg.get("opportunite_prix_min", 25))


def cheap(cfg, prices, min_n=5):
    """Prix affichés trop bas pour revendre avec bénéfice (médiane sous le seuil, sur assez d'annonces)."""
    prices = [p for p in prices if p is not None]
    return len(prices) >= min_n and statistics.median(prices) < prix_min(cfg)


def _parse(items, v):
    out = []
    for it in items:
        if it.get("promoted"):
            continue
        try:
            d = T.parse_item(it, v.base)
        except (KeyError, TypeError, ValueError):
            continue
        d["business"] = bool((it.get("user") or {}).get("business") or it.get("is_business_user"))
        d["nwt"] = is_nwt(d.get("condition"))
        out.append(d)
    return out


def _track(con, key, d, stamp):
    cur = con.execute("""INSERT OR IGNORE INTO pep_items (id, brand_key, title, price, favs, url, first_seen, catalog_id,
                         seller_id, nwt, photo, currency, size, condition, shade) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (d["id"], key, d["title"], d["price"], d["favs"], d["url"], stamp, d.get("catalog_id"),
                       d.get("seller_id"), 1 if d.get("nwt") else 0, d.get("photo"), d.get("currency") or "EUR",
                       d.get("size"), d.get("condition"), d.get("shade")))
    if not cur.rowcount and d.get("favs") is not None:
        con.execute("UPDATE pep_items SET favs=? WHERE id=?", (d["favs"], d["id"]))
    return cur.rowcount


def measure(con, cfg, v, row):
    """Une requête. Sans identité vérifiée : recherche dans le catalogue officiel. Sinon : échantillon des
    annonces les plus récentes de la marque (brand_ids), filtres de diversité et de prix, puis suivi."""
    if not row["brand_id"] or not row["lookup_at"] or row["status"] == "confidentielle":
        return identify(con, cfg, v, row)
    r = v.search(brand_params(row["brand_id"]))
    STATE["requests"] += 1
    _http(r)
    js = r.json() or {}
    parsed = _parse(js.get("items") or [], v)
    stamp = T.iso(T.now())
    why, n_sellers, top = diversite([(d["seller_id"], d["nwt"]) for d in parsed], cfg)
    fake = suspect(parsed, cfg, row["name"], cote_marques(con, cfg)) if parsed else None
    status, reason = row["status"], None
    if not parsed:
        status = "introuvable"
    elif why:
        status, reason = "boutique", why
    elif fake:
        status, reason = "contrefacon", fake
    elif cheap(cfg, [d["price"] for d in parsed]):
        status = "trop_bon_marche"   # même vendue vite, pas de bénéfice possible
    elif status in ("candidat", "observation", "trop_bon_marche"):
        status = "observation"
    con.execute("""UPDATE pep_brands SET sample_at=?, status=?, reason=?, sellers=?, top_share=? WHERE key=?""",
                (stamp, status, reason, n_sellers, top, row["key"]))
    added = 0
    if status == "observation":
        for d in parsed:
            added += _track(con, row["key"], d, stamp)
        derive_queries(con, row["key"])
    con.commit()
    return {"action": "mesure", "brand": row["name"], "supply": row["supply"], "status": status, "added": added,
            "reason": reason}


def request_analysis(con, key):
    """L'analyse manuelle utilise les tours de mesure existants et les mêmes contrôles de marque."""
    ensure(con)
    changed = con.execute("""UPDATE pep_brands SET requested_at=COALESCE(requested_at,?)
                             WHERE key=? AND status='candidat'""", (T.iso(T.now()), key))
    con.commit()
    return bool(changed.rowcount)


def next_brand(con, cfg):
    """Marque à traiter : candidates au plus fort score de co-occurrence d'abord (≥ pepite_cooc_min vendeurs),
    puis échantillons anciens, puis marques confidentielles ou trop bon marché à re-mesurer."""
    # La demande reste prioritaire entre l’identification de la marque et la mesure.
    row = con.execute("""SELECT * FROM pep_brands WHERE status='candidat' AND requested_at IS NOT NULL
                         ORDER BY requested_at, key LIMIT 1""").fetchone()
    if row:
        return row
    # Un tour de mesure sur trois est ouvert aux pistes de l'exploration publique.
    # Finir d'abord les identifications réussies. Les contrôles de measure restent obligatoires.
    external = con.execute("""SELECT b.* FROM pep_brands b JOIN pep_outside p ON p.key=b.key
                            WHERE b.status='candidat'
                            ORDER BY b.lookup_at IS NOT NULL DESC, p.score DESC, b.key LIMIT 1""").fetchone()
    if external and (external["lookup_at"] or _meta(con, "measure_turns") % 3 == 0):
        return external
    row = con.execute("""SELECT * FROM pep_brands WHERE status='candidat' AND cooc_n >= ?
                         ORDER BY cooc DESC, cooc_n DESC, market_count DESC LIMIT 1""",
                      (int(cfg.get("pepite_cooc_min", 3)),)).fetchone()
    if row:
        return row
    due = T.iso(T.now() - timedelta(hours=float(cfg.get("pepite_rafraichir_heures", 12))))
    row = con.execute("""SELECT * FROM pep_brands WHERE status='observation' AND COALESCE(sample_at,'') <= ?
                         ORDER BY COALESCE(sample_at,'') LIMIT 1""", (due,)).fetchone()
    if row:
        return row
    if external:
        return external
    later = T.iso(T.now() - timedelta(days=float(cfg.get("pepite_remesure_jours", 14))))
    return con.execute("""SELECT * FROM pep_brands WHERE status IN ('confidentielle','trop_bon_marche')
                          AND cooc_n >= ? AND COALESCE(supply_at,'') <= ? ORDER BY COALESCE(supply_at,'') LIMIT 1""",
                       (int(cfg.get("pepite_cooc_min", 3)), later)).fetchone()


# ---------------------------------------------------------------- 4. vérifier les ventes

def check_items(con, cfg, v, limit):
    """Méthode de secours : ouvre la page des annonces suivies une par une (vendue, retirée, en vente)."""
    due = T.iso(T.now() - timedelta(hours=float(cfg.get("pepite_verif_heures", 8))))
    rows = con.execute("""SELECT id FROM pep_items WHERE status IN ('active','reserved')
                          AND first_seen <= ? AND COALESCE(checked_at,'') <= ?
                          ORDER BY COALESCE(checked_at,''), first_seen LIMIT ?""", (due, due, limit)).fetchall()
    out = {}
    for row in rows:
        st = _check(con, v, row["id"])
        if st:
            out[st] = out.get(st, 0) + 1
    if rows:
        _bump(con, "verif_individuelles", len(rows))
        con.commit()
    return {"action": "verification", "checked": sum(out.values()), "result": out} if rows else None


def _check(con, v, item_id):
    st = T.check_one(v, item_id, con)
    STATE["requests"] += 1
    if v.last_status == 429:
        raise RuntimeError("HTTP 429", None)
    stamp = T.iso(T.now())
    if st is None:
        con.execute("UPDATE pep_items SET checked_at=? WHERE id=?", (stamp, item_id))
    elif st == "sold":
        con.execute("UPDATE pep_items SET status='sold', sold_at=?, checked_at=? WHERE id=? AND status!='sold'",
                    (stamp, stamp, item_id))
    else:
        con.execute("UPDATE pep_items SET status=?, checked_at=? WHERE id=?", (st, stamp, item_id))
    con.commit()
    return st


def classify_presence(tracked, present, floor):
    """Vérification par marque. tracked : ids suivis en vente ; present : ids des pages 1-2 ; floor : id de la
    dernière annonce de la page 2 (0 si la liste est complète). Renvoie (présentes, disparues, hors fenêtre).
    Les ids Vinted croissent avec la date : une annonce plus récente que `floor` absente de la liste a disparu."""
    present = set(present)
    here = [i for i in tracked if i in present]
    gone = [i for i in tracked if i not in present and i > floor]
    old = [i for i in tracked if i not in present and i <= floor]
    return here, gone, old


def verify_brand(con, cfg, v):
    """Une marque suivie : recherche brand_ids, pages 1-2. Présente = en vente (aucune requête de plus).
    Seules les annonces disparues et plus récentes que la dernière de la page 2 ouvrent leur page."""
    due = T.iso(T.now() - timedelta(hours=float(cfg.get("pepite_verif_heures", 8))))
    row = con.execute("""SELECT b.* FROM pep_brands b WHERE b.status='observation' AND b.brand_id IS NOT NULL
                         AND COALESCE(b.verified_at,'') <= ? AND EXISTS (SELECT 1 FROM pep_items i
                         WHERE i.brand_key=b.key AND i.status IN ('active','reserved'))
                         ORDER BY COALESCE(b.verified_at,'') LIMIT 1""", (due,)).fetchone()
    if row is None:
        return None
    present, floor, pages, new = set(), 0, 0, []
    for page in (1, 2):
        r = v.search(brand_params(row["brand_id"], page=page))
        STATE["requests"] += 1
        pages += 1
        _http(r)
        items = (r.json() or {}).get("items") or []
        parsed = _parse(items, v)
        present |= {d["id"] for d in parsed}
        new += parsed
        if len(items) < 96:
            floor = 0             # liste complète : toute absente a disparu
            break
        floor = min(d["id"] for d in parsed) if parsed else 0
    stamp = T.iso(T.now())
    tracked = [r_["id"] for r_ in con.execute("""SELECT id FROM pep_items WHERE brand_key=? AND status IN
                                                ('active','reserved')""", (row["key"],))]
    here, gone, _old = classify_presence(tracked, present, floor)
    con.executemany("UPDATE pep_items SET status='active', checked_at=? WHERE id=?", [(stamp, i) for i in here])
    cap = max(1, int(cfg.get("pepite_verifs_par_tour", 3)) * 4)
    out = Counter()
    for i in gone[:cap]:
        out[_check(con, v, i) or "?"] += 1
    added = sum(_track(con, row["key"], d, stamp) for d in new)       # l'échantillon grandit gratuitement
    con.execute("UPDATE pep_brands SET verified_at=? WHERE key=?", (stamp, row["key"]))
    _bump(con, "verif_pages", pages)
    _bump(con, "verif_sans_requete", len(here))
    _bump(con, "verif_individuelles", len(gone[:cap]))
    con.commit()
    return {"action": "verification_marque", "brand": row["name"], "pages": pages, "present": len(here),
            "checked": len(gone[:cap]), "result": dict(out), "added": added, "saved": len(here) - pages}


# ---------------------------------------------------------------- 5. vendeurs et dressings

def sources(con, cfg):
    """Marques de référence + pépites confirmées (+ celles ajoutées aux références depuis la page)."""
    out = {norm(n): n for n in references(cfg)}
    for r in con.execute("SELECT key, name FROM pep_brands WHERE confirmed=1 OR user_flag='reference'"):
        out.setdefault(r["key"], r["name"])
    for key, name in out.items():
        known = con.execute("SELECT brand_id FROM pep_brands WHERE key=? AND lookup_at IS NOT NULL", (key,)).fetchone()
        con.execute("INSERT OR IGNORE INTO pep_sources (key, name, brand_id) VALUES (?,?,?)",
                    (key, name, known[0] if known else None))
    return out


def harvest_sellers(con, cfg, v):
    """Action « vendeurs » : annonces récentes d'une marque source (≥ prix minimum) → leurs vendeurs."""
    keys = sources(con, cfg)
    pause = T.iso(T.now() - timedelta(hours=float(cfg.get("pepite_source_pause_h", 12))))
    rows = [r for r in con.execute("""SELECT * FROM pep_sources WHERE COALESCE(last_run,'') <= ?
                                      ORDER BY COALESCE(last_run,''), runs""", (pause,)) if r["key"] in keys]
    if not rows:
        return None
    src = rows[0]
    stamp = T.iso(T.now())
    if not src["brand_id"]:
        hit = lookup(con, v, src["name"], loose=True)
        con.execute("UPDATE pep_sources SET brand_id=?, lookup_at=?, last_run=? WHERE key=?",
                    (int(hit["id"]) if hit else None, stamp, None if hit else stamp, src["key"]))
        con.commit()
        return {"action": "identite_source", "brand": src["name"], "found": hit is not None}
    page = int(src["page"] or 1)
    r = v.search(brand_params(src["brand_id"], page=page, price_from=int(cfg.get("pepite_prix_recherche_min", 40))))
    STATE["requests"] += 1
    _http(r)
    items = (r.json() or {}).get("items") or []
    new = 0
    for d in _parse(items, v):
        if not d.get("seller_id") or d["business"]:
            continue
        cur = con.execute("INSERT OR IGNORE INTO sellers (id, login, via, found_at) VALUES (?,?,?,?)",
                          (d["seller_id"], d.get("seller_login"), json.dumps([src["name"]], ensure_ascii=False), stamp))
        if cur.rowcount:
            new += 1
        else:
            via = json.loads(con.execute("SELECT via FROM sellers WHERE id=?", (d["seller_id"],)).fetchone()[0] or "[]")
            if src["name"] not in via:
                con.execute("UPDATE sellers SET via=? WHERE id=?",
                            (json.dumps(via + [src["name"]], ensure_ascii=False), d["seller_id"]))
    nxt = 1 if (page >= 3 or len(items) < 90) else page + 1
    con.execute("""UPDATE pep_sources SET last_run=?, page=?, runs=runs+1, sellers_new=sellers_new+? WHERE key=?""",
                (stamp, nxt, new, src["key"]))
    con.commit()
    return {"action": "vendeurs", "brand": src["name"], "page": page, "new": new}


def read_wardrobe(con, cfg, v):
    """Action « dressing » : lit le dressing d'un vendeur repéré et compte les marques qu'il vend."""
    again = T.iso(T.now() - timedelta(days=float(cfg.get("pepite_relire_dressing_jours", 30))))
    s = con.execute("""SELECT * FROM sellers WHERE business=0 AND (last_read IS NULL OR (last_read <= ? AND score_gout > 0))
                       ORDER BY last_read IS NOT NULL, COALESCE(last_read,''), found_at LIMIT 1""", (again,)).fetchone()
    if s is None:
        return None
    r = v.wardrobe(s["id"])
    STATE["requests"] += 1
    stamp = T.iso(T.now())
    if r.status_code in (404, 410):
        con.execute("UPDATE sellers SET last_read=?, n_items=0 WHERE id=?", (stamp, s["id"]))
        con.commit()
        return {"action": "dressing", "seller": s["login"], "brands": 0, "new": 0}
    _http(r)
    items = (r.json() or {}).get("items") or []
    counts, names, business = Counter(), {}, False
    for it in items:
        brand = it.get("brand") if isinstance(it.get("brand"), str) else (it.get("brand_title") or
                                                                          (it.get("item_box") or {}).get("first_line"))
        business = business or bool(it.get("is_business_user") or (it.get("user") or {}).get("business"))
        key = norm(brand)
        if key and key != "sans marque":
            counts[key] += 1
            names.setdefault(key, str(brand).strip())
    big = mainstream(cfg)
    new = sum(add_brand(con, names[k], cfg, big, "vendeurs", stamp) for k in counts)
    con.execute("DELETE FROM seller_brands WHERE seller_id=?", (s["id"],))
    con.executemany("INSERT INTO seller_brands (seller_id, brand_key, n) VALUES (?,?,?)",
                    [(s["id"], k, n) for k, n in counts.items()])
    con.execute("UPDATE sellers SET last_read=?, business=? WHERE id=?", (stamp, 1 if business else 0, s["id"]))
    refresh_taste(con, cfg)
    con.commit()
    return {"action": "dressing", "seller": s["login"], "brands": len(counts), "new": new}


def taste_keys(con, cfg):
    keys = {norm(n) for n in references(cfg)}
    keys |= {r[0] for r in con.execute("SELECT key FROM pep_brands WHERE confirmed=1 OR user_flag='reference'")}
    return keys


def seller_score(n_ref, n_items, malus=0.0):
    """Goût d'un vendeur : part de marques de référence / pépites dans son dressing, prudente sur les petits
    dressings (+3 au dénominateur), diminuée par les marques refusées qu'il a fait remonter."""
    if not n_items:
        return 0.0
    return max(0.0, n_ref / (n_items + 3) * (1 - min(1.0, malus or 0)))


def cooccurrence(pairs, scores, exclude=()):
    """pairs : [(seller_id, brand_key)] ; scores : {seller_id: goût}. Renvoie {brand: (somme pondérée, n vendeurs)}.
    Seuls les vendeurs au goût > 0 comptent ; une marque de référence n'est pas une candidate."""
    out = {}
    for sid, key in set(pairs):
        w = scores.get(sid, 0)
        if w <= 0 or key in exclude:
            continue
        s, n = out.get(key, (0.0, 0))
        out[key] = (s + w, n + 1)
    return out


def refresh_taste(con, cfg):
    """Recalcule le goût de chaque vendeur puis la co-occurrence de chaque marque."""
    refs = taste_keys(con, cfg)
    totals = {}
    for sid, key, n in con.execute("SELECT seller_id, brand_key, n FROM seller_brands"):
        t = totals.setdefault(sid, [0, 0])
        t[0] += n
        if key in refs:
            t[1] += n
    scores = {}
    for s in con.execute("SELECT id, business, malus FROM sellers"):
        n_items, n_ref = totals.get(s["id"], (0, 0))
        scores[s["id"]] = 0.0 if s["business"] else seller_score(n_ref, n_items, s["malus"])
        con.execute("UPDATE sellers SET score_gout=?, n_items=?, n_ref=? WHERE id=?",
                    (scores[s["id"]], n_items, n_ref, s["id"]))
    co = cooccurrence(con.execute("SELECT seller_id, brand_key FROM seller_brands").fetchall(), scores, refs)
    con.execute("UPDATE pep_brands SET cooc=0, cooc_n=0 WHERE cooc_n > 0 OR cooc > 0")
    con.executemany("UPDATE pep_brands SET cooc=?, cooc_n=? WHERE key=?",
                    [(round(s, 4), n, k) for k, (s, n) in co.items()])


def via(con, key, limit=3):
    """Marques sources des vendeurs de goût qui vendent cette marque (« trouvée via… »)."""
    c = Counter()
    for (v_,) in con.execute("""SELECT s.via FROM seller_brands sb JOIN sellers s ON s.id=sb.seller_id
                                WHERE sb.brand_key=? AND s.score_gout > 0""", (key,)):
        for name in json.loads(v_ or "[]"):
            c[name] += 1
    return [n for n, _ in c.most_common(limit)]


# ---------------------------------------------------------------- 6. mots-clés (10 % des tours)

BASE_QUERIES = (
    "veste cuir horsehide", "manteau laine vierge", "trench gabardine",
    "pull cachemire made in scotland", "cardigan mohair", "veste selvedge",
    "manteau peau lainée", "veste laine made in england", "chaussures cousu goodyear",
    # tous les types de vêtements et accessoires
    "manteau", "doudoune", "veste", "blouson", "parka", "trench", "gilet", "pull", "cardigan", "sweat", "hoodie",
    "chemise", "surchemise", "polo", "t-shirt", "jean", "pantalon", "cargo", "short", "jogging", "robe", "jupe",
    "combinaison", "blazer", "sac", "sac à dos", "casquette", "bonnet", "écharpe", "ceinture", "lunettes", "bijoux",
    "montre", "baskets", "bottes", "boots", "mocassins", "derbies",
    # styles où sortent les marques pointues
    "streetwear", "skate", "techwear", "gorpcore", "outdoor", "workwear", "vintage", "archive", "y2k", "minimaliste",
    "made in italy", "made in france", "made in japan", "japonais", "scandinave", "créateur", "upcycling",
    "marque indépendante", "petite marque", "édition limitée")


def _qkey(kind, params):
    return kind + ":" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))


def add_query(con, kind, label, params):
    ensure(con)
    con.execute("""INSERT OR IGNORE INTO pep_queries (key, kind, label, params, created_at) VALUES (?,?,?,?,?)""",
                (_qkey(kind, params), kind, label, json.dumps(params, ensure_ascii=False), T.iso(T.now())))


def seed_queries(con):
    ensure(con)
    for q in BASE_QUERIES:
        add_query(con, "base", q, {"search_text": q})


def derive_queries(con, brand_key):
    """Une marque prometteuse → ses catégories Vinted deviennent des recherches."""
    labels = {}
    try:
        labels = {r[0]: r[1] for r in con.execute("SELECT vid, name FROM ref_labels WHERE kind='catalog'")}
    except Exception:
        pass
    for r in con.execute("""SELECT catalog_id, COUNT(*) n FROM pep_items WHERE brand_key=? AND catalog_id IS NOT NULL
                            GROUP BY catalog_id ORDER BY n DESC LIMIT 2""", (brand_key,)):
        cid = int(r["catalog_id"])
        add_query(con, "categorie", f"catégorie {labels.get(str(cid), '#' + str(cid))}", {"catalog[]": str(cid)})


def query_value(con, q, total_runs, cfg):
    """Note d'une recherche (UCB) : ce qu'elle a rapporté par passage + bonus aux recherches peu essayées."""
    obs = con.execute("SELECT COUNT(*) FROM pep_brands WHERE source_query=? AND status='observation'",
                      (q["key"],)).fetchone()[0]
    reward = 0.2 * q["brands_new"] + obs + 3 * len(_RANKED_SOURCES.get(q["key"], ()))
    runs = q["runs"] or 0
    mean = reward / runs if runs else 0
    explore = float(cfg.get("pepite_exploration", 1.0)) * math.sqrt(math.log(total_runs + 2) / (runs + 1))
    # sacs, bijoux, montres : recherchés moins souvent, pour laisser la place aux vêtements
    weight = 0.35 if norm(q["label"]) in TYPES_SECONDAIRES else 1.0
    return weight * (mean + explore)


_RANKED_SOURCES = {}   # recherche -> marques classées pépites (mis à jour par ranking())


def pick_query(con, cfg):
    seed_queries(con)
    cooldown = T.iso(T.now() - timedelta(hours=float(cfg.get("pepite_requete_pause_h", 3))))
    rows = con.execute("SELECT * FROM pep_queries WHERE COALESCE(last_run,'') <= ?", (cooldown,)).fetchall()
    if not rows:
        return None
    total = con.execute("SELECT COALESCE(SUM(runs),0) FROM pep_queries").fetchone()[0]
    rng = random.Random()
    return max(rows, key=lambda q: (round(query_value(con, q, total, cfg), 9), -(q["runs"] or 0), rng.random()))


def discover(con, cfg, v):
    """Une page d'une recherche par mots-clés (prix ≥ pepite_prix_recherche_min, plus récentes d'abord)."""
    q = pick_query(con, cfg)
    if q is None:
        return None
    params = json.loads(q["params"])
    page = int(q["page"] or 1)
    _, api = T.url_to_params(f"https://{DOMAIN}/catalog?" + urlencode(params))
    r = v.search(dict(api, per_page=96, page=page, order="newest_first",
                      price_from=int(cfg.get("pepite_prix_recherche_min", 40))))
    STATE["requests"] += 1
    _http(r)
    items = [it for it in (r.json() or {}).get("items") or [] if not it.get("promoted")]
    big = mainstream(cfg)
    stamp = T.iso(T.now())
    new_brands = []
    for d in _parse(items, v):
        key = norm(d["brand"])
        if not key or key == "sans marque" or key in big:
            continue
        if add_brand(con, d["brand"], cfg, big, q["key"], stamp):
            new_brands.append(d["brand"].strip())
        else:
            con.execute("UPDATE pep_brands SET market_count=market_count+1, brand_id=COALESCE(brand_id, ?) WHERE key=?",
                        (d.get("brand_id"), key))
    max_pages = int(cfg.get("pepite_pages_max", 5))
    nxt = 1 if (page >= max_pages or len(items) < 90) else page + 1
    con.execute("""UPDATE pep_queries SET runs=runs+1, brands_new=brands_new+?, last_run=?, page=? WHERE key=?""",
                (len(new_brands), stamp, nxt, q["key"]))
    con.commit()
    return {"action": "decouverte", "query": q["label"], "page": page, "new": len(new_brands),
            "brands": new_brands[:5]}


# ---------------------------------------------------------------- 7. rotation

_clients = {}


def client(cfg, factory=None):
    v = _clients.get(DOMAIN)
    if v is None:
        v = (factory or T.Vinted)(DOMAIN, cfg)
        v.inline_retry = False            # l'attente est gérée ici (cooldown), sans bloquer
        _clients[DOMAIN] = v
    return v


ACTIONS = ("verification", "dressing", "mesure", "mots_cles")


def rotation(cfg):
    w = cfg.get("pepite_rotation")
    w = w if isinstance(w, dict) else T.DEFAULT_CONFIG["pepite_rotation"]
    out = {}
    for a in ACTIONS:
        try:
            out[a] = max(0.0, float(w.get(a, 0)))
        except (TypeError, ValueError):
            out[a] = 0.0
    return out if sum(out.values()) > 0 else dict(T.DEFAULT_CONFIG["pepite_rotation"])


def next_action(cfg, state=None):
    """Tourniquet pondéré lissé : sur 20 tours avec 35/30/25/10 → 7 vérifications, 6 dressings, 5 mesures,
    2 recherches par mots-clés, bien réparties (pas de rafales)."""
    state = STATE["wrr"] if state is None else state
    w = rotation(cfg)
    total = sum(w.values())
    for a, x in w.items():
        state[a] = state.get(a, 0) + x
    best = max(ACTIONS, key=lambda a: (state.get(a, 0), w[a]))
    state[best] -= total
    return best


def run_once(con, cfg, factory=None, force=False):
    """Une action par tour, choisie par la rotation pondérée. Si elle n'a rien à faire, on prend la suivante."""
    ensure(con)
    now = time.time()
    if not force and now < STATE["next_at"]:
        return {"ran": False, "reason": "pause"}
    pause = float(cfg.get("pepite_pause_s", 45))
    STATE["tick"] += 1
    # La liste complète est lourde à agréger. Les vérifications de ventes gardent la priorité.
    if force or now - _meta(con, "market_sync") >= 900:
        sync_brands(con, cfg)
        con.execute("INSERT OR REPLACE INTO pep_meta VALUES('market_sync', ?)", (int(now),))
        con.commit()
    v = client(cfg, factory)
    limit = int(cfg.get("pepite_verifs_par_tour", 3))
    flip = STATE["tick"] % 2

    def verification():
        # Par marque d'abord ; une fois sur deux, les annonces hors fenêtre (ou sans identifiant) une par une.
        first, second = ((lambda: verify_brand(con, cfg, v)), (lambda: check_items(con, cfg, v, limit)))
        if flip:
            first, second = second, first
        return first() or second()

    def dressing():
        pending = con.execute("SELECT COUNT(*) FROM sellers WHERE business=0 AND last_read IS NULL").fetchone()[0]
        if pending < 20:
            return harvest_sellers(con, cfg, v) or read_wardrobe(con, cfg, v)
        return read_wardrobe(con, cfg, v) or harvest_sellers(con, cfg, v)

    def mesure():
        row = next_brand(con, cfg)
        if row is None:
            return None
        result = measure(con, cfg, v, row)
        _bump(con, "measure_turns")
        con.commit()
        return result

    funcs = {"verification": verification, "dressing": dressing, "mesure": mesure,
             "mots_cles": lambda: discover(con, cfg, v)}
    try:
        first = next_action(cfg)
        order = [first] + sorted((a for a in ACTIONS if a != first), key=lambda a: -rotation(cfg)[a])
        res = None
        for a in order:
            if a == "mots_cles" and a != first:
                continue        # les mots-clés ne remplacent jamais une autre action : 10 % au plus
            res = funcs[a]()
            if res is not None:
                break
        STATE.update(next_at=time.time() + pause, last_action=res, last_error=None, last_at=time.time())
        return {"ran": res is not None, **(res or {"reason": "rien à faire"})}
    except Exception as e:
        STATE["errors"] += 1
        wait = e.args[1] if len(e.args) > 1 and e.args[1] else 0
        STATE.update(next_at=time.time() + max(pause, 120, min(wait or 0, 900)), last_error=str(e.args[0])[:120])
        if not str(e.args[0]).startswith("HTTP"):
            _clients.pop(DOMAIN, None)    # erreur réseau : nouvelle session au prochain tour
        return {"ran": True, "error": str(e.args[0])}


# ---------------------------------------------------------------- 8. classer

def _pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def wilson(k, n, z=1.645):
    """Borne basse de l'intervalle de Wilson à 90 % : 2/2 ne vaut pas 30/40."""
    if not n:
        return 0.0
    p = k / n
    return max(0.0, (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n))


def brand_metrics(con, cfg, row, now=None):
    now = now or T.now()
    items = con.execute("SELECT * FROM pep_items WHERE brand_key=?", (row["key"],)).fetchall()
    horizon = timedelta(days=7)
    sold7, resolved, days, sold_prices = 0, 0, [], []
    for it in items:
        first = T.parse_iso(it["first_seen"])
        if it["status"] == "sold" and it["sold_at"]:
            d = (T.parse_iso(it["sold_at"]) - first).total_seconds() / 86400
            days.append(d)
            if 0 <= d <= 7 and it["price"] is not None and it["price"] > 0:
                sold_prices.append(it["price"])
            resolved += 1
            if 0 <= d <= 7:
                sold7 += 1
        elif it["status"] == "gone" or now - first >= horizon:
            resolved += 1                # retirée, ou toujours en vente après 7 jours : pas une vente rapide
    favs = [it["favs"] for it in items if it["favs"] is not None]
    listed = [it["price"] for it in items if it["price"] is not None]
    n_price = int(cfg.get("pepite_ventes_prix", 8))
    reliable = len(sold_prices) >= n_price
    keys = row.keys()
    return {"name": row["name"], "key": row["key"], "brand_id": row["brand_id"], "supply": row["supply"],
            "supply_exact": bool(row["supply_exact"]), "tracked": len(items), "resolved": resolved, "sold": len(days),
            "sold7": sold7, "rate": sold7 / resolved if resolved else None, "wilson": wilson(sold7, resolved),
            "days": statistics.median(days) if days else None,
            "favs": statistics.mean(favs) if favs else 0.0,
            "price": statistics.median(sold_prices) if reliable else None,
            "price_low": _pct(sold_prices, 0.25) if reliable else None,
            "price_high": _pct(sold_prices, 0.75) if reliable else None,
            "price_reliable": reliable, "listed": statistics.median(listed) if listed else None,
            "confidence": min(100, round(100 * resolved / max(1, int(cfg.get("pepite_confiance_min", 40))))),
            "low_confidence": resolved < int(cfg.get("pepite_confiance_min", 40)),
            "cooc": row["cooc"] if "cooc" in keys else 0, "cooc_n": row["cooc_n"] if "cooc_n" in keys else 0,
            "sellers": row["sellers"] if "sellers" in keys else None,
            "since": row["first_seen"], "sample_at": row["sample_at"]}


POIDS = {"demande": 30, "vitesse": 10, "argent": 20, "prix": 10, "prime": 5, "gout": 25}
LIBELLES = {"demande": "Demande", "vitesse": "Vitesse", "argent": "Argent", "prix": "Prix", "prime": "Prime de revente",
            "gout": "Goût"}


def weights(cfg):
    w = cfg.get("pepite_poids")
    w = w if isinstance(w, dict) else {}
    out = {}
    for k, d in POIDS.items():
        try:
            out[k] = max(0.0, float(w.get(k, d)))
        except (TypeError, ValueError):
            out[k] = float(d)
    return out if sum(out.values()) > 0 else dict(POIDS)


def _eur(x):
    return f"{x:,.0f} €".replace(",", " ")


def score_details(m, cfg):
    """Score 0-100 et chacune de ses composantes (valeur 0-1, poids, explication en clair)."""
    sold_price = m.get("price") or 0
    weekly = (m.get("supply") or 0) * m.get("wilson", 0) * sold_price      # € vendus par semaine, estimés
    days = m.get("days")
    prime = (sold_price / m["listed"]) if (sold_price and m.get("listed")) else None
    cooc = m.get("cooc") or 0
    comp = {
        "demande": (m.get("wilson", 0),
                    f"{m.get('sold7', 0)} vendues en 7 j sur {m.get('resolved', 0)} : au moins "
                    f"{round(100 * m.get('wilson', 0))} % (Wilson 90 %)"),
        "vitesse": (1 / (1 + (days if days is not None else 7) / 3),
                    "délai médian " + (f"{days:.1f} j".replace(".", ",") if days is not None else "inconnu")),
        "argent": (min(1.0, math.log10(1 + weekly) / 5),
                   f"≈ {_eur(weekly)} vendus par semaine (offre × taux × prix)"),
        "prix": (min(1.0, max(0.0, (sold_price - 40) / 110)),
                 f"prix médian vendu {_eur(sold_price)} (bonus de 40 à 150 €)" if sold_price else "prix non fiable"),
        "prime": (min(1.0, max(0.0, (prime - 0.7) / 0.4)) if prime else 0.0,
                  f"vendu à {round(100 * prime)} % du prix affiché" if prime else "pas encore mesurée"),
        "gout": (1 - math.exp(-cooc / 3),
                 f"vendue par {m.get('cooc_n') or 0} vendeur(s) de goût (co-occurrence {cooc:.1f})".replace(".", ",")),
    }
    w = weights(cfg)
    base = 100 * sum(w[k] * comp[k][0] for k in w) / sum(w.values())
    lo = math.log1p(float(cfg.get("pepite_offre_min", 300)))
    hi = math.log1p(float(cfg.get("pepite_offre_max", 15000)))
    rar = max(0.0, min(1.0, (hi - math.log1p(m.get("supply") or 0)) / (hi - lo))) if hi > lo else 0.0
    final = base * (1 + 0.10 * rar)
    parts = [{"key": k, "label": LIBELLES[k], "value": round(comp[k][0], 3), "weight": w[k],
              "points": round(100 * w[k] * comp[k][0] / sum(w.values()), 1), "detail": comp[k][1]} for k in POIDS]
    parts.append({"key": "rarete", "label": "Rareté", "value": round(rar, 3), "weight": None,
                  "points": round(final - base, 1), "detail": f"bonus de {round(10 * rar)} % au plus (plafonné à 10 %)"})
    return {"score": round(final), "base": base, "components": parts}


def score(m, cfg):
    return score_details(m, cfg)["score"]


def order_ranked(ms):
    """Tri par score, puis jamais une marque devant une autre plus demandée qui ne la précède que par la rareté :
    si B est devant A, que A est plus demandée et a un meilleur score hors rareté, A repasse devant."""
    ms = sorted(ms, key=lambda m: (m["score"], m["sold7"]), reverse=True)
    changed = True
    while changed:
        changed = False
        for i in range(len(ms) - 1):
            a, b = ms[i], ms[i + 1]
            if b["wilson"] > a["wilson"] and b["base"] > a["base"]:
                ms[i], ms[i + 1] = b, a
                changed = True
    return ms


def ranking(con, cfg, limit=20):
    """(pépites classées, marques en observation, compteurs). Classées seulement avec assez d'annonces résolues."""
    ensure(con)
    rows = con.execute("SELECT * FROM pep_brands WHERE status='observation'").fetchall()
    ms = [brand_metrics(con, cfg, r) for r in rows]
    favs_all = [m["favs"] for m in ms if m["tracked"]]
    fav_ref = statistics.median(favs_all) if favs_all else 0
    min_res = int(cfg.get("pepite_resolues_min", 25))
    ranked, watching = [], []
    pmin = prix_min(cfg)
    for m in ms:
        if (m["price_reliable"] and m["price"] < pmin) or (not m["price_reliable"] and m["listed"] is not None
                                                           and m["listed"] < pmin):
            continue  # trop bon marché : pas de bénéfice possible, quelle que soit la demande
        d = score_details(m, cfg)
        m["components"] = d["components"]
        if (m["resolved"] >= min_res and m["price_reliable"]
                and m["price"] >= max(pmin, 45) and m["price_low"] >= max(pmin, 35)
                and m["sold7"] >= 8 and m["sold7"] / m["resolved"] >= 0.30):
            m["score"], m["base"] = d["score"], d["base"]
            m["fav_ratio"] = (m["favs"] / fav_ref) if fav_ref else None
            ranked.append(m)
        else:
            m["needed"] = max(0, min_res - m["resolved"])
            watching.append(m)
    ranked = order_ranked(ranked)
    for m in ranked + watching:
        m["via"] = via(con, m["key"])
    confirmed = {m["key"] for m in ranked}
    before = {r[0] for r in con.execute("SELECT key FROM pep_brands WHERE confirmed=1")}
    if confirmed != before:     # les pépites confirmées deviennent sources de vendeurs
        con.execute("UPDATE pep_brands SET confirmed=0 WHERE confirmed=1")
        con.executemany("UPDATE pep_brands SET confirmed=1 WHERE key=?", [(k,) for k in confirmed])
        refresh_taste(con, cfg)
        con.commit()
    _RANKED_SOURCES.clear()
    for m in ranked:
        src = con.execute("SELECT source_query FROM pep_brands WHERE key=?", (m["key"],)).fetchone()[0]
        if src:
            _RANKED_SOURCES.setdefault(src, set()).add(m["key"])
    watching.sort(key=lambda m: (m["resolved"], m["tracked"]), reverse=True)
    return ranked[:limit], watching[:limit], counters(con)


def counters(con):
    counts = {r["status"]: r["n"] for r in con.execute("SELECT status, COUNT(*) n FROM pep_brands GROUP BY status")}
    q = lambda sql: con.execute(sql).fetchone()[0]
    counts["annonces"] = q("SELECT COUNT(*) FROM pep_items")
    counts["verifiees"] = q("SELECT COUNT(*) FROM pep_items WHERE checked_at IS NOT NULL")
    counts["recherches"] = q("SELECT COUNT(*) FROM pep_queries")
    counts["passages"] = q("SELECT COALESCE(SUM(runs),0) FROM pep_queries")
    counts["vendeurs"] = q("SELECT COUNT(*) FROM sellers WHERE business=0")
    counts["dressings"] = q("SELECT COUNT(*) FROM sellers WHERE last_read IS NOT NULL")
    counts["vendeurs_gout"] = q("SELECT COUNT(*) FROM sellers WHERE score_gout > 0")
    for k in ("verif_pages", "verif_sans_requete", "verif_individuelles"):
        counts[k] = int(_meta(con, k, 0))
    counts["economisees"] = max(0, counts["verif_sans_requete"] - counts["verif_pages"])
    return counts


def excluded(con, limit=150):
    """Marques écartées par les filtres, avec leur raison : celles que les vendeurs de goût vendent d'abord."""
    ensure(con)
    out = []
    for r in con.execute(f"""SELECT * FROM pep_brands WHERE status IN ({','.join('?' * len(EXCLUES))})
                             ORDER BY cooc DESC, cooc_n DESC, market_count DESC LIMIT ?""", (*EXCLUES, limit)):
        out.append({"key": r["key"], "name": r["name"], "status": r["status"], "brand_id": r["brand_id"],
                    "reason": r["reason"] or RAISONS.get(r["status"], r["status"]), "cooc_n": r["cooc_n"] or 0,
                    "supply": r["supply"], "supply_exact": bool(r["supply_exact"]), "market_count": r["market_count"]})
    return out


def top_queries(con, cfg, limit=6):
    """Recherches les plus productives (pour montrer comment l'outil cherche)."""
    ensure(con)
    rows = con.execute("SELECT * FROM pep_queries WHERE runs > 0").fetchall()
    out = []
    for q in rows:
        obs = con.execute("SELECT COUNT(*) FROM pep_brands WHERE source_query=? AND status='observation'",
                          (q["key"],)).fetchone()[0]
        out.append({"label": q["label"], "kind": q["kind"], "runs": q["runs"], "brands_new": q["brands_new"],
                    "observation": obs, "pepites": len(_RANKED_SOURCES.get(q["key"], ())), "page": q["page"]})
    out.sort(key=lambda x: (x["pepites"], x["observation"], x["brands_new"]), reverse=True)
    return out[:limit]


def top_sources(con, cfg, limit=8):
    """Marques sources : vendeurs trouvés par chacune."""
    ensure(con)
    sources(con, cfg)
    return [dict(r) for r in con.execute("""SELECT name, brand_id, runs, sellers_new FROM pep_sources
                                            ORDER BY sellers_new DESC, runs DESC LIMIT ?""", (limit,))]


# ---------------------------------------------------------------- 9. retours de l'utilisateur

def add_reference(con, key):
    """« Ajouter aux références » : la marque devient source de vendeurs et compte dans le goût."""
    ensure(con)
    row = con.execute("SELECT name FROM pep_brands WHERE key=?", (norm(key),)).fetchone()
    if row is None:
        return None
    cfg = T.load_config()
    refs = references(cfg)
    if norm(row["name"]) not in {norm(n) for n in refs}:
        T.save_config({"marques_reference": refs + [row["name"]]})
    con.execute("UPDATE pep_brands SET user_flag='reference' WHERE key=?", (norm(key),))
    refresh_taste(con, T.load_config())
    con.commit()
    return row["name"]


def reject(con, key, malus=0.25):
    """« Ce n'est pas une bonne marque » : exclue, et les vendeurs qui l'ont fait remonter perdent du crédit."""
    ensure(con)
    key = norm(key)
    row = con.execute("SELECT name FROM pep_brands WHERE key=?", (key,)).fetchone()
    if row is None:
        return None
    con.execute("""UPDATE pep_brands SET status='rejetee', reason=?, user_flag='rejet', confirmed=0 WHERE key=?""",
                (RAISONS["rejetee"], key))
    con.execute("""UPDATE sellers SET malus=MIN(1, COALESCE(malus,0)+?) WHERE id IN
                   (SELECT seller_id FROM seller_brands WHERE brand_key=?)""", (malus, key))
    refresh_taste(con, T.load_config())
    con.commit()
    return row["name"]


# ---------------------------------------------------------------- 10. page Opportunités : photos, ventes, chiffres

def brand_photos(con, keys):
    """Une photo par marque : une annonce vendue suivie, sinon une annonce suivie, sinon une vente de la collecte."""
    keys = [k for k in dict.fromkeys(keys) if k]
    if not keys:
        return {}
    marks = ",".join("?" * len(keys))
    out = {}
    for key, photo in con.execute(f"""SELECT brand_key, photo FROM pep_items WHERE photo IS NOT NULL AND brand_key IN ({marks})
                                      ORDER BY status='sold' DESC, COALESCE(sold_at, first_seen) DESC""", keys):
        out.setdefault(key, photo)
    missing = [k for k in keys if k not in out]
    if missing:
        want = set(missing)
        for brand, photo in con.execute("""SELECT brand, photo FROM items WHERE status='sold' AND photo IS NOT NULL
                                           ORDER BY sold_at DESC"""):
            k = norm(brand)
            if k in want:
                out.setdefault(k, photo)
    return out


def recent_sales(con, limit=24, days=7):
    """Ventes détectées récemment : annonces suivies des pépites d'abord, puis ventes de la collecte."""
    since = T.iso(T.now() - timedelta(days=days))
    out, seen = [], set()
    rows = con.execute(f"""SELECT i.id, b.name AS brand, i.title, i.price, i.photo, i.url, i.first_seen, i.sold_at,
                                 'pepite' AS source, b.status AS bstatus, b.confirmed
                          FROM pep_items i JOIN pep_brands b ON b.key=i.brand_key
                          WHERE i.status='sold' AND i.sold_at >= ? AND b.status NOT IN ({','.join('?' * len(EXCLUES))})
                          ORDER BY i.sold_at DESC LIMIT ?""",
                       (since, *EXCLUES, limit)).fetchall()
    rows += con.execute("""SELECT id, brand, title, price, photo, url, MIN(first_seen) AS first_seen, MIN(sold_at) AS sold_at,
                                  'collecte' AS source, NULL AS bstatus, 0 AS confirmed
                           FROM items WHERE status='sold' AND sold_at >= ? GROUP BY id
                           ORDER BY sold_at DESC LIMIT ?""", (since, limit)).fetchall()
    for r in sorted(rows, key=lambda r: r["sold_at"] or "", reverse=True):
        if r["id"] in seen or TITRES_SUSPECTS.search(norm(r["title"])):
            continue
        seen.add(r["id"])
        try:
            delay = (T.parse_iso(r["sold_at"]) - T.parse_iso(r["first_seen"])).total_seconds() / 86400
        except (TypeError, ValueError):
            delay = None
        out.append({"id": r["id"], "brand": r["brand"], "title": r["title"], "price": r["price"], "photo": r["photo"],
                    "url": r["url"], "sold_at": r["sold_at"], "days": delay if delay is None or delay >= 0 else None,
                    "source": "pepite" if r["confirmed"] else ("observation" if r["bstatus"] == "observation" else "collecte")})
    return out[:limit]


def headline(con, ranked_count, days=7):
    """Chiffres du bandeau : pépites confirmées, ventes détectées, prix médian vendu, requêtes économisées."""
    since = T.iso(T.now() - timedelta(days=days))
    prices = {}
    for i, p in con.execute("SELECT id, price FROM pep_items WHERE status='sold' AND sold_at >= ?", (since,)):
        prices[i] = p
    for i, p in con.execute("SELECT id, MAX(price) FROM items WHERE status='sold' AND sold_at >= ? GROUP BY id", (since,)):
        prices.setdefault(i, p)
    vals = [p for p in prices.values() if p]
    c = counters(con)
    return {"pepites": ranked_count, "observation": c.get("observation", 0), "ventes": len(prices),
            "prix": statistics.median(vals) if vals else None, "economisees": c["economisees"],
            "dressings": c["dressings"], "vendeurs_gout": c["vendeurs_gout"]}
