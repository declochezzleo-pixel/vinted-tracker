"""
Flux direct : les nouvelles annonces de chaque filtre, dès leur mise en ligne.

* Chaque filtre actif est relu à tour de rôle (96 annonces, les plus récentes d'abord), au rythme le plus
  rapide que Vinted tolère (`direct_pause_s`, freinage automatique sur 429).
* Nouveauté = identifiant supérieur au plus grand identifiant déjà vu pour ce filtre (les identifiants
  Vinted croissent avec la date de mise en ligne). Ce seuil ne dépend pas de la base : une annonce déjà
  enregistrée par l'analyse de fond est quand même signalée.
* Au démarrage et à l'ajout d'un filtre, une première lecture fixe le seuil sans rien signaler. Tant que
  cette lecture échoue, le filtre n'est pas amorcé : pas d'avalanche d'alertes ensuite.
* Rattrapage contrôlé : si toute une page est nouvelle, au plus `direct_pages_rattrapage` pages de plus.
* Déduplication : une annonce trouvée par plusieurs filtres n'est signalée qu'une fois (`live_seen` posé
  sur une seule ligne), mais elle reste comptée dans les statistiques de chaque filtre.
* Erreurs (429, 5xx, réseau) : attente exponentielle jusqu'à `direct_backoff_max_s`, nouvelle session
  Vinted après 3 échecs d'affilée. État de santé : `health()` et `/api/health`.
"""
import collections
import math
from decimal import Decimal, ROUND_HALF_UP
import re
import threading
import os
import shutil
import statistics
import subprocess
import time

import tracker as T
from purchase.service import on_new_item as purchase_on_new_item

STATE = {"on": False, "mode": "—", "delay": None, "filters": 0, "primed": 0,
         "last": None, "confirms": 0, "requests": 0, "new_items": 0, "errors": 0, "dupes": 0,
         "notified": 0, "reconnects": 0, "fail_streak": 0, "backoff_until": None, "last_ok": None,
         "last_error": None, "last_status": None, "last_request": None, "last_new": None, "cycle_s": None,
         "browser_notif_at": None, "outage_since": None, "last_recovery": None,
         "domains": {}, "active_domains": []}
_est_cache = {}


# ---------------------------------------------------------------- estimations de revente

feed_changed = threading.Condition()
feed_revision = 0


def signal_feed():
    global feed_revision
    with feed_changed:
        feed_revision += 1
        feed_changed.notify_all()


# Les annonces de plusieurs pays peuvent apparaître dans la même recherche.
_PRODUCT_NAMES = {
    "doudoune": "doudoune|puffer|piumino|daunenjacke|plumífero",
    "manteau": "manteau|manteaux|coat|mantel|cappotto|abrigo|caban",
    "veste": "veste|blouson|jacket|jacke|giacca|giubbotto|giaccone|chaqueta|jas|perfecto|bomber|lederjacke|lammfelljacke",
    "parka": "parka",
    "gilet": "gilet|weste|waistcoat|vest",
    "cardigan": "cardigan|strickjacke",
    "chemise": "chemise|hemd|camicia|camisa",
    "pull": "pull|sweater|maglione|pullover|trui|jersey",
    "sweat": "sweat|sweatshirt|hoodie",
    "t-shirt": "t-shirt|tshirt|t shirt|tee shirt|tee-shirt|tee",
    "jean": "jean",
    "pantalon": "pantalon|pantalone|pantaloni|trousers|hose|pants",
    "short": "short",
    "robe": "robe|dress|kleid",
    "jupe": "jupe|skirt",
    "sac": "sac|bag|borsa",
    "bottes": "botte|boot|stiefel|stivali|bottine|chelsea boot",
    "mocassins": "mocassin|loafer|mocassino|mocasín|mocassini|slipper",
    "derbies": "derby|derbies|oxford shoes",
    "trench": "trench|trenchcoat",
    "surchemise": "surchemise|overshirt|workshirt",
    "blazer": "blazer",
    "polaire": "polaire|fleece",
    "sac à dos": "backpack|rucksack|sac à dos|zaino|mochila",
    "chaussures": "chaussure|shoe|scarpe",
    "baskets": "basket|sneaker",
    "polo": "polo",
}
_TYPES = {word: kind for kind, names in _PRODUCT_NAMES.items() for word in names.split("|")}
_PRODUCT = re.compile(r"\b(" + "|".join(sorted(_TYPES, key=len, reverse=True)) + r")s?\b")
_FAUX = re.compile(r"\b(faux|fake|simili|synthétique|sintética|ecopelle|kunstleder|vegan|finta pelle|polipiel|pu)\b")
_LEATHER = re.compile(r"\b(cuir|leather|pelle|leder|piel|cuero|lederjacke)\b")
_SHEARLING = re.compile(r"\b(montone|shearling|peau lainée|mouton retourné|lammfell|lammfelljacke)\b")
_KIDS = re.compile(r"\b(enfants?|garçons?|filles?|junior|kids?|boys?|girls?|bambin[oa]|bébé|\d+ ans)\b")


