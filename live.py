"""
Flux direct.

Constat mesuré (déc. 2026) : pour un visiteur non connecté, Vinted rafraîchit ses résultats de recherche
par vagues, toutes les quelques minutes, quelle que soit la requête. Relire une même recherche chaque
seconde ne sert donc à rien. Le flux relit chaque filtre à tour de rôle (≈ 1 requête/s) pour capter
chaque vague dans les secondes qui suivent, et alerte aussitôt.

Ancienne approche (conservée pour mémoire) : une seule lecture du fil des nouveautés Vinted par seconde, comparée en local à TOUS les filtres.

1. Le fil global (toutes les nouvelles annonces, les plus récentes d'abord) est relu en boucle.
   S'il est arrivé plus de 96 annonces depuis la dernière lecture, les pages suivantes sont relues aussi.
2. Chaque nouvelle annonce est comparée en local à chaque filtre (mots, marque, taille, état, prix).
   Ajouter un filtre ne coûte donc aucune requête de plus.
3. Quand une annonce correspond à un filtre, la recherche exacte du filtre est relue une fois pour confirmer
   (catégorie, couleur… que l'annonce seule ne permet pas de vérifier). Seules les annonces confirmées
   déclenchent une alerte.
4. Les filtres « catégorie seule » (sans mot ni marque) ont leur propre lecture, sinon tout le fil global
   leur correspondrait.
"""
import json
import statistics
import subprocess
import time
import unicodedata

import tracker as T

STATE = {"on": False, "mode": "—", "delay": None, "filters": 0, "per_sec": None, "gaps": 0,
         "last": None, "confirms": 0, "requests": 0, "new_items": 0, "errors": 0,
         "last_error": None, "last_status": None, "last_request": None}
_est_cache = {}


# ---------------------------------------------------------------- estimations de revente

def estimates(con, tracker):
    """Prix de revente estimé, du plus fiable au moins fiable :
    ventes détectées de la marque > ventes du filtre > prix affichés de la marque > prix affichés du filtre.
    Une seule donnée suffit : le nombre est affiché pour juger la fiabilité."""
    c = _est_cache.get(tracker)
    if c and time.time() - c[0] < 30:
        return c[1]
    rows = con.execute("SELECT brand, price, status FROM items WHERE tracker=? AND price IS NOT NULL",
                       (tracker,)).fetchall()
    sold, listed = {}, {}
    for r in rows:
        bucket = sold if r["status"] == "sold" else listed if r["status"] in ("active", "reserved") else None
        if bucket is not None:
            bucket.setdefault(r["brand"], []).append(r["price"])
            bucket.setdefault("__all__", []).append(r["price"])
    est = {"sold": {k: (statistics.median(v), len(v)) for k, v in sold.items()},
           "listed": {k: (statistics.median(v), len(v)) for k, v in listed.items()}}
    _est_cache[tracker] = (time.time(), est)
    return est


def appraise(con, cfg, tracker, brand, price, total):
    """(prix de revente estimé, nb de données, source, marge, bonne affaire ?)"""
    est = estimates(con, tracker)
    # Toujours une estimation : on prend la source la plus solide disponible.
    # Une vente isolée est moins fiable que 50 prix affichés : les ventes ne passent devant qu'à partir de 3.
    cands = [("sold", brand, "ventes de la marque"), ("sold", "__all__", "ventes du filtre"),
             ("listed", brand, "prix affichés de la marque"), ("listed", "__all__", "prix affichés du filtre")]
    e = label = None
    for kind, key, lab in cands:
        x = est[kind].get(key)
        if x and (kind == "listed" or x[1] >= 3):
            e, label = x, lab
            break
    if e is None:
        for kind, key, lab in cands:
            x = est[kind].get(key)
            if x:
                e, label = x, lab
                break
    if e is None:
        return None, 0, None, None, False
    if price is None:
        return None, 0, None, None, False
    paid = total or price
    margin = e[0] - paid
    deal = margin >= cfg["alerte_marge_min_eur"] and margin >= paid * cfg["alerte_marge_min_pct"] / 100
    return e[0], e[1], label, margin, deal