def product(title, brand):
    text = (title or "").casefold().replace("polo ralph lauren", "")
    if brand:
        text = re.sub(r"\b" + re.escape(brand.casefold()) + r"\b", " ", text)
    kinds = [_TYPES[m.group(1)] for m in _PRODUCT.finditer(text)]
    if kinds:
        kind = next((k for k in kinds if k in {"parka", "doudoune", "trench", "blazer", "surchemise", "cardigan"}), kinds[0])
        if kind == "jean" and "veste" in kinds:
            kind = "veste"
    elif _SHEARLING.search(text) and "montone" in text.split():
        kind = "manteau"
    else:
        return None
    if kind in ("veste", "manteau") and re.search(r"\b(denim|jeans?)\b", text):
        kind += " en jean"
    if kind in ("veste", "manteau", "gilet", "parka", "doudoune"):
        if _FAUX.search(text):
            kind += " synthétique"
        elif _SHEARLING.search(text):
            kind += " en peau lainée"
        elif _LEATHER.search(text):
            kind += " en cuir"
    if _KIDS.search(text):
        kind += " enfant"
    return kind


MODELS = {
    "satisfy": ("mothtech", "justice", "rippy"),
    "moncler": ("maya", "bady", "badia", "grenoble"),
    "barbour": ("beaufort", "bedale", "ashby", "beadnell"),
    "carhartt": ("detroit", "santa fe", "chore"),
    "carhartt wip": ("detroit", "santa fe", "chore"),
    "porter - yoshida & co.": ("tanker",),
    "paraboot": ("michael", "chambord", "avignon"),
    "red wing": ("iron ranger", "moc toe"),
}


def model_name(title, brand):
    text = (title or "").casefold().replace("moth tech", "mothtech")
    return next((name for name in MODELS.get((brand or "").strip().casefold(), ())
                 if re.search(r"\b" + re.escape(name) + r"\b", text)), "")


# Cross-check explicit garment families without assigning a precise product from a broad category.
_FAMILY = {
    "maille": {"pull","sweat","cardigan"},
    "extérieur": {"veste","manteau","parka","doudoune","trench","blazer","surchemise"},
    "bas": {"pantalon","jean","short","jupe"},
    "chaussures": {"chaussures","mocassins","derbies","baskets","bottes"},
    "sac": {"sac","sac à dos"},
    "haut": {"chemise","t-shirt","polo"},
    "robe": {"robe"},
}
_KINDS = sorted(_PRODUCT_NAMES,key=len,reverse=True)
_CATEGORY_PATHS = None


def classify(title, brand, catalog_id=None):
    """Return a type and an optional warning. A conflict is never a pricing reference."""
    global _CATEGORY_PATHS
    kind = product(title, brand)
    text = (title or "").casefold().replace("polo ralph lauren", "")
    if brand:
        text = re.sub(r"\b" + re.escape(brand.casefold()) + r"\b", " ", text)
    words = {_TYPES[m.group(1)] for m in _PRODUCT.finditer(text)}
    if words & {"veste","manteau","blouson"} and words & {"pull","sweat"}:
        return None, "Titre ambigu entre veste et maille"
    if not catalog_id:
        return kind, ""
    if _CATEGORY_PATHS is None:
        from filtres import CATALOGUE
        _CATEGORY_PATHS = dict(CATALOGUE)
    path = _CATEGORY_PATHS.get(str(catalog_id))
    if not path or len(path) < 3:
        return kind, ""
    leaf = path[-1].casefold()
    if "accessoire" in leaf or "autre" in leaf:
        return kind, ""
    types = {_TYPES[m.group(1)] for m in _PRODUCT.finditer(leaf)}
    # "Vestes en jean" is not a pair of jeans.
    if "veste" in types or "manteau" in types:
        types.discard("jean")
    if "surchemise" in types or "veste" in types:
        types.discard("chemise")
    families = {label for label, kinds in _FAMILY.items() if kinds & types}
    root = next((name for name in _KINDS
                 if kind and (kind == name or kind.startswith(name+" "))),None)
    family = next((label for label,kinds in _FAMILY.items() if root in kinds),None)
    if family and families and family not in families:
        if root == "surchemise" and "chemise" in types:
            return kind, ""
        return None, f"Titre « {kind} » · catégorie « {path[-1]} »"
    if not kind and len(types)==1 and " et " not in leaf and " & " not in leaf:
        kind = product(leaf, "")
        if kind and (path[0]=="Enfants" or _KIDS.search(text)):
            kind += " enfant"
    return kind, ""


def estimates(con, tracker):
    # A cached estimate must never come from another database or a rolled back transaction.
    path = con.execute("PRAGMA database_list").fetchone()[2]
    cacheable = bool(path) and not con.in_transaction
    cache_key = (path, tracker)
    cached = _est_cache.get(cache_key) if cacheable else None
    if cached and time.monotonic() - cached[0] < 30:
        return cached[1]
    rows = con.execute("""SELECT id, title, brand, price, sold_at, size, condition, catalog_id FROM items
                          WHERE tracker=? AND status='sold' AND price>0
                          AND COALESCE(currency,'EUR')='EUR'
                          ORDER BY sold_at DESC, id DESC""", (tracker,))
    groups = collections.defaultdict(list)
    for row in rows:
        kind, _ = classify(row["title"], row["brand"], row["catalog_id"])
        if kind and row["brand"] and valid_price(row["price"]):
            model = model_name(row["title"], row["brand"])
            group = groups[row["brand"].strip().casefold(), kind, model]
            if len(group) < 31:
                group.append(dict(row))
    if cacheable:
        if len(_est_cache) >= 128:
            _est_cache.clear()
        _est_cache[cache_key] = (time.monotonic(), groups)
    return groups


def comparable_sales(con, tracker, brand, title, item_id, catalog_id=None):
    kind, _ = classify(title, brand, catalog_id)
    if not kind or not brand or brand.strip().casefold() == "sans marque":
        return []
    key = (brand.strip().casefold(), kind, model_name(title, brand))
    group = estimates(con, tracker).get(key, ())
    return [sale for sale in group if sale["id"] != item_id][:30]


def valid_price(value):
    return isinstance(value, (int,float)) and math.isfinite(value) and value > 0