def mac_notify(title, text, url=None):
    # Secours macOS : le clic direct est géré par la notification navigateur,
    # mais ce canal garantit une alerte même si Chrome n'a pas la permission.
    clean = lambda x: str(x).replace("\\", " ").replace('"', "'")[:220]
    try:
        subprocess.Popen(["osascript", "-e",
                          f'display notification "{clean(text)}" with title "{clean(title)}" sound name "Glass"'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


# ---------------------------------------------------------------- filtres en local

def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(s.replace("-", " ").replace("'", " ").split())


class Matcher:
    def __init__(self, t, con):
        self.name, self.url = t["name"], t["url"]
        self.domain, self.params = T.url_to_params(t["url"])
        p = self.params
        self.words = [w for w in norm(p.get("search_text", "")).split() if len(w) >= 2]

        def num(k):
            try:
                return float(str(p.get(k)).replace(",", "."))
            except (TypeError, ValueError):
                return None
        self.pmin, self.pmax = num("price_from"), num("price_to")
        attrs = {k[len("attribute_ids["):-1] for k in p if k.startswith("attribute_ids[")}
        self.has_brand = "brand" in attrs
        self.has_size = "size" in attrs
        self.has_status = "status" in attrs
        self.catalog = p.get("attribute_ids[catalog]")
        # Catégorie seule (ni mot, ni marque) : lecture dédiée de la catégorie
        self.group = "cat:" + self.catalog if (self.catalog and not self.words and not self.has_brand) else "global"
        self.learn(con)

    def learn(self, con):
        """Apprend, à partir des résultats exacts déjà collectés, les marques/tailles/états que le filtre accepte."""
        rows = con.execute("SELECT brand, size, condition FROM items WHERE tracker=?", (self.name,)).fetchall()
        self.brands = {norm(r["brand"]) for r in rows if r["brand"]} if self.has_brand else set()
        self.sizes = {norm(r["size"]) for r in rows if r["size"]} if self.has_size else set()
        self.conds = {norm(r["condition"]) for r in rows if r["condition"]} if self.has_status else set()
        self.learned_at = time.time()

    def match(self, d):
        price = d.get("price")
        if price is not None:
            if self.pmin is not None and price < self.pmin:
                return False
            if self.pmax is not None and price > self.pmax:
                return False
        if self.words:
            text = norm(f"{d.get('title')} {d.get('brand')}")
            if not any(w in text for w in self.words):
                return False
        if self.brands and norm(d.get("brand")) not in self.brands:
            return False
        if self.sizes and d.get("size") and norm(d.get("size")) not in self.sizes:
            return False
        if self.conds and d.get("condition") and norm(d.get("condition")) not in self.conds:
            return False
        return True


# ---------------------------------------------------------------- boucle

def run(log, on_new=None):
    while True:
        try:
            _run(log, on_new)
        except Exception as e:  # ne jamais laisser le flux direct mourir
            log(f"Flux direct redémarré après une erreur : {e}")
            time.sleep(5)


def _run(log, on_new=None):
    con = T.db()
    client = None
    matchers, loaded_at = {}, 0
    last_max = {}          # groupe -> plus grand identifiant déjà vu
    primed = set()         # filtres dont les résultats exacts ont été enregistrés sans alerte
    gi, last_err, window = 0, 0, []
    global_ok = True

    def fetch(params):
        # Le catalogue Vinted est mis en cache par URL. Un paramètre unique
        # force une lecture fraîche sans nécessiter de compte Vinted.
        params = dict(params)
        params["_live_refresh"] = str(time.time_ns())
        # Demande à Vinted la fenêtre des nouveautés plutôt que de réutiliser
        # une page de catalogue ancienne.
        params["new_since"] = int(time.time()) - 300
        STATE["requests"] += 1
        STATE["last_request"] = time.time()
        r = client.search(params)
        STATE["delay"] = client.delay
        STATE["last_status"] = r.status_code
        if r.status_code != 200:
            STATE["errors"] += 1
            STATE["last_error"] = f"HTTP {r.status_code}"
            return None
        return [it for it in (r.json() or {}).get("items") or [] if not it.get("promoted")]

    def confirm(m, cfg, notify=True):
        """Relit la recherche exacte du filtre ; enregistre et signale les annonces nouvelles."""
        params = dict(m.params, per_page=40, page=1)
        items = fetch(params)
        if items is None:
            return
        STATE["confirms"] += 1
        stamp = T.iso(T.now())
        fresh = []
        for it in items:
            try:
                d = T.parse_item(it, client.base)
            except (KeyError, TypeError, ValueError):
                continue
            # En mode direct, on publie une seule annonce par passage. Vinted
            # renvoie souvent plusieurs nouveautés dans la même réponse ; les
            # traiter toutes à la fois donne l'impression d'un lot. Les autres
            # restent dans la réponse et seront publiées au passage suivant.
            if notify:
                known = con.execute(
                    "SELECT 1 FROM items WHERE id=? AND tracker=?", (d["id"], m.name)
                ).fetchone()
                if known:
                    continue
                T.insert_item(con, m.name, m.domain, d, stamp, live=True)
                fresh.append(d)
                break
            if T.insert_item(con, m.name, m.domain, d, stamp, live=False):
                fresh.append(d)
        con.commit()
        if not notify or not fresh:
            return
        log(f"Direct « {m.name} » : {len(fresh)} nouvelle(s) annonce(s)")
        STATE["last_new"] = time.time()
        STATE["new_items"] += len(fresh)
        mode = cfg.get("notif_mac", "toutes")
        for d in fresh:
            est, n, scope, margin, deal = appraise(con, cfg, m.name, d["brand"], d["price"], d.get("total"))
            if mode == "toutes" or (mode == "affaires" and deal):
                extra = f" · revente ~{est:.0f} € ({n} {scope}) · marge {margin:+.0f} €" if est else ""
                mac_notify(("Bonne affaire · " if deal else "") + m.name,
                           f"{d['brand']} · {d['title']} · {d['price']:.0f} €{extra}")
        if on_new:
            on_new()

    while True:
        cfg = T.load_config()
        try:
            # (Re)charge les filtres actifs toutes les 10 s, réapprend leurs critères toutes les 5 min
            if time.time() - loaded_at > 10:
                rows = con.execute("SELECT * FROM trackers WHERE COALESCE(live,1)=1").fetchall()
                fresh_m = {}
                for t in rows:
                    old = matchers.get(t["name"])
                    if old and old.url == t["url"]:
                        if time.time() - old.learned_at > 300:
                            old.learn(con)
                        fresh_m[t["name"]] = old
                    else:
                        try:
                            fresh_m[t["name"]] = Matcher(t, con)
                        except ValueError:
                            pass
                matchers, loaded_at = fresh_m, time.time()
                STATE["filters"] = len(matchers)
            STATE["on"] = bool(matchers)
            if not matchers:
                time.sleep(2)
                continue
            if client is None:
                domain = next(iter(matchers.values())).domain
                client = T.Vinted(domain, dict(cfg, pause_min_s=cfg["direct_pause_s"]))
            client.cfg["pause_min_s"] = cfg["direct_pause_s"]

            # Nouveaux filtres : on enregistre leurs résultats actuels sans alerter
            for m in matchers.values():
                if m.name not in primed:
                    confirm(m, cfg, notify=False)
                    m.learn(con)
                    primed.add(m.name)

            # Chaque filtre relu à tour de rôle, au rythme que Vinted tolère (≈ 1 requête/s).
            # Vinted rafraîchit ses résultats par vagues toutes les quelques minutes : chaque vague est
            # captée en (nombre de filtres × rythme) secondes au plus.
            names = sorted(matchers)
            m = matchers[names[gi % len(names)]]
            gi += 1
            before = STATE["confirms"]
            confirm(m, cfg)
            now_t = time.time()
            STATE["last"] = now_t
            STATE["mode"] = "filtre par filtre"
            STATE["cycle_s"] = len(names) * (client.delay or 1.0)
        except Exception as e:
            STATE["errors"] += 1
            STATE["last_error"] = str(e)
            if time.time() - last_err > 60:
                log(f"Flux direct : {e}")
                last_err = time.time()
            time.sleep(3)