def valuation(cfg, price, total, currency, sales):
    """Single euro basis for the feed, local alerts, daily ranking and extension."""
    if not valid_price(price) or currency not in (None, "EUR"):
        return None
    prices = sorted(s["price"] for s in sales if valid_price(s.get("price")))
    count = len(prices)
    if count < 3:
        return None
    def cents(v):
        return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    estimated = not valid_price(total) or total < price
    if estimated:
        rate = max(Decimal(0), Decimal(str(cfg.get("frais_protection_pct", 5))))
        fixed = max(Decimal(0), Decimal(str(cfg.get("frais_protection_fixe", .7))))
        total = cents(price) * (1 + rate/100) + fixed
    shipping = max(Decimal(0), cents(cfg.get("niche_livraison_eur", 0)))
    paid = cents(total) + shipping
    if paid <= 0:
        return None
    resale = cents(statistics.median(prices))
    if resale <= 0:
        return None
    lower = cents(prices[(count-1)//4])
    upper = cents(prices[3*(count-1)//4])
    gain = resale-paid
    spread = (upper-lower)/resale
    quality = ("limité" if count < 5 or spread > Decimal(".6") else
               "étendu" if count >= 10 and spread <= Decimal(".3") else "intermédiaire")
    deal = (gain > 0 and gain >= cents(cfg.get("alerte_marge_min_eur",15)) and
            gain*100 >= paid*Decimal(str(cfg.get("alerte_marge_min_pct",25))))
    return dict(resale=float(resale), gain=float(gain), downside=float(lower-paid),
                floor=float(lower), roi=float((gain*100/paid).quantize(Decimal(".1"),rounding=ROUND_HALF_UP)),
                quality=quality, shipping=float(shipping), estimated=estimated, paid=float(paid), deal=deal)


def appraise(con, cfg, tracker, brand, price, total, title="", currency="EUR", item_id=None, *, sales=None, catalog_id=None):
    if not valid_price(price) or currency not in (None, "EUR"):
        return None, 0, None, None, False
    if sales is None:
        sales = comparable_sales(con, tracker, brand, title, item_id, catalog_id)
    result = valuation(cfg, price, total, currency, sales)
    if not result:
        return None, len(sales), None, None, False
    return result["resale"], len(sales), "ventes comparables", result["gain"], result["deal"]


# ---------------------------------------------------------------- notifications macOS

def _notifier_path():
    for p in (shutil.which("terminal-notifier"), "/opt/homebrew/bin/terminal-notifier", "/usr/local/bin/terminal-notifier"):
        if p and os.path.exists(p):
            return p
    return None


def mac_notify(title, text, url=None, group=None, fallback="aucun"):
    """Une notification par annonce. Renvoie le canal utilisé : terminal-notifier | ouvrir | aucun.

    * terminal-notifier (brew install terminal-notifier) : vraie notification ; un clic ouvre l'URL exacte.
    * Sans lui, aucune page n'est ouverte automatiquement : l'annonce ne s'ouvre
      que depuis la notification navigateur, au clic de l'utilisateur.
    """
    clean = lambda x: str(x or "").replace("\n", " ")[:220]
    try:
        tn = _notifier_path()
        if tn:
            cmd = [tn, "-title", clean(title), "-message", clean(text), "-sound", "Glass"]
            if url:
                cmd += ["-open", url]
            if group:
                cmd += ["-group", str(group)]  # même annonce = remplace la notification, jamais de doublon
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "terminal-notifier"
        if url and fallback == "ouvrir":
            subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "ouvrir"
    except Exception:
        pass
    return "aucun"


def should_notify(cfg, deal):
    """Interrupteur général (`notifications`) puis mode (`notif_mac` : toutes | affaires | aucune)."""
    if not cfg.get("notifications", True):
        return False
    mode = cfg.get("notif_mac", "toutes")
    return mode == "toutes" or (mode == "affaires" and deal)


# ---------------------------------------------------------------- santé

DOMAIN_KEYS = ("fail_streak", "backoff_until", "outage_since", "last_ok", "last_error", "last_status",
               "last_recovery", "requests", "errors", "reconnects", "filters")


def new_domain_state():
    return {"fail_streak": 0, "backoff_until": None, "outage_since": None, "last_ok": None, "last_error": None,
            "last_status": None, "last_recovery": None, "requests": 0, "errors": 0, "reconnects": 0, "filters": 0}


def dstate(domain):
    """État propre à un site Vinted : une panne sur vinted.be ne met pas vinted.fr en pause."""
    return STATE.setdefault("domains", {}).setdefault(domain, new_domain_state())


def short(domain):
    return domain[4:] if domain.startswith("www.") else domain


def domain_health(domain, now=None):
    """(code, texte) pour un site : demarrage | ok | degrade | pause."""
    now = now or time.time()
    D = STATE.get("domains", {}).get(domain)
    if not D:
        return "demarrage", "Connexion…"
    if D["backoff_until"] and D["backoff_until"] > now:
        why = (D["last_error"] or "erreur").split(":")[0][:40]   # ex. « HTTP 429 », « ConnectionError »
        return "pause", f"En pause ({why}) · reprise dans {int(D['backoff_until'] - now)} s"
    if not D["last_ok"]:
        if D["fail_streak"] >= 3:   # au démarrage, un échec isolé reste « connexion… »
            return "degrade", "Aucune lecture réussie · " + (D["last_error"] or "").split(":")[0][:40]
        return "demarrage", "Connexion…"
    cycle = STATE["cycle_s"] or 10
    if D["fail_streak"] or now - D["last_ok"] > max(60, 3 * cycle):
        return "degrade", f"Dégradé · dernière lecture réussie il y a {int(now - D['last_ok'])} s" + (
            f" · {D['last_error'].split(':')[0][:40]}" if D["last_error"] else "")
    return "ok", "OK"


def aggregate(now=None):
    """Résumé global (compatibilité de /api/health et des anciens champs) à partir des sites actifs.
    backoff_until global = seulement si TOUS les sites sont en pause (sinon le flux continue ailleurs)."""
    doms = [STATE["domains"][d] for d in STATE.get("active_domains", []) if d in STATE.get("domains", {})]
    if not doms:
        return
    now = now or time.time()
    STATE["fail_streak"] = max(d["fail_streak"] for d in doms)
    paused = [d["backoff_until"] for d in doms if d["backoff_until"] and d["backoff_until"] > now]
    STATE["backoff_until"] = min(paused) if len(paused) == len(doms) else None
    outs = [d["outage_since"] for d in doms if d["outage_since"]]
    STATE["outage_since"] = min(outs) if outs else None
    oks = [d["last_ok"] for d in doms if d["last_ok"]]
    STATE["last_ok"] = max(oks) if oks else None
    errs = [d for d in doms if d["last_error"]]
    STATE["last_error"] = errs[0]["last_error"] if errs else None
    recs = [d["last_recovery"] for d in doms if d["last_recovery"]]
    STATE["last_recovery"] = max(recs, key=lambda r: r["at"]) if recs else STATE.get("last_recovery")


def health(now=None):
    """État lisible du flux direct : (code, texte). code = inactif | demarrage | ok | degrade | pause.
    Plusieurs sites : « pause » seulement si tous le sont ; un site en panne rend l'ensemble « dégradé »."""
    now = now or time.time()
    S = STATE
    if not S["on"]:
        return "inactif", "Aucun filtre en direct : active le flux direct sur un filtre"
    doms = [d for d in S.get("active_domains", []) if d in S.get("domains", {})]
    if not doms:
        return "demarrage", "Connexion à Vinted…"
    per = {d: domain_health(d, now) for d in doms}
    codes = [c for c, _ in per.values()]
    measured = S.get("median_cycle_s")
    cadence = (f"relecture médiane {measured:.1f} s".replace(".", ",")
               if measured else "mesure en cours")
    if len(doms) == 1:
        code, txt = per[doms[0]]
        if code == "ok":
            return "ok", f"En direct · {S['filters']} filtres · {cadence}"
        if code == "demarrage":
            return "demarrage", "Connexion à Vinted…"
        return code, txt
    if all(c == "pause" for c in codes):
        wait = min(int(S["domains"][d]["backoff_until"] - now) for d in doms)
        return "pause", f"En pause sur tous les sites · reprise dans {wait} s"
    bad = [f"{short(d)} {'en pause' if c == 'pause' else 'dégradé'}" for d, (c, _) in per.items() if c in ("pause", "degrade")]
    if bad:
        ok = [short(d) for d, (c, _) in per.items() if c == "ok"]
        return "degrade", "Partiel · " + ", ".join(bad) + (f" · {', '.join(ok)} OK" if ok else "")
    if all(c == "demarrage" for c in codes):
        return "demarrage", "Connexion à Vinted…"
    return "ok", f"En direct · {S['filters']} filtre(s) sur {len(doms)} sites · {cadence}"


def health_domains(now=None):
    now = now or time.time()
    out = {}
    for d in STATE.get("active_domains", []):
        code, txt = domain_health(d, now)
        D = STATE.get("domains", {}).get(d) or new_domain_state()
        out[d] = dict({k: D.get(k) for k in DOMAIN_KEYS}, status=code, status_text=txt)
    return out


# ---------------------------------------------------------------- filtres suivis

class Watch:
    """Un filtre suivi en direct : paramètres API + seuil d'identifiant (hwm)."""

    def __init__(self, t, resume_max_s=None, now=None):
        self.name, self.url = t["name"], t["url"]
        self.domain, self.params = T.url_to_params(t["url"])
        self.hwm = None       # plus grand identifiant vu ; None = pas encore amorcé
        self.primed = False
        self.resuming = False
        self.last_read = None
        self.first_page = ()
        # Reprise après un redémarrage (flux ou application) : le repère enregistré est réutilisé s'il est
        # récent, pour rattraper sans perte les annonces publiées pendant l'interruption. Trop ancien, on
        # réamorce plutôt que de déverser des heures d'annonces.
        keys = t.keys() if hasattr(t, "keys") else []
        if resume_max_s and "live_hwm" in keys and t["live_hwm"] and t["live_hwm_at"]:
            age = (now or T.now()) - T.parse_iso(t["live_hwm_at"])
            if age.total_seconds() <= resume_max_s:
                self.hwm, self.primed, self.resuming = int(t["live_hwm"]), True, True


# ---------------------------------------------------------------- boucle

class Feed:
    """Une itération = un filtre relu. `step()` renvoie le temps d'attente avant la suivante.
    Le client Vinted, l'horloge et le notifieur sont injectables pour les tests."""

    ANNOUNCED_MAX = 20000

    def __init__(self, log, con=None, client_factory=None, notifier=None, on_new=None, clock=time.time):
        self.log = log
        self.con = con or T.db()
        self.client_factory = client_factory or (lambda domain, cfg: T.Vinted(domain, cfg))
        self.notifier = notifier or mac_notify
        self.on_new = on_new
        self.clock = clock
        self.clients = {}         # une session par site Vinted (vinted.fr, vinted.be…)
        self.watches = {}
        self.loaded_at = 0
        self.gi = 0
        self.last_err_log = {}
        self.intervals = collections.deque(maxlen=64)
        self.announced = collections.OrderedDict()   # identifiants déjà signalés (borné)
        self.catch_up = set()                         # filtres à rattraper en profondeur après une coupure

    @property
    def client(self):
        """Compatibilité : première session ouverte (ou None)."""
        return next(iter(self.clients.values()), None)

    def client_for(self, domain):
        c = self.clients.get(domain)
        if c is None:
            c = self.client_factory(domain, dict(self.cfg, pause_min_s=self.cfg["direct_pause_s"]))
            c.live_spacing = True
            c.inline_retry = False   # l'attente est gérée ici, visible dans l'état de santé
            self.clients[domain] = c
        c.cfg["pause_min_s"] = self.cfg["direct_pause_s"]
        return c

    # -- requêtes ---------------------------------------------------------------
    def fetch(self, w, params):
        """Liste d'annonces (hors promues), ou None en cas d'échec. Ne lève jamais d'exception."""
        params = dict(params)
        params["new_since"] = int(self.clock()) - 300
        D = dstate(w.domain)
        STATE["requests"] += 1
        D["requests"] += 1
        STATE["last_request"] = self.clock()
        try:
            client = self.client_for(w.domain)
            r = client.search(params)
            STATE["delay"] = client.delay
            STATE["last_status"] = D["last_status"] = r.status_code
            if r.status_code != 200:
                return self._fail(w.domain, f"HTTP {r.status_code}", r.status_code, T.retry_after(r))
            items = [it for it in (r.json() or {}).get("items") or [] if not it.get("promoted")]
        except Exception as e:  # réseau, JSON invalide…
            STATE["last_status"] = D["last_status"] = None
            return self._fail(w.domain, f"{type(e).__name__}: {e}"[:160], None)
        if D["fail_streak"] and D["outage_since"]:
            D["last_recovery"] = {"domain": w.domain, "after_s": round(self.clock() - D["outage_since"]),
                                  "failures": D["fail_streak"], "at": self.clock(), "items": 0}
            self.log(f"Flux direct rétabli sur {short(w.domain)} après {D['last_recovery']['after_s']} s "
                     f"({D['fail_streak']} échec(s))")
            # chaque filtre de ce site rattrape, à sa prochaine lecture, ce qui a été publié pendant la coupure
            self.catch_up |= {n for n, x in self.watches.items() if x.primed and x.domain == w.domain}
        D.update(fail_streak=0, outage_since=None, backoff_until=None, last_ok=self.clock(), last_error=None)
        aggregate(self.clock())
        return items

    def _fail(self, domain, msg, status, retry_after=None):
        cfg = self.cfg
        D = dstate(domain)
        STATE["errors"] += 1
        D["errors"] += 1
        D["fail_streak"] += 1
        D["last_error"] = msg
        if not D["outage_since"]:
            D["outage_since"] = self.clock()
        n = D["fail_streak"]
        # 1er échec : on réessaie au passage suivant. Ensuite 2, 4, 8… s, plafonné.
        # Sur 429/503, Vinted peut indiquer combien attendre (Retry-After) : on le respecte (borné).
        wait = 0
        if n >= 2 or status == 429:
            wait = min(cfg["direct_backoff_max_s"], 2 ** min(n, 10))
        if status == 429:
            wait = max(wait, 5)
        if retry_after:
            wait = max(wait, min(retry_after, cfg.get("direct_retry_after_max_s", 600)))
        if wait:
            D["backoff_until"] = self.clock() + wait
        # Session probablement grillée (jeton expiré, blocage) : nouvelle session pour CE site seulement.
        if n >= 3 and (status in (401, 403) or status is None or n % 3 == 0):
            self.clients.pop(domain, None)
            D["reconnects"] += 1
            STATE["reconnects"] += 1
        aggregate(self.clock())
        key = ("err", domain)
        if self.clock() - self.last_err_log.get(key, 0) > 60:
            self.log(f"Flux direct ({short(domain)}) : {msg} ({n} échec(s) d'affilée)"
                     + (f", reprise dans {wait} s" if wait else ""))
            self.last_err_log[key] = self.clock()
        return None

    # -- traitement -------------------------------------------------------------
    def poll(self, w, notify=True):
        """Relit le filtre. Amorçage (notify=False) : fixe le seuil sans rien signaler."""
        stamp = T.iso(T.now())
        extra = int(self.cfg.get("direct_pages_rattrapage", 2))
        # Rattrapage profond : reprise après redémarrage, filtre pas encore relu depuis la fin d'une coupure,
        # ou coupure en cours (cette lecture est peut-être celle qui la termine).
        deep = w.resuming or w.name in self.catch_up or dstate(w.domain)["fail_streak"] > 0
        if deep:
            # après une interruption : rattrapage plus profond, mais toujours borné
            extra = max(extra, int(self.cfg.get("direct_pages_reprise", 5)) - 1)
        pages = 1 + (max(0, extra) if (notify and w.primed) else 0)
        fresh, top, ok = [], w.hwm, False
        for page in range(1, pages + 1):
            items = self.fetch(w, dict(w.params, per_page=96, page=page))
            if items is None:
                break
            ok = True
            STATE["confirms"] += 1
            # Le catalogue peut afficher la même page des centaines de fois.
            # Aucun nouvel INSERT ni recalcul des prix pour une liste identique.
            if page == 1:
                read_at = self.clock()
                if w.last_read is not None and read_at > w.last_read:
                    self.intervals.append(read_at - w.last_read)
                    STATE["median_cycle_s"] = round(statistics.median(self.intervals), 2)
                w.last_read = read_at
                first_page = tuple(str(it.get("id")) for it in items)
                if w.primed and not deep and first_page and first_page == w.first_page:
                    break
            all_new = bool(items)
            page_fresh = []
            for it in items:
                try:
                    d = T.parse_item(it, "https://" + w.domain)
                except (KeyError, TypeError, ValueError):
                    continue
                T.insert_item(self.con, w.name, w.domain, d, stamp, live=False)
                top = d["id"] if top is None else max(top, d["id"])
                is_new = w.primed and (w.hwm is None or d["id"] > w.hwm)
                if not is_new:
                    all_new = False
                    continue
                if self.claim(w, d["id"]):
                    page_fresh.append(d)
            self.con.commit()
            if page_fresh:
                fresh.extend(page_fresh)
                signal_feed()
            if not all_new or len(items) < 96:
                break  # on a rejoint des annonces connues : rien d'autre à rattraper
        if not ok:
            return []
        if items is None:
            # La page suivante a échoué. Reprendre au même repère, sans rejouer les alertes.
            self.catch_up.add(w.name)
            return fresh
        w.first_page = first_page
        if not w.primed:
            w.primed = True
            w.hwm = top if top is not None else 0
            self.save_hwm(w)
            return []
        if deep:
            w.resuming = False
            self.catch_up.discard(w.name)
            if fresh:
                self.log(f"Reprise « {w.name} » : {len(fresh)} annonce(s) publiée(s) pendant l'interruption rattrapée(s)")
            rec = dstate(w.domain)["last_recovery"]
            if rec:
                rec["items"] += len(fresh)
        w.hwm = top if top is not None else w.hwm
        self.save_hwm(w)
        return fresh

    def save_hwm(self, w):
        """Repère persistant : survit à un redémarrage du flux ou de l'application."""
        try:
            self.con.execute("UPDATE trackers SET live_hwm=?, live_hwm_at=? WHERE name=?",
                             (w.hwm, T.iso(T.now()), w.name))
            self.con.commit()
        except Exception:
            pass

    def claim(self, w, item_id):
        """Réserve l'annonce pour ce filtre si aucun autre filtre ne l'a déjà signalée."""
        if item_id in self.announced or self.con.execute(
                "SELECT 1 FROM items WHERE id=? AND live_seen=1 LIMIT 1", (item_id,)).fetchone():
            STATE["dupes"] += 1
            return False
        T.mark_live(self.con, item_id, w.name)
        self.announced[item_id] = True
        while len(self.announced) > self.ANNOUNCED_MAX:
            self.announced.popitem(last=False)   # la base (live_seen) reste la référence au-delà
        return True

    def announce(self, w, fresh):
        self.log(f"Direct « {w.name} » : {len(fresh)} nouvelle(s) annonce(s)")
        STATE["last_new"] = self.clock()
        STATE["new_items"] += len(fresh)
        limit = max(0, int(self.cfg.get("notif_max_par_passage", 5)))
        sent = 0
        for d in fresh:
            est, _, _, margin, deal = appraise(
                self.con, self.cfg, w.name, d["brand"], d["price"], d.get("total"),
                d.get("title"), d.get("currency"), d["id"], catalog_id=d.get("catalog_id"))
            try:
                purchase_on_new_item(self.con, self.log, {
                    "id": d.get("id"), "title": d.get("title"), "brand": d.get("brand"),
                    "size": d.get("size"), "condition": d.get("condition"), "price": d.get("price"),
                    "currency": d.get("currency") or "EUR", "url": d.get("url"),
                    "seller_country": d.get("seller_country"), "seller_rating": d.get("seller_rating"),
                    "category": str(d.get("catalog_id") or ""),
                })
            except Exception:
                pass
            if sent >= limit or not should_notify(self.cfg, deal):
                continue
            if time.time() - (STATE.get("browser_notif_at") or 0) < 15:
                continue  # la page du flux est ouverte et notifie elle-même : pas de doublon macOS
            extra = f" · revente ~{est:.0f} € · marge {margin:+.0f} €" if est and margin is not None else ""
            price = f"{d['price']:.0f} €" if d["price"] is not None else "prix ?"
            self.notifier(("Bonne affaire · " if deal else "") + w.name,
                          f"{d['brand']} · {d['title']} · {price}{extra}",
                          url=d["url"], group=f"vinted-{d['id']}", fallback=self.cfg.get("mac_secours", "aucun"))
            sent += 1
        STATE["notified"] += sent
        if len(fresh) > sent and sent == limit and limit:
            self.log(f"  {len(fresh) - sent} autre(s) annonce(s) visibles dans le flux (notifications limitées à {limit})")
        if self.on_new:
            self.on_new()

    # -- une itération ----------------------------------------------------------
    def reload(self):
        rows = self.con.execute("SELECT * FROM trackers WHERE COALESCE(live,1)=1 AND COALESCE(active,1)=1 AND COALESCE(kind,'filter')='filter'").fetchall()
        fresh = {}
        for t in rows:
            old = self.watches.get(t["name"])
            if old and old.url == t["url"]:
                fresh[t["name"]] = old
                continue
            try:
                fresh[t["name"]] = Watch(t, resume_max_s=60 * float(self.cfg.get("direct_reprise_max_min", 30)))
            except ValueError as e:
                self.log(f"Filtre « {t['name']} » ignoré : {e}")
        if fresh != self.watches:
            self.intervals.clear()
            STATE["median_cycle_s"] = None
        self.watches, self.loaded_at = fresh, self.clock()
        STATE["filters"] = len(fresh)
        doms = sorted({w.domain for w in fresh.values()})
        STATE["active_domains"] = doms
        for d in doms:
            dstate(d)["filters"] = sum(1 for w in fresh.values() if w.domain == d)
        for d in list(STATE.get("domains", {})):
            if d not in doms:                     # site plus utilisé : son état ne pèse plus sur la santé
                del STATE["domains"][d]
                self.clients.pop(d, None)
        aggregate(self.clock())

    def step(self):
        self.cfg = T.load_config()
        if self.clock() - self.loaded_at > 10:
            self.reload()
        STATE["on"] = bool(self.watches)
        STATE["primed"] = sum(1 for w in self.watches.values() if w.primed)
        if not self.watches:
            return 2
        now = self.clock()
        aggregate(now)
        paused = {d for d in STATE.get("active_domains", [])
                  if (dstate(d)["backoff_until"] or 0) > now}
        if paused and len(paused) == len(STATE.get("active_domains", [])):
            # tous les sites en pause : on attend le premier qui reprend
            return min(5, min(dstate(d)["backoff_until"] for d in paused) - now)
        # Les filtres pas encore amorcés passent en priorité, sans alerte (hors sites en pause).
        pending = [w for w in self.watches.values() if not w.primed and w.domain not in paused]
        if pending:
            self.poll(pending[0], notify=False)
            return 0
        names = sorted(n for n, x in self.watches.items() if x.domain not in paused)
        if not names:
            return 1
        w = self.watches[names[self.gi % len(names)]]
        self.gi += 1
        t0 = self.clock()
        fresh = self.poll(w)
        if fresh:
            self.announce(w, fresh)
        STATE["last"] = self.clock()
        STATE["mode"] = "filtre par filtre"
        cl = self.clients.get(w.domain)
        gap = max((cl.delay if cl else 1.0) or 1.0,
                  self.cfg["direct_intervalle_filtre_s"] / len(names))
        STATE["cycle_s"] = STATE.get("median_cycle_s") or gap * len(self.watches)
        return max(0, gap - (self.clock() - t0))


def run(log, on_new=None, stop=None):
    """Boucle du flux direct : ne meurt jamais sur une exception ; s'arrête quand `stop` est levé."""
    feed = None
    while stop is None or not stop.is_set():
        try:
            if feed is None:
                feed = Feed(log, on_new=on_new)
            STATE["loop_beat"] = time.time()
            wait = feed.step()
            STATE["loop_beat"] = time.time()
            if stop is not None:
                stop.wait(wait)
            else:
                time.sleep(wait)
        except Exception as e:
            STATE["errors"] += 1
            STATE["last_error"] = f"{type(e).__name__}: {e}"[:160]
            log(f"Flux direct redémarré après une erreur : {e}")
            feed = None  # nouvelle connexion base + nouvelles sessions Vinted (le repère, lui, est en base)
            if stop is not None:
                stop.wait(5)
            else:
                time.sleep(5)
    if feed is not None:
        try:
            feed.con.close()
        except Exception:
            pass

