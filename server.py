#!/usr/bin/env python3
"""
Vinted Tracker : site local.
Lance `python3 server.py` puis ouvre http://localhost:8765
La collecte et la vérification tournent en arrière-plan tant que le site est lancé.
"""
import collections
import html
import json
import math
import os
import re
import sqlite3
import statistics
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tracker as T  # noqa: E402
import live as L  # noqa: E402
import discovery as D  # noqa: E402
import pepites as P  # noqa: E402
import niches as N  # noqa: E402
import market_sales as MS
import marche as MK  # noqa: E402
import seller_pool  # noqa: E402
import filtres as F  # noqa: E402
import bots as B  # noqa: E402
import ui_filtres as UF  # noqa: E402
import ui_opportunites as UO  # noqa: E402
import carnet as ledger
import daily as DAILY
import ui_dashboard as UD  # noqa: E402
import orders as ORD  # noqa: E402
import ui_achat as UA  # noqa: E402
import ui_settings as US  # noqa: E402
import marques as M  # noqa: E402
import scans as SC  # noqa: E402
import ui_scan as UX  # noqa: E402
import routes_opportunites as RO  # noqa: E402
from purchase.api import handle_purchase_api  # noqa: E402
from purchase.worker import worker_loop as purchase_worker_loop  # noqa: E402
from purchase import connect as purchase_connect  # noqa: E402
from purchase.db import insert as purchase_insert, now_iso as purchase_now_iso  # noqa: E402
from purchase.api import _client_payload as purchase_client_payload  # noqa: E402

PORT = 8765
LOGS = collections.deque(maxlen=300)
STATE = {"running": False, "last_end": None, "next": None}
WAKE = threading.Event()
STARTED_AT = time.time()
PURCHASE_CONNECT = purchase_connect


def _save_connected(client_id, state):
    """Session détectée dans la fenêtre Chrome : chiffrée et enregistrée tout de suite."""
    con = T.db()
    try:
        purchase_connect.save_session(con, client_id, state)
    finally:
        con.close()


purchase_connect.ON_READY = _save_connected


def log(msg):
    line = f"[{datetime.now().strftime('%d/%m %H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOGS.append(line)


T.log = log


# ================================================================ travail en fond

def worker(stop=None):
    """Analyse des ventes (collecte + vérification), en boucle. `stop` : threading.Event pour l'arrêter."""
    stop = stop or threading.Event()
    if T.load_config().get("diag_au_demarrage", True):
        try:
            con = T.db()
            row = con.execute(f"SELECT url FROM trackers WHERE {T.FILTER_SQL} LIMIT 1").fetchone()
            con.close()
            T.diag(T.load_config(), row["url"] if row else None)
        except Exception as e:
            log(f"Diagnostic impossible : {e}")
    while not stop.is_set():
        cfg = T.load_config()
        STATE["running"] = True
        STATE["analysis_beat"] = time.time()
        con = None
        try:
            con = T.db()
            live_count = con.execute(
                f"SELECT COUNT(*) FROM trackers WHERE COALESCE(live,1)=1 AND COALESCE(active,1)=1 AND {T.FILTER_SQL}"
            ).fetchone()[0]
            if con.execute(f"SELECT COUNT(*) FROM trackers WHERE COALESCE(active,1)=1 AND {T.FILTER_SQL}").fetchone()[0]:
                # Le flux direct reste indépendant, mais l'analyse classique
                # doit continuer : c'est elle qui vérifie les disparitions et
                # détecte les ventes. Elle est lancée une fois par cycle afin
                # de limiter la pression sur Vinted.
                if live_count:
                    log("Analyse ventes démarrée en parallèle du flux direct")
                else:
                    log("Analyse démarrée")
                T.collect(con, cfg)
                T.check(con, cfg)
                log("Analyse terminée")
        except Exception as e:
            log(f"Erreur d'analyse : {e}")
        finally:
            if con is not None:
                con.close()
            STATE["running"] = False
            STATE["last_end"] = time.time()
            STATE["cycles"] = STATE.get("cycles", 0) + 1
        wait = cfg["intervalle_cycle_minutes"] * 60
        STATE["next"] = time.time() + wait
        end = time.time() + wait
        while not stop.is_set() and time.time() < end:   # réveil immédiat sur « Analyser maintenant » ou arrêt
            if WAKE.wait(min(1.0, max(0.0, end - time.time()))):
                break
            STATE["analysis_beat"] = time.time()
        WAKE.clear()


def exploration_worker(stop):
    """Explore hors filtres sans attendre la fin de l'analyse lourde des ventes."""
    while not stop.is_set():
        con = None
        try:
            cfg = T.load_config()
            con = T.db()
            result = D.run_once(con, cfg)
            if result.get("ran"):
                if result.get("error"):
                    log(f"Exploration « {result.get('query')} » : {result['error']}")
                else:
                    log(f"Exploration « {result.get('query')} » : {result.get('new', 0)} nouvelle(s)")
        except Exception as e:
            log(f"Erreur d'exploration : {e}")
        finally:
            if con is not None:
                con.close()
        # Le prochain tour respecte le cooldown de discovery.py ; ce réveil
        # court permet de reprendre rapidement après une modification de config.
        stop.wait(min(10, max(1, int(T.load_config().get("exploration_pause_s", 20)))))


def pepite_worker(stop, factory=None):
    """Marques de niche · marques peu connues à forte demande. Une action par tour, à rythme lent (pepites.py)."""
    next_pool = 0
    while not stop.is_set():
        con = None
        try:
            cfg = T.load_config()
            con = T.db()
            if time.monotonic() >= next_pool:
                next_pool = time.monotonic() + 1800
                P.ensure(con)
                N.refresh_pool(con, cfg, FilterBrands(con))
                # Le magasin de références doit fonctionner même si personne ne consulte le site.
                P.ranking(con, cfg)
            res = P.run_once(con, cfg, factory=factory)
            if res.get("error"):
                log(f"Marques de niche · {res['error']} (pause)")
            elif res.get("action") in ("mesure", "identite"):
                verdict = {"grand_public": "grand public, exclue", "observation": "mise en observation",
                           "trop_bon_marche": "trop bon marché, exclue", "confidentielle": "trop confidentielle",
                           "introuvable": "introuvable", "non_reference": "inconnue du catalogue Vinted, exclue",
                           "boutique": "boutique, exclue", "contrefacon": "contrefaçon ou dropshipping, exclue", "candidat": "marque officielle, à mesurer"
                           }.get(res["status"], res["status"])
                offre = f" {res['supply']} annonces sur Vinted" if res.get("supply") is not None else ""
                why = f" ({res['reason']})" if res.get("reason") else ""
                log(f"Marques de niche · « {res['brand']} »{offre} → {verdict}{why}")
            elif res.get("action") == "vendeurs":
                log(f"Marques de niche · vendeurs de « {res['brand']} » p.{res['page']} → {res['new']} nouveau(x) vendeur(s)")
            elif res.get("action") == "dressing":
                log(f"Marques de niche · dressing de {res['seller'] or 'un vendeur'} → {res['brands']} marque(s), "
                    f"{res['new']} nouvelle(s)")
            elif res.get("action") == "verification_marque":
                log(f"Marques de niche · « {res['brand']} » vérifiée en {res['pages']} page(s) : {res['present']} en vente "
                    f"sans requête, {res['checked']} page(s) d'annonce ouverte(s)")
            elif res.get("action") == "decouverte" and res.get("new"):
                log(f"Marques de niche · recherche « {res['query']} » p.{res['page']} → {res['new']} nouvelle(s) marque(s) "
                    f"({', '.join(res['brands'])}{'…' if res['new'] > len(res['brands']) else ''})")
            elif res.get("action") == "verification" and res.get("checked"):
                log("Marques de niche · " + ", ".join(f"{k} {v}" for k, v in sorted(res["result"].items())))
        except Exception as e:
            log(f"Erreur pépites : {e}")
        finally:
            if con is not None:
                con.close()
        stop.wait(min(10, max(1, float(T.load_config().get("pepite_pause_s", 45)))))


def marche_worker(stop, factory=None):
    """Rythme réel des vendeurs et vitesse de vente des catégories : une requête par tour (marche.py)."""
    while not stop.is_set():
        con = None
        try:
            cfg = T.load_config()
            con = T.db()
            res = MK.run_once(con, cfg, factory=factory)
            if res.get("error"):
                log(f"Marché : {res['error']} (pause)")
            elif res.get("action") == "vendeur" and res.get("rate") is not None:
                log(f"Marché · {res['seller']} : {res['rate']:.1f} vente(s) par jour ({res['given']} au total)")
            elif res.get("action") == "dressing":
                log(f"Marché · dressing de {res['seller']} lu ({res['items']} annonces)")
        except Exception as e:
            log(f"Erreur marché : {e}")
        finally:
            if con is not None:
                con.close()
        stop.wait(min(5, max(1, float(T.load_config().get("marche_pause_s", 15)))))


def scan_worker(stop, factory=None):
    """Scans de catégorie et traces vendeur : une action par tour, file et rythme séparés (scans.py).
    Les pages Scan et Traces ne sont plus au menu : la file est arrêtée sauf si `scans_actifs` vaut true."""
    while not stop.is_set():
        con = None
        try:
            cfg = T.load_config()
            if not cfg.get("scans_actifs", False):
                stop.wait(60)
                continue
            con = T.db()
            res = SC.run_once(con, cfg, factory=factory)
            if res.get("error"):
                log(f"Scans : {res['error']} (pause)")
            elif res.get("action") == "scan" and (res.get("new") or res.get("missing")):
                log(f"Scan « {res['scan']} » ({res['slice'].split('|')[0][4:]}) : {res['new']} nouvelle(s), "
                    f"{res['missing']} disparue(s) à vérifier")
            elif res.get("action") == "trace":
                log(f"Trace {res.get('seller')} : {res.get('new', 0)} nouvelle(s) annonce(s), {res.get('events', 0)} changement(s)")
            elif res.get("action") == "verification" and res.get("checked"):
                log("Scans et traces : " + ", ".join(f"{k} {v}" for k, v in sorted(res["result"].items())))
        except Exception as e:
            log(f"Erreur scans : {e}")
        finally:
            if con is not None:
                con.close()
        stop.wait(min(10, max(1, float(T.load_config().get("scan_pause_s", 20)))))


class Background:
    """Analyse des ventes + flux direct, supervisés : un fil qui meurt est relancé (et compté), un fil figé
    est signalé dans /api/health. `start()` après un redémarrage reprend où les données s'étaient arrêtées
    (repère du flux direct enregistré, annonces suivies en base)."""

    def __init__(self, check_every=5.0):
        self.stop_event = threading.Event()
        self.check_every = check_every
        self.threads = {}
        self.targets = {"analysis": lambda: worker(self.stop_event),
                        "live": lambda: L.run(log, stop=self.stop_event),
                        "exploration": lambda: exploration_worker(self.stop_event),
                        "pepites": lambda: pepite_worker(self.stop_event),
                        "purchase": lambda: purchase_worker_loop(log, self.stop_event),
                        "scans": lambda: scan_worker(self.stop_event),
                        "marche": lambda: marche_worker(self.stop_event),
                        "seller_pool": lambda: seller_pool.worker(self.stop_event, log)}
        # Un compteur par fil : un fil ajouté plus tard ne doit jamais faire planter le superviseur.
        self.restarts = {name: 0 for name in self.targets}

    def _spawn(self, name):
        def run():
            try:
                self.targets[name]()
            except BaseException as e:      # même SystemExit : le superviseur relancera
                log(f"Fil « {name} » arrêté : {type(e).__name__}: {e}")
        t = threading.Thread(target=run, name=name, daemon=True)
        self.threads[name] = t
        t.start()

    def start(self):
        self.stop_event.clear()
        STATE["started_at"] = time.time()
        log("Flux direct démarré")
        for name in self.targets:
            self._spawn(name)
        self.sup = threading.Thread(target=self._supervise, name="supervisor", daemon=True)
        self.sup.start()
        BACKGROUND[0] = self
        return self

    def _supervise(self):
        while not self.stop_event.wait(self.check_every):
            for name, t in list(self.threads.items()):
                if not t.is_alive() and not self.stop_event.is_set():
                    self.restarts[name] = self.restarts.get(name, 0) + 1
                    log(f"Fil « {name} » relancé automatiquement ({self.restarts[name]} fois)")
                    self._spawn(name)

    def stop(self, timeout=10):
        self.stop_event.set()
        WAKE.set()
        for t in list(self.threads.values()) + [getattr(self, "sup", None)]:
            if t is not None:
                t.join(timeout)

    def status(self, now=None):
        now = now or time.time()
        cycle = T.load_config()["intervalle_cycle_minutes"] * 60
        live_beat = L.STATE.get("loop_beat")
        live_stall = max(120, 5 * (L.STATE.get("cycle_s") or 10), (L.STATE.get("backoff_until") or 0) - now + 30)
        a_beat = STATE.get("analysis_beat")
        return {
            "analysis": {"alive": self.threads.get("analysis") is not None and self.threads["analysis"].is_alive(),
                         "restarts": self.restarts["analysis"], "cycles": STATE.get("cycles", 0),
                         "running": STATE["running"], "last_end": STATE.get("last_end"),
                         # une analyse peut durer (300 vérifications) : figée = aucun signe de vie depuis 2 cycles
                         "stalled": bool(a_beat and now - a_beat > max(900, 2 * cycle))},
            "live": {"alive": self.threads.get("live") is not None and self.threads["live"].is_alive(),
                     "restarts": self.restarts["live"], "last_beat": live_beat,
                     "stalled": bool(live_beat and now - live_beat > live_stall)},
            **{name: {"alive": self.threads.get(name) is not None and self.threads[name].is_alive(),
                      "restarts": self.restarts.get(name, 0)} for name in ("exploration", "pepites", "purchase", "scans", "marche", "seller_pool")},
        }


BACKGROUND = [None]


# ================================================================ données

def esc(x):
    return html.escape(str(x)) if x is not None else ""


def eur(x):
    return "—" if x is None else f"{x:,.2f} €".replace(",", " ").replace(".", ",")


def pct(x):
    return "—" if x is None else f"{x*100:.1f} %".replace(".", ",")


def duration(days):
    if days is None:
        return "—"
    mins = days * 1440
    if mins < 60:
        return f"{max(1, round(mins))} min"
    if mins < 1440:
        return f"{mins/60:.0f} h"
    hours = round(days * 24)
    d, h = divmod(hours, 24)
    return f"{d} j {h} h" if h else f"{d} j"


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


NICHE_STOP = {"pull", "sweat", "veste", "homme", "femme", "taille", "neuf", "bon", "état",
              "avec", "sans", "pour", "les", "des", "une", "the", "and", "xl", "xxl", "l", "m", "s"}
PRODUCT_TYPES = ("doudoune", "manteau", "blouson", "veste", "parka", "gilet", "cardigan", "polo",
                 "chemise", "pull", "sweat", "hoodie", "tshirt", "t-shirt", "jean", "pantalon",
                 "short", "robe", "jupe", "sac", "bottes", "chaussures", "baskets", "derbies")
PRODUCT_DETAIL_STOP = NICHE_STOP | {"ralph", "lauren", "polo", "moncler", "schott", "barbour", "lacoste"}
# Un détail n'est retenu que s'il aide réellement à identifier une niche
# recherchable : modèle, ligne, matière ou construction. Les couleurs, tailles,
# états et adjectifs vagues sont volontairement exclus.
PRODUCT_DETAILS = {"maya", "bady", "badia", "everest", "grenoble", "armstrong", "wax", "ciré", "cuir",
                   "laine", "cachemire", "soie", "fourrure", "vintage", "militaire", "camionneur",
                   "teddy", "matelassé", "shearling", "bomber", "trench", "marin", "workwear"}
SEX_TERMS = ("homme", "femme", "garçon", "fille", "enfant", "bébé", "unisex", "unisexe")
SEMANTIC_WORDS = set(PRODUCT_TYPES) | PRODUCT_DETAILS | set(SEX_TERMS)
PRODUCT_PATTERN = re.compile(r"(?<![a-z])(?=(" + "|".join(map(re.escape, PRODUCT_TYPES)) + r")(?![a-z]))")
SEX_PATTERN = re.compile(r"(?<![a-z])(?=(" + "|".join(map(re.escape, SEX_TERMS)) + r")(?![a-z]))")


def title_terms(title, pattern, priority):
    matches = set(pattern.findall(title))
    return [term for term in priority if term in matches]


class FilterBrands:
    """Marques déjà ciblées par tes filtres : identifiant de marque dans l'URL, ou nom de la marque dans le nom
    ou le texte de recherche du filtre (mot entier : « lee » n'exclut pas « fleece »)."""

    def __init__(self, con):
        self.keys, self.corpus = set(), []
        self.matches = {}
        labels = {}
        try:
            labels = F.labels(con, "brand")
        except Exception:
            pass
        for t in con.execute("SELECT name, url FROM trackers WHERE name NOT LIKE '\\_\\_%' ESCAPE '\\'").fetchall():
            text = (t["name"] or "").lower()
            try:
                c = F.criteria_from_url(t["url"])
                text += " " + (c.get("search_text") or "").lower()
                for bid in c.get("brand") or []:
                    if labels.get(str(bid)):
                        self.keys.add(P.norm(labels[str(bid)]))
                    for r in con.execute("SELECT DISTINCT brand FROM items WHERE brand_id=?", (int(bid),)):
                        self.keys.add(P.norm(r[0]))
            except (TypeError, ValueError):
                pass
            self.corpus.append(" " + re.sub(r"[^\w&'’-]+", " ", text) + " ")

    def __contains__(self, brand):
        if brand not in self.matches:
            self.matches[brand] = self.matches_brand(brand)
        return self.matches[brand]

    def matches_brand(self, brand):
        key = P.norm(brand)
        if not key or key in self.keys:
            return bool(key)
        needle = " " + re.sub(r"[^\w&'’-]+", " ", key) + " "
        if any(needle in c for c in self.corpus):
            return True
        # Même famille : « Barbour International » quand un filtre cible « barbour ».
        words = key.split()
        if len(words) >= 2 and len(words[0]) >= 5:
            head = " " + words[0] + " "
            return any(head in c for c in self.corpus) or any(k.split()[0] == words[0] for k in self.keys if k)
        return False


def big_brands(con, cfg=None):
    """Marques grand public : liste `marques_grand_public` + marques mesurées au-dessus de pepite_offre_max."""
    cfg = cfg or T.load_config()
    out = set(P.mainstream(cfg))
    try:
        P.ensure(con)
        out |= {r[0] for r in con.execute("SELECT key FROM pep_brands WHERE status='grand_public'")}
    except Exception:
        pass
    return out


def prix_min(cfg=None):
    """Prix médian minimum pour qu'une niche ou une marque soit proposée : en dessous, pas de bénéfice possible."""
    return float((cfg or T.load_config()).get("opportunite_prix_min", 25))


def opportunity_rows(con, limit=30, cfg=None, include_big=False):
    """Classe les niches observées localement, sans prétendre extrapoler tout Vinted.

    Le score favorise une demande mesurée (vendues / toutes les annonces
    observées), un délai court et un volume suffisant. Les actives restent dans
    le dénominateur : une niche avec beaucoup d'offre ne peut pas dominer.
    """
    pmin = prix_min(cfg)
    big = set() if include_big else big_brands(con, cfg)
    mine = FilterBrands(con)
    rows = con.execute("SELECT title, brand, price, status, first_seen, sold_at, tracker FROM items").fetchall()
    groups = collections.defaultdict(list)
    for r in rows:
        brand = (r["brand"] or "Sans marque").strip()
        if P.norm(brand) in big:
            continue  # objectif : des marques moins connues (lien « afficher les grandes marques » sur la page)
        if brand not in mine and brand.lower() != "sans marque":
            groups[("marque", brand)].append(r)   # une marque déjà dans tes filtres n'est pas une découverte
        words = re.findall(r"[A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9'-]{2,}", (r["title"] or "").lower())
        for word in dict.fromkeys(words):
            if word in NICHE_STOP or word.isdigit() or word not in SEMANTIC_WORDS:
                continue
            groups[("mot", word)].append(r)
    out = []
    for (kind, name), rs in groups.items():
        sold = [r for r in rs if r["status"] == "sold"]
        if len(sold) < 2 or len(rs) < 10:
            continue
        days = [(T.parse_iso(r["sold_at"]) - T.parse_iso(r["first_seen"])).total_seconds() / 86400
                for r in sold if r["sold_at"]]
        # Lissage bayésien : 3 ventes sur 3 fermées ne doivent pas être
        # présentées comme plus solides que 60 ventes sur 80 fermées.
        rate = (len(sold) + 1) / (len(rs) + 2)
        speed = 1 / (1 + (med(days) or 30) / 7)
        volume = min(1, math.log1p(len(sold)) / math.log1p(30))
        score = round(100 * rate * speed * volume)
        prices = [r["price"] for r in sold if r["price"] is not None]
        if med(prices) is None or med(prices) < pmin:
            continue  # se vend, mais trop bon marché pour dégager un bénéfice
        out.append({"kind": kind, "name": name, "total": len(rs), "closed": len(rs), "sold": len(sold),
                    "active": sum(r["status"] == "active" for r in rs), "rate": rate, "days": med(days),
                    "price": med(prices), "score": score,
                    "tracker": next((r["tracker"] for r in rs if r["tracker"]), None)})
    out.sort(key=lambda x: (x["score"], x["sold"], x["rate"]), reverse=True)
    return out[:limit]


NICHE_WINDOW_DAYS = N.WINDOW.days


# Les pages partagent les mêmes calculs. Une seule reconstruction par tableau,
# et l'ancienne version reste consultable pendant son actualisation.
class Summary:
    def __init__(self, build, kind):
        self.build, self.kind = build, kind
        self.lock = threading.Lock()
        self.current = None
        self.used = 0

    def invalidate(self):
        with self.lock:
            self.current = None

    def get(self, con, cfg, warm=False):
        if not summaries_enabled:
            return self.build(con, cfg)
        now = time.monotonic()
        if not warm:
            self.used = now
        trackers = tuple(tuple(r) for r in con.execute(
            "SELECT name,url,created_at,meta,active FROM trackers WHERE coalesce(kind,'filter')=? ORDER BY name",
            (self.kind,)))
        key = (T.DB_PATH, datetime.now().date(), trackers, cfg)
        def valid():
            cached = self.current
            if cached and cached[0] == key and time.monotonic()-cached[1] < (35 if warm else 75):
                return cached
        cached = valid()
        if cached:
            return cached[2]
        with self.lock:
            cached = valid()
            if cached:
                return cached[2]
            value = self.build(con, cfg)
            self.current = (key, time.monotonic(), value)
            return value


summaries_enabled = False


def _ranking(con, cfg):
    return N.rank(con, cfg, FilterBrands(con), big_brands(con, cfg))


def _overview(con, cfg):
    return {n: tracker_data(con, n, cfg, overview=True)
            for (n,) in con.execute(f"SELECT name FROM trackers WHERE {T.FILTER_SQL} ORDER BY name")}


def _discovery(con, cfg):
    mine, big = FilterBrands(con), big_brands(con, cfg)
    return N.related(con, cfg, mine, big), N.outside(con, mine)


discovery_lists = Summary(_discovery, "filter")
ranking = Summary(_ranking, "filter")
overview_stats = Summary(_overview, "filter")
scan_history = Summary(RO.history, "scan")
category_stats = Summary(lambda con, cfg: MK.categories(con, cfg, 14), "filter")


def warm_summaries(stop):
    first = True
    while not stop.is_set():
        for summary in (ranking, discovery_lists, overview_stats, category_stats, scan_history):
            if stop.is_set():
                return
            if not first and summary is scan_history and time.monotonic() - summary.used > 300:
                continue
            try:
                con = T.db()
                try:
                    if summary is ranking:
                        MS.index(con, warm=True)
                    summary.get(con, T.load_config(), warm=True)
                finally:
                    con.close()
            except Exception as exc:
                log(f"Préparation des statistiques : {exc}")
        first = False
        stop.wait(40)


def niche_results(con, cfg, include_big=False):
    if include_big:
        P.ensure(con)
        return N.rank(con, cfg, FilterBrands(con), set())
    return ranking.get(con, cfg)


def pieces(con, cfg, *, seller=None, brand="", days=30):
    if seller or brand:
        return MS.pieces(con, cfg, (), (), seller=seller, brand=brand, days=days)
    return MS.pieces(con, cfg, FilterBrands(con), big_brands(con, cfg), days=days)


def niche_data(con, cfg):
    rows = niche_results(con, cfg)
    sources, outside = discovery_lists.get(con, cfg)
    requests = [dict(r) for r in con.execute("""SELECT name, status FROM pep_brands
                WHERE requested_at IS NOT NULL ORDER BY requested_at DESC LIMIT 20""")]
    return dict(rows=rows, sources=sources, favorites=sorted(SC.fav_keys(con, "niche")),
                outside=outside, requests=requests,
                updated=P._meta(con, "outside_at"), last=P.STATE.get("last_at"),
                paused=P.STATE["next_at"] if str(P.STATE.get("last_error") or "").startswith("HTTP")
                and P.STATE["next_at"] > time.time() else None, running=bool(BACKGROUND[0] and
                    BACKGROUND[0].threads.get("pepites") and BACKGROUND[0].threads["pepites"].is_alive()),
                coef=float(cfg.get("niche_objectif_coef", 2)), shipping=float(cfg.get("niche_livraison_eur", 0)),
                minimum=prix_min(cfg))


def page_niches(con, cfg):
    return layout(con, "__niches", "Marques de niche", UO.render(niche_data(con, cfg)))


def product_trend_rows(con, cfg=None, limit=30, include_big=False, *, watch=False):
    """Résultats de vente, une niche par marque et par niveau."""
    rows = niche_results(con, cfg or T.load_config(), include_big)
    by_stage = {"confirmed": {}, "early": {}}
    for r in rows:
        if r["stage"] in by_stage:
            by_stage[r["stage"]].setdefault(r["brand_key"], r)
    confirmed, early = (list(group.values())[:limit] for group in by_stage.values())
    if watch is None:
        return confirmed, early
    return early if watch else confirmed


def category_trend_rows(con, limit=12, cfg=None):
    """Signaux de tendance récents par catégorie et public.

    La fenêtre glissante évite qu'un vieux stock domine le diagnostic « en ce
    moment ». Aucun pourcentage n'est présenté comme une part de marché.
    """
    cutoff = T.iso(T.now() - timedelta(days=7))
    rows = con.execute("""SELECT title, price, status, first_seen, sold_at FROM items
                         WHERE first_seen >= ? OR (status='sold' AND sold_at >= ?)""",
                       (cutoff, cutoff)).fetchall()
    groups = collections.defaultdict(list)
    for r in rows:
        title = (r["title"] or "").lower()
        typ = next(iter(title_terms(title, PRODUCT_PATTERN, PRODUCT_TYPES)), None)
        if not typ:
            continue
        sex = next(iter(title_terms(title, SEX_PATTERN, SEX_TERMS)), "mixte")
        groups[(typ, sex)].append(r)
    out = []
    for (typ, sex), rs in groups.items():
        sold = [r for r in rs if r["status"] == "sold"]
        if len(rs) < 20 or len(sold) < 3:
            continue
        days = []
        for r in sold:
            try:
                if r["sold_at"] and r["first_seen"]:
                    days.append((T.parse_iso(r["sold_at"]) - T.parse_iso(r["first_seen"])).total_seconds() / 86400)
            except (TypeError, ValueError, OverflowError):
                pass
        prices = [r["price"] for r in sold if r["price"] is not None]
        if med(prices) is None or med(prices) < prix_min(cfg):
            continue  # catégorie trop bon marché pour revendre avec bénéfice
        rate = (len(sold) + 1) / (len(rs) + 2)
        out.append({"name": f"{typ} · {sex}", "type": typ, "sex": sex, "sold": len(sold),
                    "observed": len(rs), "rate": rate, "days": med(days), "price": med(prices)})
    return sorted(out, key=lambda x: (x["rate"], x["sold"], -x["observed"]), reverse=True)[:limit]


def discovery_candidates(con, limit=12, cfg=None, include_big=False):
    """Pistes inédites découvertes hors des filtres, sans les vendre comme des faits.

    Le signal est une combinaison d'offre observée, favoris moyens et prix
    affiché. Il sert à proposer une nouvelle recherche ; il n'entre jamais dans
    le taux de vente tant qu'une disparition n'a pas été vérifiée.
    """
    mine = FilterBrands(con)   # marques déjà ciblées par tes filtres : pas des découvertes
    rows = con.execute("""SELECT brand, title, price, favs, seller_id, condition FROM items
                         WHERE tracker='__exploration__' AND status='active'""").fetchall()
    big = set() if include_big else big_brands(con, cfg)
    rows = [r for r in rows if P.norm(r["brand"]) not in big]
    # Filtres anti-bruit avant d'afficher une piste : marques exclues par le moteur des pépites (contrefaçon,
    # boutique, générique…), noms qui imitent une grande marque, annonces clonées, prix identiques,
    # un vendeur qui porte la marque à lui seul.
    cfg_ = cfg or T.load_config()
    try:
        P.ensure(con)
        banned = {r[0] for r in con.execute(f"SELECT key FROM pep_brands WHERE status IN ({','.join('?' * len(P.EXCLUES))})",
                                              P.EXCLUES)}
    except Exception:
        banned = set()
    by_brand = collections.defaultdict(list)
    for r in rows:
        by_brand[(r["brand"] or "").strip()].append(r)
    cote = P.cote_marques(con, cfg_)
    verdict = {}

    def bad(brand):
        """Exclue, imitation, annonces clonées, prix identiques ou un vendeur dominant (calculé une fois)."""
        if brand not in verdict:
            rs, key = by_brand.get(brand, []), P.norm(brand)
            sample = [{"title": r["title"], "price": r["price"], "nwt": P.is_nwt(r["condition"])} for r in rs]
            sellers = collections.Counter(r["seller_id"] for r in rs if r["seller_id"])
            verdict[brand] = bool(key in banned or P.filtre_nom(brand, cfg_) or P.imitation(brand, cfg_)
                                  or P.suspect(sample, cfg_, brand, cote)
                                  or (len(rs) >= 8 and sellers and sellers.most_common(1)[0][1] > 0.25 * len(rs)))
        return verdict[brand]

    groups = collections.defaultdict(list)
    for r in rows:
        brand = (r["brand"] or "Sans marque").strip()
        if brand.lower() == "sans marque" or brand in mine:
            continue
        title = (r["title"] or "").lower()
        typ = next(iter(title_terms(title, PRODUCT_PATTERN, PRODUCT_TYPES)), None)
        # Pas de recommandation vague « article » : une piste doit être
        # directement transformable en recherche Vinted.
        if not typ:
            continue
        groups[(brand, typ)].append(r)
    out = []
    for (brand, typ), rs in groups.items():
        if len(rs) < 10 or bad(brand):
            continue
        prices = [float(r["price"]) for r in rs if r["price"] is not None]
        if med(prices) is None or med(prices) < prix_min(cfg):
            continue  # prix affichés trop bas : pas de bénéfice possible
        favs = [int(r["favs"]) for r in rs if r["favs"] is not None]
        # Une découverte doit avoir un minimum de profondeur avant d'être
        # proposée à quelqu'un qui débute : une ou deux annonces ne suffisent
        # pas pour justifier un nouveau filtre.
        if len(rs) < 10:
            continue
        avg_favs = statistics.mean(favs) if favs else 0
        # Le volume évite de faire remonter une annonce isolée ; les favoris
        # donnent un signal d'intérêt, sans être assimilés à une vente.
        score = round(min(100, 40 * min(1, len(rs) / 20) +
                          60 * min(1, avg_favs / 40)))
        out.append({"brand": brand, "type": typ, "count": len(rs), "avg_favs": avg_favs,
                    "price": med(prices), "score": score})
    # Équilibre des catégories : sacs et accessoires comptent moins, et un même type de produit ne prend pas
    # plus d'un quart des pistes (les sacs à main noyaient les vêtements).
    for o in out:
        o["rank"] = o["score"] * (0.5 if o["type"] in P.TYPES_SECONDAIRES else 1.0)
    out.sort(key=lambda x: (x["rank"], x["avg_favs"], x["count"]), reverse=True)
    cap, per_type, kept = max(2, limit // 4), collections.Counter(), []
    for o in out:
        if per_type[o["type"]] >= cap:
            continue
        per_type[o["type"]] += 1
        kept.append(o)
    return kept[:limit]


def days_between(a, b):
    return (T.parse_iso(b) - T.parse_iso(a)).total_seconds() / 86400


BANDS = (0, 15, 30, 50, 80, 120, 200)


def group_rows(groups):
    out = []
    for key, rs in groups.items():
        sold = [r for r in rs if r["status"] == "sold"]
        out.append({"key": key, "total": len(rs), "sold": len(sold), "rate": len(sold) / len(rs) if rs else 0,
                    "median_price": med([r["price"] for r in sold]),
                    "median_days": med([days_between(r["first_seen"], r["sold_at"]) for r in sold if r["sold_at"]])})
    return out


def price_bands(rows):
    """Taux de vente par tranche de prix affiché : où se trouve le prix qui part vite."""
    groups = collections.OrderedDict()
    for lo, hi in zip(BANDS, BANDS[1:] + (None,)):
        groups[f"{lo}–{hi} €" if hi else f"{lo} € et +"] = []
    keys = list(groups)
    for r in rows:
        if r["price"] is None:
            continue
        i = sum(1 for b in BANDS[1:] if r["price"] >= b)
        groups[keys[i]].append(r)
    out = [g for g in group_rows(groups) if g["total"]]
    # Meilleure tranche : meilleur taux parmi celles qui ont assez de ventes pour être crédibles
    ok = [g for g in out if g["sold"] >= 5]
    if ok:
        max(ok, key=lambda g: g["rate"])["best"] = True
    return out


def size_rows(rows, min_n):
    groups = {}
    for r in rows:
        groups.setdefault(r["size"] or "Sans taille", []).append(r)
    out = [g for g in group_rows(groups) if g["total"] >= min_n]
    out.sort(key=lambda g: (g["sold"], g["rate"]), reverse=True)
    return out[:15]


def tracker_data(con, name, cfg, *, overview=False):
    rows = con.execute("SELECT * FROM items WHERE tracker=?", (name,)).fetchall()
    sold = [r for r in rows if r["status"] == "sold"]
    sell_days = [days_between(r["first_seen"], r["sold_at"]) for r in sold if r["sold_at"]]
    stats = T.tracker_stats(rows, cfg["min_annonces_marque"])
    # ventes par jour sur 14 jours
    today = datetime.now().date()
    per_day = collections.OrderedDict(((today - timedelta(days=i)).isoformat(), 0) for i in range(13, -1, -1))
    for r in sold:
        if r["sold_at"]:
            d = T.parse_iso(r["sold_at"]).astimezone().date().isoformat()
            if d in per_day:
                per_day[d] += 1
    now = T.now()
    cards = []
    recent_sales = sorted(sold, key=lambda r: r["sold_at"] or "", reverse=True)[:600]
    for r in recent_sales[:12] if overview else recent_sales:
        try:
            photos = json.loads(r["photos"] or "[]")
        except ValueError:
            photos = []
        if not photos and r["photo"]:
            photos = [r["photo"]]
        cards.append({
            "title": r["title"], "brand": r["brand"], "size": r["size"], "cond": r["condition"],
            "price": r["price"], "url": r["url"], "photos": photos[:3], "favs": r["favs"],
            "ago": (now - T.parse_iso(r["sold_at"])).total_seconds() / 86400 if r["sold_at"] else None,
            "in": days_between(r["first_seen"], r["sold_at"]) if r["sold_at"] else None,
        })
    day_ago, two_days = T.iso(now - timedelta(days=1)), T.iso(now - timedelta(days=2))
    sold_24 = sum(1 for r in sold if r["sold_at"] and r["sold_at"] >= day_ago)
    sold_prev = sum(1 for r in sold if r["sold_at"] and two_days <= r["sold_at"] < day_ago)
    new_24 = sum(1 for r in rows if r["first_seen"] >= day_ago)
    return {
        "sold_24": sold_24, "sold_prev": sold_prev, "new_24": new_24,
        "bands": [] if overview else price_bands(rows),
        "sizes": [] if overview else size_rows(rows, cfg["min_annonces_marque"]),
        "recent_prices": [r["price"] for r in recent_sales],
        "total": len(rows), "sold": len(sold), "active": stats["active"], "gone": stats["gone"],
        "unsold": stats["unsold"], "rate": stats["rate"], "median_price": stats["median_price"],
        "median_listed": stats["median_price_all"], "median_days": med(sell_days),
        "brands": stats["brands"], "per_day": per_day, "cards": cards,
    }


# ================================================================ styles

CSS = """
:root{--bg:#0b0d12;--side:#101218;--card:#171a22;--card2:#1b1e27;--line:#2a2f39;--line2:#343b49;
--ink:#f4f5f7;--ink2:#dfe2e8;--mute:#929aaa;--mute2:#707787;--acc:#d7ff38;--acc2:#e2ff70;--acci:#111;
--g:#43c22b;--gok:#aef34d;--blue:#8fb0ff;--bs:#1e2740;--red:#ff6b5e;--warn:#f2c14e}
*{box-sizing:border-box}html,body{margin:0}[hidden]{display:none!important}
body{font:14px/1.45 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:var(--bg);color:var(--ink);
-webkit-font-smoothing:antialiased;letter-spacing:-.005em}
a{color:inherit}

/* --- structure --- */
.app{display:grid;grid-template-columns:238px 1fr;min-height:100vh}
body>.app>aside{background:var(--side);border-right:1px solid var(--line);padding:22px 14px;display:flex;flex-direction:column;gap:4px;
position:sticky;top:0;height:100vh;overflow:auto;color:var(--ink2)}
main{padding:34px 42px 72px;min-width:0;max-width:1540px;width:100%}
.logo{display:flex;align-items:center;gap:10px;padding:2px 9px 20px;font-weight:700;font-size:16px;text-decoration:none;color:#fff}
.mark{width:30px;height:30px;border-radius:9px;background:var(--acc);color:var(--acci);display:grid;place-items:center;
font-weight:800;font-size:12px;letter-spacing:-.5px}
.navh{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute2);padding:16px 10px 6px}
.nav{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 11px;border-radius:9px;
border:1px solid transparent;text-decoration:none;color:#aeb3c0;font-weight:500}
.nav:hover{background:var(--card2);border-color:var(--line)}
.nav.on{background:#242832;color:#fff;border-color:#303642;font-weight:600}
.nav .n{font-size:11.5px;background:var(--card2);color:#9da4b2;border-radius:20px;padding:1px 8px;font-weight:600}
.nav.on .n{background:var(--acc);color:var(--acci)}
.nav span.t{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.newbtn{margin:10px 2px 0;display:block;text-align:center;border:1px dashed #3a404d;border-radius:9px;padding:9px;
text-decoration:none;color:#aeb3c0;background:#151820;font-weight:500}
.newbtn:hover{border-color:var(--acc);color:var(--acc)}
.side-foot{margin-top:auto;border-top:1px solid var(--line);padding:14px 8px 2px;font-size:12.5px;color:var(--mute)}
.side-foot form{margin-top:10px}
.dot,.livedot{width:8px;height:8px;border-radius:50%;background:#59606e;display:inline-block;margin-right:7px}
.dot.on,.livedot{background:var(--g);box-shadow:0 0 0 3px #1d3a17;animation:p 1.3s infinite}
.livedot{margin:0}
@keyframes p{50%{opacity:.35}}

/* --- éléments communs --- */
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;margin-bottom:26px}
h1{font-size:28px;margin:0;font-weight:720;letter-spacing:-.035em;color:#fff}
.sub{color:#8e96a5;margin:4px 0 0;font-size:14px}
.sub a{color:var(--acc);text-decoration:none;font-weight:500}
.btn{font:inherit;font-size:13px;font-weight:500;border:1px solid #303642;background:var(--card);color:#e8eaf0;
padding:9px 14px;border-radius:10px;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;gap:6px}
.btn:hover{border-color:#586171}
.btn.pri{background:var(--acc);border-color:var(--acc);color:var(--acci);font-weight:600}
.btn.pri:hover{background:var(--acc2)}
.btn.dan{color:var(--red)}
.btn.full{width:100%;justify-content:center}
.btn.err{border-color:var(--red);color:#ffb3aa}.btn[aria-busy]{opacity:.6;cursor:progress}
.card,.kpi,.tc,.lbar,.filter-table{background:var(--card);border:1px solid var(--line);border-radius:16px}
.card{padding:22px 24px;margin-bottom:20px}
.card h2{font-size:15px;margin:0 0 2px;color:#fff}
.card .h2s{color:var(--mute);font-size:12.5px;margin:0 0 14px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:20px}.two .card{margin-bottom:20px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:14px;margin-bottom:20px}
.kpi{padding:18px 20px}
.kpi b{display:block;font-size:26px;letter-spacing:-.02em;font-variant-numeric:tabular-nums;margin-top:6px;color:#fff}
.kpi span,.kpi small{font-size:12.5px;color:var(--mute)}
.kpi small{display:block;font-size:11.5px;margin-top:2px}
.kpi.hl{background:#1b2a25;border-color:#305941}.kpi.hl b{color:var(--gok)}
.msg{border-radius:10px;padding:11px 14px;margin-bottom:18px;font-size:13.5px}
.msg.ok{background:#1b2a25;color:var(--gok)}.msg.err{background:#3a1d1b;color:#ffb3aa}
.warn{background:#2e2714;color:var(--warn);border-radius:10px;padding:10px 14px;font-size:13px;margin-bottom:18px}
.empty{color:var(--mute);text-align:center;padding:36px 10px;background:var(--card);border:1px dashed var(--line2);border-radius:14px}
.foot{color:var(--mute);font-size:12px;margin-top:6px}

/* --- graphique et tableaux --- */
.chart{display:flex;align-items:flex-end;gap:6px;height:150px;padding-top:10px}
.bar{flex:1;display:flex;flex-direction:column;align-items:center;gap:6px;height:100%;justify-content:flex-end}
.bar i{display:block;width:100%;max-width:38px;border-radius:7px 7px 3px 3px;background:linear-gradient(180deg,#5fd645,#43c22b);min-height:3px}
.bar i.z{background:#2a2f39}
.bar em{font-style:normal;font-size:11px;color:var(--mute)}
.bar b{font-size:11px;font-weight:600}
table{width:100%;border-collapse:collapse}
.table-scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}
.table-scroll table{min-width:640px}
.card.pep{border-color:#3b4a1a}
th,td{text-align:left;padding:9px 8px;border-bottom:1px solid var(--line);font-size:13.5px}
th{font-size:12px;color:var(--mute);font-weight:500}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tr:last-child td{border-bottom:0}
tr.best td{color:var(--gok)}
.sc{display:flex;align-items:center;gap:8px;justify-content:flex-end}
.sc .tr{width:70px;height:6px;border-radius:6px;background:#2a2f39;overflow:hidden}
.sc .tr i{display:block;height:100%;background:var(--g);border-radius:6px}

/* --- cartes de ventes --- */
.filters{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px;align-items:center}
.filters .count{margin-left:auto;color:var(--mute);font-size:12.5px}
.filters input{width:92px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(400px,1fr));gap:12px}
.it{display:grid;grid-template-columns:auto 1fr auto;gap:14px;border:1px solid var(--line);border-radius:13px;padding:11px;background:var(--card2)}
.it:hover{border-color:var(--line2)}
.it.fresh{border-color:var(--g)}
.ph{display:grid;grid-template-columns:78px 40px;grid-template-rows:1fr 1fr;gap:4px;height:106px;position:relative}
.ph img{width:100%;height:100%;object-fit:cover;border-radius:8px;background:#20242d;display:block}
.ph img:first-child{grid-row:1/3}
.ph.one{grid-template-columns:78px}
.fav{position:absolute;top:5px;left:5px;background:rgba(0,0,0,.7);border-radius:20px;font-size:10.5px;font-weight:600;padding:1px 6px;color:#ff8fa3}
.inf{min-width:0;display:flex;flex-direction:column;gap:3px}
.row1{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.brand{font-weight:700;font-size:13.5px}
.pill,.tags span,.filter-criteria span{font-size:11px;background:#222630;border:1px solid var(--line2);color:#b1b8c5;border-radius:20px;padding:1px 8px}
.ttl{font-size:12.5px;color:#c3c8d2;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.meta,.ago{font-size:11.5px;color:var(--mute)}
.pr{font-weight:700;font-size:15px;margin-top:auto}
.lk{font-size:12px;color:var(--blue);text-decoration:none;font-weight:500}.lk:hover{text-decoration:underline}
.rt{display:flex;flex-direction:column;align-items:flex-end;justify-content:space-between;gap:6px;text-align:right}
.ago{white-space:nowrap}
.in{font-size:11.5px;background:var(--bs);color:var(--blue);border-radius:20px;padding:2px 9px;font-weight:600;white-space:nowrap}
.new{font-size:10px;font-weight:700;background:var(--acc);color:var(--acci);border-radius:6px;padding:1px 6px;letter-spacing:.04em}

/* --- vue d'ensemble --- */
.tg{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px}
.tc{display:block;text-decoration:none;padding:16px;background:var(--card2)}
.tc:hover{border-color:var(--acc)}
.tc h3{margin:0 0 10px;font-size:14.5px}
.tc .l{display:flex;justify-content:space-between;font-size:12.5px;color:var(--mute);padding:3px 0}
.tc .l b{color:var(--ink);font-variant-numeric:tabular-nums}

/* --- formulaires --- */
input,select{font:inherit;color:var(--ink);background:var(--card);border:1px solid #303642;border-radius:9px;padding:7px 10px;font-size:13px}
input:focus,select:focus{outline:2px solid #3b4a1a;border-color:var(--acc)}
.form label{display:block;font-size:12.5px;color:var(--mute);margin:0 0 5px;font-weight:500}
.form input,.form select{width:100%;font-size:14px;padding:10px 12px;border-radius:10px;margin-bottom:14px}
.filter-form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 14px}
.picks{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:16px}
.form label.pick{display:inline-flex;align-items:center;gap:6px;margin:0;padding:6px 11px;border:1px solid #303642;border-radius:20px;
color:#c3c8d2;cursor:pointer;font-size:12.5px}
.form label.pick:has(input:checked){background:var(--acc);border-color:var(--acc);color:var(--acci)}
.form .pick input{width:auto;margin:0;accent-color:#111}
details summary{user-select:none}
.steps{margin:0 0 18px;padding-left:18px;color:var(--mute);font-size:13px}
.steps li{margin:3px 0}
.logs{font:11.5px/1.6 ui-monospace,Menlo,monospace;color:var(--mute);max-height:220px;overflow:auto;white-space:pre-wrap;margin:0}

/* --- flux direct --- */
.lbar{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:20px;padding:11px 13px;background:#151820}
.lstat{font-size:13px;font-weight:600;color:#c3c8d2;display:flex;align-items:center;gap:8px;margin-right:auto}
.chk{font-size:13px;color:var(--mute);display:flex;align-items:center;gap:6px;cursor:pointer;padding:7px 9px;border-radius:8px}
.chk:hover{background:var(--card2)}
.chk input{accent-color:var(--acc)}
.fgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(225px,1fr));gap:16px}
.fc{background:var(--card);border:1px solid var(--line);border-radius:16px;overflow:hidden;display:flex;flex-direction:column;
animation:in .35s ease;transition:transform .18s,border-color .18s}
.fc:hover{transform:translateY(-2px);border-color:var(--line2)}
@keyframes in{from{opacity:0;transform:translateY(-8px)}to{opacity:1;transform:none}}
.fc.deal{border-color:#b9e63a;box-shadow:0 0 0 2px #334c20}
.fimg{position:relative;flex:none;width:100%;aspect-ratio:4/5;overflow:hidden;background:#20242d}
.fimg img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block}
.chip{position:absolute;top:9px;font-size:11px;font-weight:600;background:rgba(22,24,30,.8);color:#fff;border-radius:20px;
padding:4px 9px;max-width:62%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chip.l{left:9px}.chip.r{right:9px}
.chip.d{top:auto;bottom:9px;left:9px;background:var(--acc);color:var(--acci)}
.fb{padding:13px 14px 14px;display:flex;flex-direction:column;gap:7px;flex:1}
.ft{font-weight:600;font-size:14px;line-height:1.3;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fp{display:flex;align-items:baseline;gap:7px}.fp b{font-size:18px}.fp span{font-size:12px;color:var(--mute)}
.tags{display:flex;flex-wrap:wrap;gap:5px}
.est{font-size:12px;color:var(--mute);border-top:1px dashed var(--line2);padding-top:7px;margin-top:auto}
.est b{color:var(--ink)}.est .pos{color:var(--gok);font-weight:700}.est .neg{color:var(--red);font-weight:600}
.buy{display:block;text-align:center;background:var(--acc);color:var(--acci);font-weight:700;text-decoration:none;padding:11px;font-size:13px}
.buy:hover{background:var(--acc2)}

/* --- page Filtres --- */
.filters-toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:16px}
.filters-toolbar input{flex:1;min-width:220px;padding:10px 13px;font-size:14px}
.filter-table{width:100%;overflow:auto}
.filter-row{display:grid;grid-template-columns:minmax(180px,1.3fr) minmax(230px,2fr) 120px 130px 100px 82px;align-items:center;
gap:14px;padding:14px 16px;border-bottom:1px solid var(--line);min-width:900px}
.filter-row:last-child{border-bottom:0}
.filter-head{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:#858d9d;background:#11141a;padding-top:11px;padding-bottom:11px}
.filter-name{font-weight:650}.filter-name a{color:#fff}
.filter-criteria{display:flex;gap:6px;flex-wrap:wrap}
.filter-criteria span{border-radius:7px;padding:4px 8px;white-space:nowrap;max-width:220px;overflow:hidden;text-overflow:ellipsis}
.filter-activity{color:#aeb3c0;font-variant-numeric:tabular-nums}.filter-activity b{color:var(--acc)}
.switch{position:relative;width:42px;height:24px;display:inline-block}.switch input{opacity:0;width:0;height:0}
.slider{position:absolute;inset:0;border-radius:20px;background:#3a404d;cursor:pointer}
.slider:before{content:"";position:absolute;width:18px;height:18px;left:3px;top:3px;border-radius:50%;background:#fff;transition:.18s}
.switch input:checked+.slider{background:var(--acc)}.switch input:checked+.slider:before{transform:translateX(18px);background:#17201b}

/* --- finitions marché : tendances, santé, aperçu --- */
.kpi b,.tcm b{font-feature-settings:"tnum"}
.dl{font-size:11.5px;font-weight:650;border-radius:6px;padding:1px 6px;margin-right:4px;font-variant-numeric:tabular-nums}
.dl.up{color:#9ef01a;background:#1d2b12}.dl.down{color:#ff8a7a;background:#33191a}.dl.flat{color:var(--mute);background:#20242d}
.kpi{position:relative;overflow:hidden}
.kpi.hl:after{content:"";position:absolute;inset:auto -30px -40px auto;width:120px;height:120px;border-radius:50%;
background:radial-gradient(closest-side,rgba(215,255,56,.16),transparent)}
.tch{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
.tcm{display:flex;align-items:baseline;gap:6px;margin:4px 0 10px}.tcm b{font-size:22px;color:#fff}.tcm span{color:var(--mute);font-size:12.5px;margin-right:auto}
.spark{flex:none}.spark .sl{fill:none;stroke:var(--acc);stroke-width:1.6;stroke-linejoin:round;stroke-linecap:round}
.spark .sa{fill:rgba(215,255,56,.08)}.spark .sd{fill:var(--acc)}
tbody tr:hover td,tbody tr:focus-within td{background:var(--bs)}
.hdot{width:9px;height:9px;border-radius:50%;background:#59606e;flex:none}
.hdot.ok{background:var(--g);box-shadow:0 0 0 3px #1d3a17;animation:p 1.3s infinite}
.hdot.degrade,.hdot.demarrage{background:var(--warn)}.hdot.pause{background:var(--red)}
.hpill{font-size:11px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;border-radius:6px;padding:3px 7px;background:#20242d;color:var(--mute)}
.hpill.ok{background:#1d2b12;color:#9ef01a}.hpill.degrade,.hpill.demarrage{background:#2e2714;color:var(--warn)}.hpill.pause{background:#33191a;color:#ff8a7a}
.hint{font-size:12.5px;color:var(--mute);margin:-8px 0 16px}
.dpills{display:flex;gap:8px;flex-wrap:wrap;margin:-8px 0 16px}
.dpill{display:inline-flex;align-items:center;gap:7px;font-size:12px;background:var(--card);border:1px solid var(--line);border-radius:20px;padding:4px 10px}
.dpill i{width:7px;height:7px;border-radius:50%;background:#59606e}.dpill b{font-weight:600;color:var(--mute)}
.dpill.ok i{background:var(--g)}.dpill.degrade i,.dpill.demarrage i{background:var(--warn)}.dpill.pause i{background:var(--red)}
.dpill.pause b{color:#ff8a7a}
.newgrid{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:20px;align-items:start;max-width:1180px}
.preview{position:sticky;top:24px}.preview .filter-criteria{margin-bottom:12px}
.perr{color:#ffb3aa;font-size:13px;padding-left:18px;margin:8px 0}.pok{color:var(--gok);font-size:13px;margin:8px 0}
.msg ul{margin:6px 0 0;padding-left:18px}
.step{display:flex;align-items:center;gap:9px;font-weight:650;color:#fff;margin:8px 0 4px}
.step span{width:22px;height:22px;border-radius:50%;display:grid;place-items:center;background:var(--acc);color:var(--acci);font-size:12px}
.step em,.form label em{font-style:normal;color:var(--mute);font-weight:400}
.prices{display:grid;grid-template-columns:1fr 1fr;gap:0 10px}
@media(max-width:1100px){main{padding:28px 24px}.two{grid-template-columns:1fr}.newgrid{grid-template-columns:1fr}.preview{position:static}}
@media(max-width:900px){.app{grid-template-columns:1fr}.grid{grid-template-columns:1fr}
body>.app>aside{position:sticky;top:0;z-index:30;height:auto;flex-direction:row;align-items:center;gap:4px;padding:10px 12px;
overflow-x:auto;border-right:0;border-bottom:1px solid var(--line)}
body>.app>aside .logo{padding:0 8px 0 0;font-size:0;gap:0}body>.app>aside .logo .mark{font-size:12px}
body>.app>aside .navh,body>.app>aside .side-foot,body>.app>aside a.nav[href^="/t?"]{display:none}
body>.app>aside .nav{white-space:nowrap;padding:7px 10px;flex:none}body>.app>aside .newbtn{margin:0;flex:none;padding:7px 10px;white-space:nowrap}}
@media(max-width:640px){main{padding:22px 14px 48px}.top{flex-direction:column}.filter-form-grid{grid-template-columns:1fr}
.fgrid{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.fb{padding:10px}.ft{font-size:12.5px}.fp b{font-size:16px}}
"""
CSS += UD.CSS
CSS += UF.CSS
def _clair(css):
    """Convertit les couleurs codées en dur de l'ancien thème sombre vers le thème clair (une seule fois, au démarrage).
    Le thème « ciré & laine » ci-dessous rétablit ensuite le blanc là où le texte est posé sur du vert."""
    dark = r"#(?:[0-3][0-9a-fA-F]{5}|[0-3][0-9a-fA-F]{2})\b"
    css = re.sub(r"(?<![-\w])color:#fff(?:fff)?\b", "color:var(--ink)", css)
    css = re.sub(r"color:#(?:9ef01a|d7ff38|b9e63a|a9c94a)\b", "color:var(--acc)", css)
    css = re.sub(r"background:#(?:9ef01a|d7ff38|b9e63a|43c22b)\b", "background:var(--acc)", css)
    css = re.sub(r"(background(?:-color)?):" + dark, r"\1:var(--card2)", css)
    css = re.sub(r"background:rgba\((?:1\d|2\d|3\d),\s*(?:1\d|2\d|3\d),\s*(?:1\d|2\d|3\d|4\d),\s*\.\d+\)", "background:rgba(255,255,255,.94)", css)
    css = re.sub(r"(border(?:-color|-top|-bottom|-left|-right)?:(?:[^;{}]*?\s)?)" + dark, r"\1var(--line2)", css)
    css = re.sub(r"(stroke):" + dark, r"\1:var(--line2)", css)
    css = re.sub(r"fill:#fff\b", "fill:var(--ink)", css)
    css = re.sub(r"color:#(?:0b0d12|11140a|0f1218)\b", "color:#fff", css)
    return css


CSS = _clair(CSS)

CSS += """
/* Interface du Tracker */
:root{
  color-scheme:light;
  --bg:#f7f8fa; --side:#fff; --card:#fff; --card2:#f2f4f7;
  --line:#e1e5eb; --line2:#cdd4df;
  --ink:#182132; --ink2:#344157; --mute:#536078; --mute2:#637189;
  --acc:#4e46a3; --acc2:#3d3584; --acci:#fff;
  --brass:#8a6023; --brass-bg:#fbf1dd;
  --g:#237953; --gok:#237953; --blue:#4e46a3; --bs:#eeecfa;
  --red:#a8392c; --warn:#8a5a0b;
  --r:10px; --r-sm:6px;
  --shadow:none;
}
html,body{background:var(--bg);color:var(--ink)}
body{font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased}
b,strong{font-weight:620}
.kpi b,.tcm b,.pr,.n,td.n,.odk b,.ostats b,.dbmini b{font-variant-numeric:tabular-nums}
a{color:var(--acc)}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px}

.app{display:grid;grid-template-columns:220px minmax(0,1fr);min-height:100vh;align-items:start}
body>.app>aside.masthead{position:sticky;top:0;height:100dvh;overflow:auto;display:flex;flex-direction:column;gap:4px;
  padding:0 12px 16px;background:var(--side);color:var(--ink);border:0;border-right:1px solid var(--line)}
.masthead .logo{display:flex;align-items:center;gap:10px;padding:0 6px;min-height:58px;color:var(--ink);text-decoration:none;
  font-size:15px;font-weight:700;letter-spacing:-.02em;text-transform:none;border-bottom:1px solid var(--line)}
.masthead .logo .mark{display:block;width:34px;height:34px;flex:none;border-radius:9px;object-fit:cover}
.masthead .primary-nav{display:flex;flex-direction:column;gap:3px}
.masthead .navg{font-size:11px;color:var(--mute);padding:16px 9px 5px;font-weight:650}
.masthead .nav{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 9px;border-radius:var(--r-sm);
  color:var(--ink2);text-decoration:none;font-size:13px;font-weight:500;letter-spacing:0;text-transform:none;border:0}
.masthead .nav:hover{background:var(--card2);color:var(--ink)}
.masthead .nav.on{background:var(--bs);color:var(--acc2);font-weight:650}
.masthead .nav .t{border-left:2px solid transparent;padding-left:7px}
.masthead .nav.on .t{border-left-color:var(--acc)}
.masthead .nav .n{font-size:12px;color:var(--mute);background:none}
.masthead .side-foot{margin-top:auto;padding:14px 4px 0;border-top:1px solid var(--line);
  display:flex;flex-direction:column;gap:10px;font-size:12px;color:var(--mute)}
.masthead .side-foot .st{display:flex;align-items:center;gap:8px}
.masthead .side-foot .btn{width:100%}
.dot{width:8px;height:8px;border-radius:50%;background:#738097;flex:none}.dot.on{background:var(--g)}
.workspace{min-width:0}
.workspace-head{position:sticky;top:0;z-index:20;display:flex;justify-content:space-between;align-items:center;gap:12px;
  min-height:58px;padding:8px clamp(18px,3vw,38px);background:var(--card);border-bottom:1px solid var(--line)}
.workspace-head .location{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink2);font-weight:600}
.workspace-head .btn{white-space:nowrap;flex:none}
main{padding:30px clamp(18px,3vw,38px) 72px;margin:0 auto;max-width:1520px;width:100%;min-width:0;align-self:start}
.workspace-line{display:none}

/* --- en-tête de page : compact, l'action principale à droite --- */
.top{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin:0 0 22px;flex-wrap:wrap}
h1{font-size:28px;font-weight:680;letter-spacing:-.022em;line-height:1.15;margin:0;color:var(--ink)}
.sub{color:var(--mute);margin:6px 0 0;font-size:14px;max-width:70ch}
.tactions{display:flex;gap:8px;flex-wrap:wrap}
h2{font-size:16px;font-weight:650;letter-spacing:-.01em;margin:0 0 2px;color:var(--ink)}
.h2s{color:var(--mute);font-size:13px;margin:0 0 14px}
.hint,.foot{color:var(--mute);font-size:12.5px}

/* --- surfaces --- */
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:20px 22px;margin:0 0 18px;box-shadow:var(--shadow)}
.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.two>.card{margin:0 0 18px;min-width:0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:0 0 18px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:14px 16px;box-shadow:var(--shadow);min-width:0}
.kpi span{display:block;font-size:12.5px;color:var(--mute)}
.kpi b{display:block;font-size:26px;font-weight:680;letter-spacing:-.02em;color:var(--ink);margin:4px 0 2px;line-height:1.15;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.kpi small{color:var(--mute);font-size:12px}
.kpi.hl{background:var(--bs);border-color:#ded9f5}.kpi.hl b{color:var(--acc2)}
.kpi.hl::after{display:none}
.empty{border:1px dashed var(--line2);border-radius:var(--r);padding:28px;text-align:center;color:var(--mute);background:var(--card2)}

/* --- boutons et champs --- */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;padding:8px 14px;border-radius:var(--r-sm);
  border:1px solid var(--line2);background:var(--card);color:var(--ink);font:inherit;font-size:13.5px;font-weight:560;
  text-decoration:none;cursor:pointer;white-space:nowrap}
.btn:hover{border-color:var(--ink2)}
.btn.pri{background:var(--acc);border-color:var(--acc);color:#fff}.btn.pri:hover{background:var(--acc2)}
.btn.dan{color:var(--red);border-color:#e0c3bd}.btn.dan:hover{background:#fbefed}
.btn:disabled{opacity:.55;cursor:default}
input:not([type=checkbox]):not([type=radio]):not([type=range]),select,textarea{font:inherit;font-size:14px;color:var(--ink);
  background:var(--card);border:1px solid var(--line2);border-radius:var(--r-sm);padding:8px 11px}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--acc);box-shadow:0 0 0 3px rgba(46,106,79,.15)}
.form label,.form .lab{display:block;font-size:13px;font-weight:560;color:var(--ink2);margin:0 0 5px}
input::placeholder,textarea::placeholder{color:var(--mute2)}
.warn{background:var(--brass-bg);color:#6d4f12;border:1px solid #ead9ac;border-radius:var(--r-sm);padding:10px 12px;font-size:13px;margin:0 0 14px}
.msg{border-radius:var(--r-sm);padding:10px 14px;margin:0 0 16px;font-size:13.5px}
.msg.ok{background:var(--bs);color:var(--acc2);border:1px solid #cfe0d4}.msg.err{background:#fbefed;color:var(--red);border:1px solid #efcfc9}

/* --- tableaux --- */
table{width:100%;border-collapse:collapse;font-size:13.5px}
th{text-align:left;font-weight:560;font-size:12px;color:var(--mute);padding:8px 10px;border-bottom:1px solid var(--line);
  text-transform:none;letter-spacing:0;white-space:nowrap}
td{padding:10px;border-bottom:1px solid var(--line);vertical-align:middle}
tbody tr:last-child td{border-bottom:0}
tbody tr:hover td,tbody tr:focus-within td{background:var(--card2)}
th.n,td.n{text-align:right}
.table-scroll{overflow-x:auto}

/* --- étiquettes et pastilles --- */
.osrc,.pill,.tag{display:inline-block;font-size:11.5px;font-weight:600;border-radius:5px;padding:2px 7px;
  background:var(--card2);color:var(--ink2);border:1px solid var(--line);text-transform:none;letter-spacing:0}
.osrc.collecte{background:var(--bs);color:var(--acc2);border-color:#cfe0d4}
.osrc.observation{background:var(--brass-bg);color:#7a5710;border-color:#ead9ac}
.osrc.pepite{background:var(--side);color:#fff;border-color:var(--side)}
.osrc.signal{background:#eef2f5;color:#3c5566;border-color:#d8e1e8}
.dl.up{color:var(--acc)}.dl.down{color:var(--red)}.dl.flat{color:var(--mute)}
.hdot{width:8px;height:8px;border-radius:50%;background:#6f857a;flex:none}
.hdot.ok{background:#7fd39a;box-shadow:0 0 0 3px rgba(127,211,154,.18)}
.hdot.degrade,.hdot.demarrage{background:#e0b64a}.hdot.pause{background:#e07a6c}

/* --- cartes de vente (accueil, tracker) : lisibles, une info par ligne --- */
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:12px}
.it{display:grid;grid-template-columns:84px minmax(0,1fr);gap:14px;background:var(--card);border:1px solid var(--line);
  border-radius:var(--r);padding:12px;align-items:start}
.it.fresh{border-color:var(--acc);box-shadow:0 0 0 1px var(--acc)}
.it .ph{width:84px;height:106px;border-radius:var(--r-sm);overflow:hidden;background:#e7e5dc;position:relative;display:block}
.it .ph img{width:100%;height:100%;object-fit:cover;display:block}
.it .ph img:not(:first-child){display:none}
.it .ph img:not([src]){visibility:hidden}
.it .fav{position:absolute;inset:auto auto 5px 5px;font-size:11px;background:rgba(255,255,255,.92);color:var(--ink);border-radius:4px;padding:1px 5px}
.it .inf{display:flex;flex-direction:column;gap:2px;min-width:0}
.it .row1{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.it .brand{font-weight:650;color:var(--ink)}
.it .new{font-size:10.5px;font-weight:700;color:#fff;background:var(--acc);border-radius:4px;padding:1px 6px}
.it .ttl{color:var(--ink2);font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.it .meta{color:var(--mute);font-size:12.5px}
.it .pr{font-size:17px;font-weight:680;color:var(--ink)}
.it .lk{font-size:12.5px;font-weight:560;text-decoration:none}.it .lk:hover{text-decoration:underline}
.it .row2{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:6px}
.it .row3{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px}
.it .ago{color:var(--mute);font-size:12px;white-space:nowrap}
.it .in{font-size:12px;font-weight:600;color:var(--acc2);background:var(--bs);border-radius:5px;padding:2px 7px;white-space:nowrap}

/* --- graphiques en barres --- */
.bars .bar b{color:var(--mute);font-weight:600}
.bar i,.bar .b{background:var(--acc)!important}
.spark .sl{stroke:var(--acc)}.spark .sa{fill:rgba(46,106,79,.09)}.spark .sd{fill:var(--acc)}

/* --- flux direct : barre claire, cartes d'annonces --- */
.lbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;background:var(--card);border:1px solid var(--line);
  border-radius:var(--r);padding:10px 12px;margin:0 0 10px;color:var(--ink);box-shadow:var(--shadow)}
.lbar .lstat{display:flex;align-items:center;gap:8px;margin-right:auto;font-weight:560}
.lbar .chk{display:flex;align-items:center;gap:6px;color:var(--ink2);font-size:13.5px}
.hpill{font-size:11px;font-weight:700;border-radius:5px;padding:2px 7px;background:var(--card2);color:var(--mute);border:1px solid var(--line)}
.fgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:18px}
.fc{background:transparent;border:0;box-shadow:none}
.fc .fimg{border-radius:var(--r);background:#e7e5dc}
.fc.deal .fimg{box-shadow:0 0 0 3px var(--brass)}
.chip{background:rgba(255,255,255,.94);color:var(--ink)}
.chip.d{background:var(--brass);color:#fff}
.buy{display:block;background:var(--acc);color:#fff;text-align:center;padding:9px;border-radius:var(--r-sm);font-weight:620;text-decoration:none}
.buy:hover{background:var(--acc2)}

/* Lecture du flux et consultation des ventes comparables */
.live-heading{align-items:center;margin-bottom:14px}
.live-tools{display:flex;align-items:center;gap:8px;max-width:100%}
.live-tools input{height:38px;min-width:0;background:var(--card);border:1px solid var(--line2);
  border-radius:var(--r-sm);font:inherit;font-size:14px;color:var(--ink);padding:0 10px}
#feed-search{width:230px}
#feed-max{width:92px}
#freeze{white-space:nowrap}
#freeze[aria-pressed=true]{color:var(--acc2);background:var(--bs)}
#latest:not([hidden]){position:fixed;bottom:24px;left:50%;transform:translateX(-50%);z-index:25;
  white-space:nowrap;box-shadow:0 4px 18px #13153438}
#latest[hidden],.lbar [hidden]{display:none}
#feed .chip.l{max-width:calc(100% - 107px)}
#feed .ft{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;white-space:normal;
  overflow-wrap:anywhere;min-height:2.6em}
#feed .fp{flex-wrap:wrap;gap:3px 8px}
#feed .fp b{white-space:nowrap}
#feed .est{font-size:13px;line-height:1.55;color:var(--ink2)}
#feed .est strong,#feed .est b{font-size:14px;white-space:nowrap}
#feed .est summary{cursor:pointer;color:var(--acc2);font-weight:600;padding:5px 0}
#feed .est ul{padding:0;list-style:none;margin:0}
#feed .est li{display:flex;gap:6px;justify-content:space-between;border-top:1px solid var(--line);padding:6px 0}
#feed .est li div{overflow-wrap:anywhere}
#feed .est small{display:block;color:var(--mute);font-size:11px}
@media(max-width:640px){
  .live-tools{display:grid;grid-template-columns:minmax(0,1fr) 80px;gap:6px;width:100%}
  #feed-search,#feed-max{width:100%;font-size:16px}
  .top.live-heading{display:grid;grid-template-columns:1fr auto;align-items:center;gap:8px}
  .live-tools{display:contents}
  #freeze{grid-row:1;grid-column:2}
  #feed .fb{padding:9px 3px}
  #feed .chip{padding:3px 5px;top:5px}
  #feed .chip.l{left:5px;max-width:calc(100% - 87px)}
  #feed .chip.r{right:5px}
  #feed .chip.d{top:auto}
  #feed .est li{display:block}
}

/* --- trackers (accueil) --- */
.tgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px}
.tc{display:block;background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:14px 16px;text-decoration:none;color:inherit;box-shadow:var(--shadow)}
.tc:hover{border-color:var(--acc)}

/* --- onglets, filtres --- */
.dtabs a.on{border-bottom-color:var(--acc);color:var(--ink)}
.chipf.on,.chipf:hover{border-color:var(--acc);color:var(--ink)}.chipf.on{background:var(--bs)}
.tabs{background:var(--card);border:1px solid var(--line);border-radius:var(--r-sm)}
.tabs button[aria-selected=true]{background:var(--bs);color:var(--ink)}
.dlg{border:1px solid var(--line);border-radius:12px;background:var(--card);color:var(--ink);box-shadow:0 20px 60px rgba(22,48,42,.25)}
.dlg::backdrop{background:rgba(22,48,42,.35)}

.dbmini div{background:var(--card2);border-color:var(--line)}
.dbmini b{color:var(--ink)}

/* --- texte blanc sur fond vert (après conversion des couleurs) --- */
.btn.pri,.btn.pri:hover,.new,.badge-new,.buy,.chip.d,.osrc.pepite,.switch input:checked+.slider:before{color:#fff}
.switch input:checked+.slider{background:var(--acc)}.slider:before{background:#fff}
.kpi.hl .dl.up{color:var(--g)}.kpi.hl .dl.down{color:var(--red)}
.dl{background:none;padding:0;margin-right:4px}
.tc .dl.up{color:var(--acc)}
.bico{background:var(--card2);color:var(--ink2);border-color:var(--line2)}.bico.lv{background:var(--acc);color:#fff;border-color:var(--acc)}
.card.pep{background:var(--card)}

/* --- formulaires de filtre : options lisibles, aperçu net --- */
.form label.pick{color:var(--ink2);background:var(--card);border-color:var(--line2)}
.form label.pick:hover{border-color:var(--ink2)}
.form label.pick:has(input:checked){background:var(--bs);border-color:var(--acc);color:var(--ink)}
.perr{color:var(--red);background:#fbefed;border:1px solid #efcfc9;border-radius:var(--r-sm);padding:8px 10px 8px 26px;font-size:13px}
.pok{color:var(--acc2);font-size:13px}.pvh{font-size:13px;color:var(--ink2);text-transform:none;letter-spacing:0;font-weight:650}
.lbar .lstat span:last-child{color:var(--ink2)}
.kpi .dl{display:inline;padding:0}

/* --- graphique 14 jours : défile au lieu de déborder sur téléphone --- */
.chart{overflow-x:auto;overflow-y:hidden}.chart .bar{min-width:26px}
.bar i.z{background:var(--line2)!important}

/* --- journal repliable --- */
.logcard>summary{cursor:pointer;list-style:none;display:flex;align-items:baseline;gap:10px}
.logcard>summary::-webkit-details-marker{display:none}
.logcard>summary::before{content:"▸";color:var(--mute)}.logcard[open]>summary::before{content:"▾"}
.logcard .h2s{margin:0}
.logs{background:var(--card2);color:var(--ink2);border:1px solid var(--line);border-radius:var(--r-sm);padding:12px;margin:12px 0 0;
  max-height:280px;overflow:auto;font:12px/1.55 ui-monospace,Menlo,monospace;white-space:pre-wrap}
.tc h3{font-size:15px;margin:0;color:var(--ink)}.tcm b{font-size:22px;color:var(--ink)}

.home-panels{grid-template-columns:minmax(0,1.08fr) minmax(0,1fr)}
.tool-card .tool-image{display:block;width:100%;height:auto;aspect-ratio:3.35;object-fit:cover;
  border-radius:var(--r-sm);background:var(--bs);margin:8px 0 14px}
.tool-card .btn{margin-top:3px}

/* --- responsive --- */
@media(max-width:1100px){.two,.home-panels{grid-template-columns:1fr}}
@media(max-width:900px){
  .app{display:block}
  body>.app>aside.masthead{position:sticky;top:0;z-index:30;height:56px;flex-direction:row;align-items:center;
    justify-content:space-between;overflow:visible;padding:8px 14px;border-bottom:1px solid var(--line)}
  .masthead .logo{padding:0;min-height:0;border:0}
  .masthead .side-foot,.workspace-head{display:none}
  .masthead .primary-nav{display:none;position:absolute;top:100%;left:0;right:0;background:#fff;
    padding:0 12px 16px;max-height:calc(100dvh - 60px);overflow:auto;border-bottom:1px solid var(--line);box-shadow:0 12px 24px #1918331a}
  #menu-mobile[aria-expanded=true]+.primary-nav{display:flex}
  .masthead .nav{padding:10px;font-size:15px}
  .masthead .quick-add{margin-left:auto;margin-right:6px}
  main .otabs{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:thin}
  main .otabs a{white-space:nowrap;margin:0;padding:9px 10px;font-size:13px}
  main{padding:20px 14px 48px}
}
@media(max-width:640px){
  h1{font-size:24px}.top{align-items:flex-start}
  .grid{grid-template-columns:1fr}
  .it{grid-template-columns:64px minmax(0,1fr)}.it .ph{width:64px;height:82px}
  .kpis{grid-template-columns:repeat(2,minmax(0,1fr))}
  .fgrid{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
  .card table{display:block;overflow-x:auto;white-space:nowrap}
  .card{padding:16px}
}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
"""
CSS += UX.CSS
CSS += """
@media(min-width:901px){#menu-mobile,.masthead .quick-add{display:none}}
.masthead .navg{text-transform:uppercase;letter-spacing:.1em;font-size:10px}
.masthead .nav .t{display:flex;align-items:center;gap:9px;padding-left:4px}
.masthead .nav .t .t{border:0;padding:0}
.masthead .nav .t svg{width:17px;height:17px;flex:none}
.masthead .nav:not(.sub){min-height:40px}
main .btn.pri{background:#5546bb;border-color:#5546bb}
main .btn.pri:hover{background:#403590}
main .briefing .kpi.hl{background:#47399c;border-color:#47399c}
main .briefing .kpi.hl>*{color:white}
main .briefing .kpi.hl small{color:#eeedff}
main .briefing .kpi{padding:18px 14px}
@media(min-width:901px){
 body>.app>aside.masthead{background:#191930;color:#f6f5ff;border:0;padding-inline:14px}
 .masthead .logo{color:white;border-color:#33334a;font-size:16px;min-height:66px}
 .masthead .navg{color:#a7a7c3;padding-top:23px}
 .masthead .nav,.masthead .nav .n{color:#d8d8e9}
 .masthead .nav .t svg{color:#bbb8dd}
 .masthead .nav:hover,.masthead .navgrp[open]>summary{background:#25253f;color:white}
 .masthead .nav.on{background:#393561;color:white}
 .masthead .nav.on .t{border-left-color:transparent}
 .masthead .nav.on svg{color:#c6bbff}
 .masthead .side-foot{border-color:#35364e;color:#bebed6}
 .masthead .side-foot .btn{background:#282941;border-color:#41425b;color:#f2f1ff}
 .workspace-head{min-height:66px}
 main>div.top h1{font-size:32px;letter-spacing:-.045em}
}
main .briefing .kpi:last-child{background:var(--card2)}
main .daily-links .day-photo{display:flex;gap:12px;align-items:center;padding:10px;background:white}
main .daily-links .day-photo:hover{background:var(--bs)}
.day-photo img{width:76px;height:94px;object-fit:cover;border-radius:6px;flex:none}
#daily-rising>span{grid-column:1/-1}
main .daily-links .day-photo b{font-size:15px;line-height:1.25;color:var(--ink)}
main .daily-links .day-photo span{display:block}
main .daily-links .day-photo strong{color:var(--acc2);display:block}
#finder .nf-metrics>div:first-child b{color:#166849}
#finder .nf-meter{height:5px;width:86%;background:#e8ebee;margin-top:8px;border-radius:3px;overflow:hidden}
#finder .nf-meter i{display:block;background:#249872;height:100%}
@media(max-width:640px){main .briefing .kpi{padding:10px}main .briefing .kpi b{font-size:20px}}
"""


def nav_icon(key):
    paths = {
        "Accueil":"M3 10 12 3l9 7v11h-7v-7h-4v7H3Z",
        "Copilote":"M4 5h16v11H11l-5 4v-4H4ZM9 10v1m6-1v1",
        "Flux direct":"M2 12h5l3-9 4 18 3-9h5",
        "Filtres":"M3 5h18l-7 8v6l-4 2v-8Z",
        "Marques de niche":"M12 2l3 7 7 3-7 3-3 7-3-7-7-3 7-3Z",
        "Opportunités":"M3 20V4m0 16h18M6 15l5-6 4 3 6-8m-6 0h6v6",
        "Carnet de revente":"M5 3h15v18H5zM9 3v18M3 8h4m-4 8h4",
        "Achat automatique":"M14 2 4 14h7l-1 8 10-12h-7Z",
        "Réglages":"M3 7h3m4 0h11M3 17h11m4 0h3M6 5h4v4H6zm8 10h4v4h-4z"}
    return f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" aria-hidden="true"><path d="{paths[key]}"/></svg>'




# ================================================================ gabarit

def status_text():
    if STATE["running"]:
        return True, "Analyse en cours…"
    if STATE["next"]:
        mins = max(0, round((STATE["next"] - time.time()) / 60))
        return False, f"Prochaine analyse dans {mins} min"
    return False, "Démarrage…"


def layout(con, active, title, body, msg="", kind="ok"):
    trackers = con.execute(
        """SELECT t.name FROM trackers t WHERE COALESCE(t.kind,'filter')='filter'""").fetchall()
    tnames = {t["name"] for t in trackers}
    running, stxt = status_text()
    banner = f'<div class="msg {kind}">{esc(msg)}</div>' if msg else ""
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)} · Vinted Tracker</title>
<link rel="icon" href="/assets/logo-tracker.webp" type="image/webp">
<style>{CSS}</style></head><body><div class="app">
<aside class="masthead">
  <a class="logo" href="/"><img class="mark" src="/assets/logo-tracker.webp" width="34" height="34" alt="">Vinted Tracker</a>
  <a class="btn pri quick-add" href="/filters/new">+ Filtre</a>
  <button type="button" class="btn" aria-controls="primary" aria-expanded="false" id="menu-mobile">Menu ☰</button>
  <nav id="primary" class="primary-nav" aria-label="Navigation principale">
  <div class="navg">Surveiller</div>
  <a class="nav {'on' if active == '__home' or active in tnames else ''}" href="/"><span class="t">{nav_icon('Accueil')}Accueil</span></a>
  <a class="nav {'on' if active == '__feed' else ''}" href="/feed"><span class="t">{nav_icon('Flux direct')}Flux direct</span><span class="hdot {L.health()[0]}" id="hdot" title="{esc(L.health()[1])}"></span></a>
  <a class="nav {'on' if active in ('__filters', '__new') else ''}" href="/filters"><span class="t">{nav_icon('Filtres')}Filtres</span><span class="n">{len(trackers)}</span></a>
  <div class="navg">Trouver</div>
  <a class="nav {'on' if active == '__niches' else ''}" href="/opportunities/niches"><span class="t">{nav_icon('Marques de niche')}<span class="t">Marques de niche</span></span></a>
  {opp_nav(active)}
  <div class="navg">Acheter et revendre</div>
  <a class="nav {'on' if active == '__dashboard' else ''}" href="/dashboard"><span class="t">{nav_icon('Carnet de revente')}Carnet de revente</span></a>
  <a class="nav {'on' if active == '__purchase' else ''}" href="/purchase"><span class="t">{nav_icon('Achat automatique')}Achat automatique</span></a>
  <a class="nav {'on' if active == '__settings' else ''}" href="/settings"><span class="t">{nav_icon('Réglages')}Réglages</span></a>
  </nav>
  <div class="side-foot">
    <div class="st"><span class="dot {'on' if running else ''}" id="dot"></span><span id="stxt">{esc(stxt)}</span></div>
    <form method="post" action="/run"><button class="btn full" type="submit">Analyser maintenant</button></form>
  </div>
</aside>
<div class="workspace">
  <header class="workspace-head"><span class="location">{esc(title)}</span>
    <a class="btn pri" href="/filters/new">Nouveau filtre</a></header>
  <main>{banner}{body}</main>
</div></div>
<script>
const mobileMenu=document.getElementById('menu-mobile');
function showMenu(open){{mobileMenu.setAttribute('aria-expanded',String(open));mobileMenu.textContent=open?'Fermer ×':'Menu ☰'}}
mobileMenu.onclick=()=>showMenu(mobileMenu.getAttribute('aria-expanded')!=='true');
document.addEventListener('keydown',ev=>{{if(ev.key==='Escape'&&mobileMenu.getAttribute('aria-expanded')==='true'){{showMenu(false);mobileMenu.focus()}}}});
document.addEventListener('click',ev=>{{if(!ev.target.closest('.masthead'))showMenu(false)}});
const selectedTab=document.querySelector('.otabs a.on');
if(selectedTab)selectedTab.parentElement.scrollLeft=Math.max(0,selectedTab.offsetLeft-selectedTab.parentElement.offsetWidth/2);
let wasRunning={str(running).lower()};
let stateBusy=false;
async function poll(){{if(stateBusy||document.hidden)return;
stateBusy=true;
try{{const s=await (await fetch('/api/state',{{cache:'no-store',signal:AbortSignal.timeout(10000)}})).json();
document.getElementById('stxt').textContent=s.text;
document.getElementById('dot').className='dot'+(s.running?' on':'');
const hd=document.getElementById('hdot');if(hd&&s.health){{hd.className='hdot '+s.health[0];hd.title=s.health[1];}}
const lg=document.getElementById('logs');if(lg){{const b=lg.scrollTop+lg.clientHeight>=lg.scrollHeight-10;
const lines=s.logs.join('\\n');if(lg.textContent!==lines)lg.textContent=lines;if(b)lg.scrollTop=lg.scrollHeight;}}
const typing=[...document.querySelectorAll('input')].some(i=>i===document.activeElement||(i.type!=='hidden'&&i.value));
if(wasRunning&&!s.running&&!typing&&!document.querySelector('#feed,#niche-results'))location.reload();wasRunning=s.running;}}catch(e){{}}finally{{stateBusy=false;}}}}
document.addEventListener('visibilitychange',poll);
setInterval(poll,5000);
const lg=document.getElementById('logs');if(lg)lg.scrollTop=lg.scrollHeight;
</script></body></html>"""


OPP_ACTIVE = {"__opp_scan": "scan", "__opp_traces": "traces", "__opp_sellers": "sellers",
              "__opp_categories": "categories", "__opp_favorites": "favorites"}


def opp_nav(active):
    """Rubrique repliable « Opportunités » et ses sous-pages (ouverte sur ses pages ; repli mémorisé sinon)."""
    cur = OPP_ACTIVE.get(active)
    links = "".join(f'<a class="nav sub {"on" if k == cur else ""}" href="{h}" {"aria-current=page" if k == cur else ""}>'
                    f'<span class="t">{esc(t)}</span></a>' for k, t, h in UX.SUBPAGES)
    return (f'<details class="navgrp" id="navopp" {"open" if cur else ""}><summary class="nav {"on" if cur else ""}">'
            f'<span class="t">{nav_icon("Opportunités")}Opportunités</span></summary>{links}</details>'
            '<script>(()=>{const d=document.getElementById("navopp");if(!d.open&&localStorage.getItem("vt-navopp")==="1")d.open=true;'
            'd.addEventListener("toggle",()=>localStorage.setItem("vt-navopp",d.open?"1":"0"));})();</script>')


def sparkline(values, w=120, h=32):
    """Petite courbe SVG (aucune dépendance) : tendance des ventes sur la période."""
    vals = list(values) or [0]
    mx = max(vals) or 1
    step = w / max(1, len(vals) - 1)
    pts = [(round(i * step, 1), round(h - 3 - v / mx * (h - 6), 1)) for i, v in enumerate(vals)]
    line = " ".join(f"{x},{y}" for x, y in pts)
    area = f"0,{h} {line} {w},{h}"
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}" aria-hidden="true">'
            f'<polygon points="{area}" class="sa"/><polyline points="{line}" class="sl"/>'
            f'<circle cx="{pts[-1][0]}" cy="{pts[-1][1]}" r="2.6" class="sd"/></svg>')


def delta(cur, prev):
    """Variation sur 24 h, prête à afficher : ▲ +3 / ▼ −2 / = ."""
    d = cur - prev
    if d > 0:
        return f'<span class="dl up">▲ +{d}</span>'
    if d < 0:
        return f'<span class="dl down">▼ −{-d}</span>'
    return '<span class="dl flat">= 0</span>'


def chart(per_day):
    mx = max(per_day.values()) or 1
    bars = []
    for d, n in per_day.items():
        h = max(3, round(n / mx * 120)) if n else 3
        lab = datetime.fromisoformat(d).strftime("%d/%m")
        bars.append(f'<div class="bar" title="{n} vente(s) le {lab}"><b>{n or ""}</b>'
                    f'<i class="{"" if n else "z"}" style="height:{h}px"></i><em>{lab}</em></div>')
    return f'<div class="chart">{"".join(bars)}</div>'


# ================================================================ pages

def page_home(con, cfg):
    brief = DAILY.personal(ledger.items(con), datetime.now().date())
    trackers = [r["name"] for r in con.execute(f"SELECT name FROM trackers WHERE {T.FILTER_SQL} ORDER BY name")]
    if not trackers:
        body = f"""<div class="top"><div><h1>Bienvenue</h1>
        <p class="sub">Crée ton premier tracker pour voir ce qui se vend vraiment sur Vinted.</p></div></div>
        <div class="card"><h2>Comment ça marche</h2><ol class="steps">
        <li>Sur vinted.fr, règle une recherche : marque, catégorie, prix, état…</li>
        <li>Copie l'adresse de la page de résultats et colle-la dans un nouveau tracker.</li>
        <li>L'outil relit tes recherches toutes les {cfg['intervalle_cycle_minutes']} min et repère les annonces qui se vendent.</li>
        <li>Après quelques jours, tu vois les marques qui partent, à quel prix et en combien de temps.</li></ol>
        <a class="btn pri" href="/filters/new">Créer mon premier filtre</a></div>"""
        return layout(con, "__home", "Accueil", brief + body + DAILY.MARKET + logs_card())
    datas = overview_stats.get(con, cfg)
    if not datas:
        return layout(con, "__home", "Accueil", brief + DAILY.MARKET + logs_card())
    tot = sum(d["total"] for d in datas.values())
    sold = sum(d["sold"] for d in datas.values())
    per_day = collections.OrderedDict.fromkeys(next(iter(datas.values()))["per_day"], 0)
    # Une annonce peut appartenir à plusieurs filtres et à l’exploration générale.
    for day, count in con.execute("""
        SELECT date(first_detection, 'localtime'), COUNT(*) FROM (
            SELECT id, MIN(sold_at) AS first_detection FROM items
            WHERE status='sold' AND sold_at IS NOT NULL GROUP BY id
        ) GROUP BY 1
    """):
        if day in per_day:
            per_day[day] = count
    all_cards = sorted((c for d in datas.values() for c in d["cards"]), key=lambda c: c["ago"] if c["ago"] is not None else 1e9)
    prices = [price for d in datas.values() for price in d["recent_prices"]]
    sold_24 = sum(d["sold_24"] for d in datas.values())
    sold_prev = sum(d["sold_prev"] for d in datas.values())
    new_24 = sum(d["new_24"] for d in datas.values())
    tcards = "".join(f"""<a class="tc" href="/t?name={quote(n)}">
      <div class="tch"><h3>{esc(n)}</h3>{sparkline(d['per_day'].values())}</div>
      <div class="tcm"><b>{d['sold']}</b><span>ventes</span>{delta(d['sold_24'], d['sold_prev'])}</div>
      <div class="l">Taux de vente<b>{pct(d['rate'])}</b></div>
      <div class="l">Prix médian vendu<b>{eur(d['median_price'])}</b></div>
      <div class="l">Délai médian<b>{duration(d['median_days'])}</b></div>
      <div class="l">Meilleure marque<b>{esc(d['brands'][0]['brand']) if d['brands'] else '—'}</b></div></a>"""
                     for n, d in datas.items())
    body = f"""<div class="top"><div><h1>Accueil</h1>
      <p class="sub">Ton point du jour</p></div></div>
    {brief}{DAILY.MARKET}
    <h2>Le marché sur tes {len(trackers)} filtres</h2>
    <div class="kpis home-kpis">
      <div class="kpi hl"><span>Ventes 24 h</span><b>{sold_24}</b><small>{delta(sold_24, sold_prev)} vs 24 h précédentes</small></div>
      <div class="kpi"><span>Nouvelles annonces 24 h</span><b>{new_24}</b><small>sur tous les filtres</small></div>
      <div class="kpi"><span>Taux de vente</span><b>{pct(sold / tot if tot else None)}</b><small>{sold} vendues sur {tot} suivies</small></div>
      <div class="kpi"><span>Prix médian vendu</span><b>{eur(med(prices))}</b><small>tous filtres</small></div>
    </div>
    <div class="two home-panels"><section class="card"><h2>Ventes détectées</h2><p class="h2s">Filtres et exploration générale · Chaque annonce est comptée une fois, le jour de sa détection.</p>{chart(per_day)}</section>
    <section class="card tool-card"><h2>Flux direct</h2>
      <img class="tool-image" src="/assets/flux-direct.webp" alt="">
      <p class="h2s">Retrouve les dernières annonces repérées par tes filtres, avec leur marge estimée.</p>
      <a class="btn" href="/feed">Ouvrir le flux direct</a>
    </section></div>
    <div class="card"><h2>Tes filtres</h2><p class="h2s">Ventes sur 14 jours et évolution sur 24 h. Clique pour le détail.</p><div class="tg">{tcards}</div></div>
    <div class="card"><h2>Dernières ventes</h2><p class="h2s">Tous filtres confondus.</p>
      {cards_block(all_cards[:12], with_filters=False)}</div>
    {logs_card()}"""
    return layout(con, "__home", "Accueil", body)


def page_tracker(con, cfg, name):
    t = con.execute("SELECT * FROM trackers WHERE name=?", (name,)).fetchone()
    if not t:
        return None
    d = tracker_data(con, name, cfg)
    live_on = (t["live"] if "live" in t.keys() else 1) != 0
    warn = ""
    if d["total"] == 0:
        warn = '<div class="warn">Première collecte en cours : les annonces arrivent dans quelques minutes.</div>'
    elif d["sold"] < 10:
        warn = ('<div class="warn">Moins de 10 ventes détectées : laisse tourner quelques jours avant de te fier '
                'aux chiffres.</div>')
    brands = "".join(
        f"<tr><td>{esc(b['brand'])}</td>"
        f"<td class='n'><div class='sc'><div class='tr'><i style='width:{b['score']}%'></i></div>{b['score']}</div></td>"
        f"<td class='n'>{b['sold']} / {b['total']}</td><td class='n'>{pct(b['rate'])}</td>"
        f"<td class='n'>{eur(b['median_price'])}</td><td class='n'>{duration(b['median_days'])}</td></tr>"
        for b in d["brands"][:25]) or (
        f"<tr><td colspan='6' class='empty'>Pas encore de marque avec au moins "
        f"{cfg['min_annonces_marque']} annonces suivies.</td></tr>")
    body = f"""<div class="top"><div><h1>{esc(name)}</h1>
      <p class="sub"><a href="{esc(t['url'])}" target="_blank" rel="noopener">Ouvrir la recherche sur Vinted ↗</a>
      · suivi depuis le {T.parse_iso(t['created_at']).astimezone().strftime('%d/%m/%Y')}</p></div>
      <div style="display:flex;gap:8px">
      <form method="post" action="/live"><input type="hidden" name="name" value="{esc(name)}">
      <button class="btn {'pri' if live_on else ''}" type="submit">Flux direct : {'activé' if live_on else 'désactivé'}</button></form>
      <form method="post" action="/remove" onsubmit="return confirm('Supprimer ce tracker et toutes ses données ?')">
      <input type="hidden" name="name" value="{esc(name)}"><button class="btn dan" type="submit">Supprimer</button></form></div></div>
    {warn}
    <div class="kpis">
      <div class="kpi"><span>Annonces suivies</span><b>{d['total']}</b><small>{d['active']} en vente · {d['gone']} disparues</small></div>
      <div class="kpi hl"><span>Ventes détectées</span><b>{d['sold']}</b><small>{d['unsold']} invendues après {cfg['duree_suivi_jours']} j</small></div>
      <div class="kpi"><span>Taux de vente</span><b>{pct(d['rate'])}</b><small>vendues / suivies</small></div>
      <div class="kpi"><span>Prix médian vendu</span><b>{eur(d['median_price'])}</b><small>affiché : {eur(d['median_listed'])}</small></div>
      <div class="kpi"><span>Délai de vente médian</span><b>{duration(d['median_days'])}</b><small>depuis la mise en ligne</small></div>
    </div>
    <div class="card"><h2>Évolution des ventes</h2><p class="h2s">Ventes détectées par jour, 14 derniers jours</p>{chart(d['per_day'])}</div>
    <div class="card"><h2>Marques qui se vendent</h2>
      <p class="h2s">Score 0-100 : taux de vente pondéré par le nombre de ventes</p>
      <table><thead><tr><th>Marque</th><th class="n">Score</th><th class="n">Vendues / suivies</th><th class="n">Taux</th>
      <th class="n">Prix médian vendu</th><th class="n">Délai médian</th></tr></thead><tbody>{brands}</tbody></table></div>
    <div class="two">
    <div class="card"><h2>Prix qui se vendent</h2>
      <p class="h2s">Taux de vente par tranche de prix affiché · en vert, la meilleure tranche (5 ventes min.)</p>
      <table><thead><tr><th>Prix</th><th class="n">Vendues / suivies</th><th class="n">Taux</th><th class="n">Délai médian</th></tr></thead>
      <tbody>{group_table(d['bands'], 4)}</tbody></table></div>
    <div class="card"><h2>Tailles qui se vendent</h2>
      <p class="h2s">Tailles avec au moins {cfg['min_annonces_marque']} annonces suivies</p>
      <table><thead><tr><th>Taille</th><th class="n">Vendues / suivies</th><th class="n">Taux</th><th class="n">Prix médian vendu</th></tr></thead>
      <tbody>{group_table(d['sizes'], 4, price=True)}</tbody></table></div>
    </div>
    <div class="card"><h2>Dernières ventes</h2><p class="h2s">Annonces vendues récemment sur ce tracker ({d['sold']} au total)
      · <a class="lk" href="/export?name={quote(name)}">Exporter en CSV</a></p>
      {cards_block(d['cards'], with_filters=True)}</div>"""
    return layout(con, name, name, body)


def group_table(groups, cols, price=False):
    if not groups:
        return f"<tr><td colspan='{cols}' class='empty'>Pas encore assez de données.</td></tr>"
    return "".join(
        f"<tr class='{'best' if g.get('best') else ''}'><td>{esc(g['key'])}</td><td class='n'>{g['sold']} / {g['total']}</td>"
        f"<td class='n'>{pct(g['rate'])}</td>"
        f"<td class='n'>{eur(g['median_price']) if price else duration(g['median_days'])}</td></tr>" for g in groups)


def export_csv(con, name):
    """Toutes les annonces vendues d'un tracker, pour un tableur (séparateur ; et virgule décimale)."""
    import csv
    import io
    buf = io.StringIO()
    buf.write("\ufeff")  # BOM : Excel lit les accents correctement
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Titre", "Marque", "Taille", "État", "Prix (€)", "Vu le", "Vendu le", "Vendu en (h)", "Favoris", "Lien"])
    rows = con.execute("SELECT * FROM items WHERE tracker=? AND status='sold' ORDER BY sold_at DESC", (name,)).fetchall()
    num = lambda x: "" if x is None else f"{x:.2f}".replace(".", ",")
    local = lambda x: T.parse_iso(x).astimezone().strftime("%d/%m/%Y %H:%M") if x else ""
    for r in rows:
        hours = days_between(r["first_seen"], r["sold_at"]) * 24 if r["sold_at"] else None
        w.writerow([r["title"], r["brand"], r["size"], r["condition"], num(r["price"]), local(r["first_seen"]),
                    local(r["sold_at"]), num(hours), r["favs"] if r["favs"] is not None else "", r["url"]])
    return buf.getvalue().encode("utf-8")


def cards_block(cards, with_filters):
    if not cards:
        return '<div class="empty">Aucune vente détectée pour l\'instant. Les premières apparaissent après quelques heures.</div>'
    data = json.dumps(cards, ensure_ascii=False).replace("</", "<\\/")
    filters = ""
    if with_filters:
        filters = """<div class="filters">
      <select id="fb"><option value="">Toutes les marques</option></select>
      <select id="fc"><option value="">Tous les états</option></select>
      <input id="fmin" type="number" min="0" placeholder="Prix min">
      <input id="fmax" type="number" min="0" placeholder="Prix max">
      <select id="fs"><option value="recent">Plus récent</option><option value="fast">Vendu le plus vite</option>
        <option value="pdesc">Prix décroissant</option><option value="pasc">Prix croissant</option></select>
      <span class="count" id="fn"></span></div>"""
    uid = f"g{abs(hash(data)) % 100000}"
    return f"""{filters}<div class="grid" id="{uid}"></div>
<div style="text-align:center;margin-top:14px"><button class="btn" id="{uid}m" style="display:none">Voir plus</button></div>
<script>(()=>{{
const D={data};const G=document.getElementById('{uid}'),M=document.getElementById('{uid}m');let lim=24;
const e=s=>(s??'').toString().replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]);
const eur=x=>x==null?'—':x.toFixed(2).replace('.',',')+' €';
const dur=d=>{{if(d==null)return'—';const m=d*1440;if(m<60)return Math.max(1,Math.round(m))+' min';if(m<1440)return Math.round(m/60)+' h';
const H=Math.round(d*24),j=Math.floor(H/24),h=H%24;return h?j+' j '+h+' h':j+' j';}};
const sel=id=>document.getElementById(id);
if(sel('fb')){{[...new Set(D.map(c=>c.brand))].sort().forEach(b=>sel('fb').add(new Option(b,b)));
[...new Set(D.map(c=>c.cond).filter(Boolean))].sort().forEach(b=>sel('fc').add(new Option(b,b)));
['fb','fc','fmin','fmax','fs'].forEach(i=>sel(i).addEventListener('input',()=>{{lim=24;draw();}}));}}
function card(c,i){{const p=c.photos||[];const ph=p.length?`<div class="ph ${{p.length<2?'one':''}}">${{p.map((u,k)=>`<img loading="lazy" src="${{e(u)}}" alt="">`).join('')}}${{c.favs?`<span class="fav">♥ ${{c.favs}}</span>`:''}}</div>`:'<div class="ph one"><img alt=""></div>';
const fresh=c.ago!=null&&c.ago<1/24;
return `<div class="it ${{fresh&&i===0?'fresh':''}}">${{ph}}<div class="inf"><div class="row1"><span class="brand">${{e(c.brand)}}</span>
${{fresh?'<span class="new">Nouveau</span>':''}}</div>
<div class="ttl" title="${{e(c.title)}}">${{e(c.title)}}</div><div class="meta">${{[c.size?'Taille '+e(c.size):'',e(c.cond||'')].filter(Boolean).join(' · ')}}</div>
<div class="row2"><span class="pr">${{eur(c.price)}}</span><span class="in">Vendu en ${{dur(c.in)}}</span></div>
<div class="row3"><span class="ago">il y a ${{dur(c.ago)}}</span><a class="lk" href="${{e(c.url)}}" target="_blank" rel="noopener">Voir l’annonce</a></div></div></div>`;}}
function draw(){{let L=D.slice();if(sel('fb')){{const b=sel('fb').value,cd=sel('fc').value,mn=parseFloat(sel('fmin').value),mx=parseFloat(sel('fmax').value),s=sel('fs').value;
L=L.filter(c=>(!b||c.brand===b)&&(!cd||c.cond===cd)&&(isNaN(mn)||c.price>=mn)&&(isNaN(mx)||c.price<=mx));
if(s==='fast')L.sort((a,b)=>(a.in??1e9)-(b.in??1e9));if(s==='pdesc')L.sort((a,b)=>(b.price??0)-(a.price??0));
if(s==='pasc')L.sort((a,b)=>(a.price??0)-(b.price??0));sel('fn').textContent=L.length+' vente(s)';}}
G.innerHTML=L.slice(0,lim).map(card).join('')||'<div class="empty">Aucune vente avec ces filtres.</div>';
M.style.display=L.length>lim?'':'none';}}
M.onclick=()=>{{lim+=24;draw();}};draw();}})();</script>"""


def market_advice(cfg, item, sales):
    result = L.valuation(cfg, item.get("price"), item.get("total"), item.get("currency"), sales)
    if not result:
        return {}
    result["cap"] = min(item["price"], N.buy_limit(result["floor"], cfg))
    return result


def listing_insight(con, cfg, item_id):
    rows = con.execute("""SELECT * FROM items WHERE id=? ORDER BY first_seen DESC""", (item_id,))
    best = None
    for row in rows:
        item = dict(row)
        sales = L.comparable_sales(con, row["tracker"], row["brand"], row["title"], item_id, row["catalog_id"],
                                   brand_id=row["brand_id"], condition=row["condition"])
        if best is None or len(sales) > best["count"]:
            kind, warning = L.classify(row["title"],row["brand"],row["catalog_id"])
            best = dict(title=row["title"], brand=row["brand"], category=kind, warning=warning,
                        price=row["price"], currency=row["currency"], status=row["status"], count=len(sales),
                        advice=market_advice(cfg,item,sales),
                        examples=[{k:s.get(k) for k in ("title","price","sold_at","size","condition")} for s in sales[:5]])
    return best or {}


def repost_ids(con, rows):
    # Only flag an earlier, unavailable listing by the same seller, never two active sizes.
    sellers = {r["seller_id"] for r in rows if r["seller_id"]}
    if not sellers:
        return set()
    marks = ",".join("?" for _ in sellers)
    older = con.execute(f"""SELECT id,seller_id,title,size,first_seen FROM items
        WHERE seller_id IN ({marks}) AND status IN ('gone','hidden','unsold')
        AND first_seen>=?""", (*sellers, T.iso(T.now()-timedelta(days=60))))
    def key(r):
        return r["seller_id"], " ".join((r["title"] or "").casefold().split()), r["size"]
    groups = collections.defaultdict(list)
    for old in older:
        groups[key(old)].append(old)
    return {r["id"] for r in rows if r["title"] and r["size"] and any(
        o["id"] != r["id"] and o["first_seen"] < r["first_seen"] for o in groups[key(r)])}


def feed_rows(con, cfg, after=0, limit=80):
    # Historique récent en tête au chargement ; nouveautés dans l'ordre au polling.
    order = "ASC" if after else "DESC"
    rows = con.execute(
        """SELECT i.live_seq AS rid, i.* FROM items i INDEXED BY idx_items_live_seq JOIN trackers t ON t.name=i.tracker
           WHERE i.live_seen=1 AND i.live_seq>? ORDER BY i.live_seq """ + order + " LIMIT ?", (after, limit)).fetchall()
    seen_ids = set()
    out = []
    repeats = repost_ids(con, rows)
    groups = MS.index(con) if rows else {}
    for r in rows:
        if r["id"] in seen_ids:  # anciennes bases : une même annonce publiée par deux filtres
            continue
        seen_ids.add(r["id"])
        try:
            photos = json.loads(r["photos"] or "[]")
        except ValueError:
            photos = []
        sales = L.comparable_sales(con, r["tracker"], r["brand"], r["title"], r["id"], r["catalog_id"],
                                   brand_id=r["brand_id"], condition=r["condition"], groups=groups)
        _, warning = L.classify(r["title"],r["brand"],r["catalog_id"])
        advice = market_advice(cfg, dict(r), sales)
        est, margin = advice.get("resale"), advice.get("gain")
        n = len(sales) if r["currency"] in (None,"EUR") and L.valid_price(r["price"]) else 0
        scope = "ventes comparables" if advice else None
        deal = bool(advice.get("deal")) and r["status"] == "active"
        out.append({"id": r["id"], "rid": r["rid"], "tracker": r["tracker"], "title": r["title"], "brand": r["brand"],
                    "size": r["size"], "cond": r["condition"], "price": r["price"], "total": r["total"],
                    "url": r["url"], "photo": (photos[0] if photos else r["photo"]), "favs": r["favs"],
                    "seen": T.parse_iso(r["live_at"] or r["first_seen"]).timestamp(), "status": r["status"],
                    "est": est, "n": n, "scope": scope, "margin": margin, "deal": deal,
                    "advice": advice, "warning": warning, "repeat": r["id"] in repeats,
                    "published": dict(r).get("published_epoch"),
                    "currency": r["currency"] or "EUR", "examples": sales[:5] if n else []})
    return out


def live_status():
    code, txt = L.health()
    S = L.STATE
    if code == "ok" and S.get("last_new"):
        sec = int(time.time() - S["last_new"])
        txt += f" · dernière nouveauté il y a {sec // 60} min {sec % 60:02d} s" if sec >= 60 else f" · dernière nouveauté il y a {sec} s"
    return txt


def page_feed(con, cfg):
    data = json.dumps(feed_rows(con, cfg, limit=60), ensure_ascii=False).replace("</", "<\\/")
    notif_on = "true" if cfg.get("notifications", True) else "false"
    mode = json.dumps(cfg.get("notif_mac", "toutes"))
    body = f"""<div class="top live-heading">
      <h1>Flux direct</h1>
      <div class="live-tools">
        <input id="feed-search" type="search" placeholder="Article, marque, filtre…" aria-label="Rechercher dans le flux">
        <input id="feed-max" type="number" min="0" step="0.01" inputmode="decimal" placeholder="Max €" aria-label="Prix maximum en euros hors frais">
        <button type="button" class="btn" id="freeze" aria-pressed="false">Figer la grille</button>
      </div>
    </div>
    <div class="lbar">
      <span class="lstat"><span class="hpill" id="hpill">…</span><span id="lstat">{esc(live_status())}</span></span>
      <label class="chk"><input type="checkbox" id="onlydeal"> Bonnes affaires seulement</label>
      <label class="chk"><input type="checkbox" id="snd" checked> Son</label>
      <button class="btn" id="perm" type="button" hidden>Autoriser les notifications du navigateur</button>
      <button class="btn" id="notifToggle" type="button" aria-pressed="true">Notifications : activées</button>
      <form method="post" action="/purchase/toggle" style="display:inline"><button class="btn" type="submit">Achat auto : {'activé' if cfg.get('purchase_enabled') else 'désactivé'}</button></form>
    </div>
    <details class="card"><summary>Tri et alertes de marge</summary>
      <div class="stock-tools">
        <select id="vt-order" aria-label="Ordre du flux"><option value="recent">Plus récentes</option><option value="gain">Marge la plus élevée</option><option value="roi">Rendement le plus élevé</option></select>
        <label>Marge mini (€) <input style="width:90px" type="number" step="0.01" min="0" id="vt-min"></label>
        <label>Rendement mini (%) <input style="width:90px" type="number" min="0" id="vt-roi"></label>
        <label class="chk"><input type="checkbox" id="vt-safe"> Marge prudente positive · 5 ventes et 3 vendeurs minimum</label>
        <label class="chk"><input type="checkbox" id="vt-hide"> Masquer les republications possibles</label>
      </div>
      <p class="hint">Ces seuils filtrent la grille, le son et les notifications du navigateur sur cet onglet. Ils ne modifient ni les alertes macOS natives ni l’achat automatique. Vide les seuils pour revoir les annonces sans estimation.</p>
    </details>
    <div class="dpills" id="dpills" hidden></div>
    <p class="hint" id="nhint"></p>
    <button class="btn pri" type="button" id="latest" hidden></button>
    <div class="fgrid" id="feed"></div>
    <div class="empty" id="fempty" style="display:none">Rien pour l'instant. Les nouvelles annonces de tes filtres apparaîtront ici en direct.</div>
<script>(()=>{{
let initial={data};let last=initial.length?Math.max(...initial.map(x=>x.rid)):0;let D=initial.slice();
let notificationsOn={notif_on};let MODE={mode};
const $=id=>document.getElementById(id);
const F=$('feed'),E=$('fempty'),OD=$('onlydeal'),NT=$('notifToggle'),PB=$('perm'),NH=$('nhint');
const search=$('feed-search'),maxPrice=$('feed-max'),freeze=$('freeze'),latest=$('latest');
let frozen=false;
let pending=0;
const Q=[];let draining=false;
const seenIds=new Set();D=D.filter(c=>{{if(seenIds.has(c.id))return false;seenIds.add(c.id);return true;}});
const hasN='Notification' in window;
const browserReady=()=>notificationsOn&&hasN&&Notification.permission==='granted';
function paint(){{
 NT.textContent='Notifications : '+(notificationsOn?'activées':'coupées');NT.classList.toggle('pri',notificationsOn);
 NT.setAttribute('aria-pressed',notificationsOn);
 PB.hidden=!hasN||Notification.permission!=='default';
 NH.textContent=!notificationsOn?'Aucune notification (navigateur ni macOS). Les annonces restent visibles ici.'
  :browserReady()?'Notifications du navigateur actives tant que cette page est ouverte · un clic ouvre l’annonce sur Vinted.'
  :'Notifications macOS (cette page ne peut pas notifier : '+(hasN?(Notification.permission==='denied'?'permission refusée':'permission non accordée'):'navigateur incompatible')+').';
}}
paint();
// Bouton : l'état affiché est toujours celui confirmé par le serveur (pas d'état optimiste).
NT.onclick=async()=>{{if(NT.disabled)return;const want=!notificationsOn;NT.disabled=true;NT.setAttribute('aria-busy','true');
 let ok=false;
 try{{const r=await fetch('/notifications',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'enabled='+(want?'1':'0')}});
  if(r.ok){{notificationsOn=(await r.json()).notifications;ok=true;}}}}catch(_){{}}
 NT.disabled=false;NT.removeAttribute('aria-busy');paint();
 if(!ok){{NT.classList.add('err');NT.textContent='Échec : notifications toujours '+(notificationsOn?'activées':'coupées');
  setTimeout(()=>{{NT.classList.remove('err');paint();}},3000);}}}};
PB.onclick=async()=>{{if(hasN)await Notification.requestPermission();if(AC)AC.resume();paint();}};
const e=s=>(s??'').toString().replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]);
const eur=x=>x==null?'—':(Math.round(x*100)/100).toFixed(2).replace('.',',')+' €';
const ago=t=>{{const s=Math.max(0,Date.now()/1000-t);if(s<60)return'il y a '+Math.round(s)+' s';if(s<3600)return'il y a '+Math.round(s/60)+' min';
if(s<86400)return'il y a '+Math.round(s/3600)+' h';return'il y a '+Math.round(s/86400)+' j';}};
try{{OD.checked=localStorage.getItem('od')==='1';}}catch(_){{}}
const order=$('vt-order'),minGain=$('vt-min'),minRoi=$('vt-roi'),hideRepeat=$('vt-hide');
const safeOnly=$('vt-safe');
const controls=[order,minGain,minRoi,hideRepeat,safeOnly];
for(const el of controls){{
 try{{const v=sessionStorage.getItem(el.id);if(v!==null){{if(el.type==='checkbox')el.checked=v==='1';else el.value=v;}}}}catch{{}}
 el.onchange=()=>{{try{{sessionStorage.setItem(el.id,el.type==='checkbox'?Number(el.checked):el.value)}}catch{{}}draw()}};
}}
function eligible(c){{
 if(safeOnly.checked&&!(c.status==='active'&&!c.repeat&&c.n>=5&&c.advice?.diverse&&
      c.advice.quality!=='limité'&&c.advice.downside>0))return false;
 return !(hideRepeat.checked&&c.repeat)&&[minGain,minRoi].every((el,i)=>el.value===''||
 (c.status==='active'&&c.advice?.gain!=null&&c.advice[i?'roi':'gain']>=el.valueAsNumber));
}}
function comparison(c){{
 if(c.warning)return `<div class="est"><b>Catégorie à vérifier</b><p>${{e(c.warning)}}. Estimation suspendue.</p></div>`;
 if(c.currency!=='EUR')return '<div class="est">Estimation en euros indisponible</div>';
 const count=c.n===1?'1 vente comparable':c.n+' ventes comparables';
 if(!c.n)return '<div class="est">Pas de vente comparable identifiée</div>';
 const rows=c.examples.map(sale=>{{
   const info=[sale.outside?'Autre recherche':'Ce filtre',sale.size,sale.condition,sale.sold_at?.slice(0,10).split('-').reverse().join('/')].filter(Boolean).join(' · ');
   return `<li><div>${{e(sale.title)}}<small>${{e(info)}}</small></div><b>${{eur(sale.price)}}</b></li>`;
 }}).join('');
 const a=c.advice||{{}};
 const numbers=a.gain==null?'<span>Estimation dès 3 ventes</span>':
   `<div>Revente <b>~${{eur(c.est)}}</b></div>
    <div>Marge brute <strong class="${{a.gain>=0?'pos':'neg'}}">${{eur(a.gain)}} · ${{a.roi}} %</strong></div>
    <div>${{a.cap<=0?'Objectif non atteint':a.cap>=c.price?'Dans le budget':'Négocier à '+eur(a.cap)+' max.'}} · suivi ${{e(a.quality)}}</div>`;
 return `<div class="est">${{numbers}}<details>
   <summary>${{count}}${{a.vendors?' · '+a.vendors+' vendeur'+(a.vendors===1?'':'s'):''}}</summary>
   ${{a.gain!=null?'<p>Scénario prudent · revente à '+eur(a.floor)+' → marge brute '+eur(a.downside)+'. Offre maximale '+eur(a.cap)+'.</p>':''}}
   <p>${{c.n>5?'5 dernières ventes. ':''}}Prix affichés avant vente. Jusqu’à 30 ventes sur 30 jours, même marque, pièce, modèle et public identifiés. ${{a.outside?a.outside+' hors de ce filtre. ':''}} Protection ${{a.estimated?'estimée':'incluse'}}, livraison ${{a.shipping?eur(a.shipping):'non déduite'}}, hors boost et autres frais. Plafond prudent calculé sur le quart inférieur des prix et limité au prix demandé.</p>
   <ul>${{rows}}</ul><a class="lk" href="/opportunities/sellers?vue=pieces&amp;brand=${{encodeURIComponent(c.brand||'')}}">Comparer les pièces de cette marque →</a></details></div>`;
}}
function card(c){{
 const price=c.currency==='EUR'?eur(c.price):e(c.price)+' '+e(c.currency);
 const status={{sold:'Vendu',reserved:'Réservé',hidden:'Masqué',gone:'Indisponible',unsold:'Suivi terminé'}}[c.status];
 const tags=[c.brand,c.size,c.cond].filter(Boolean).map(x=>`<span>${{e(x)}}</span>`).join('');
 return `<article class="fc ${{c.deal?'deal':''}}" data-id="${{c.id}}">
 <a class="fimg" href="${{e(c.url)}}" target="_blank" rel="noopener" aria-label="Voir ${{e(c.title)}} sur Vinted">
 ${{c.photo?`<img loading="lazy" src="${{e(c.photo)}}" alt="">`:''}}
 <span class="chip l" title="${{e(c.tracker)}}">${{e(c.tracker)}}</span>
 <span class="chip r" data-t="${{c.seen}}" title="Détectée le ${{new Date(c.seen*1000).toLocaleString('fr-FR')}}">${{ago(c.seen)}}</span>
 ${{c.deal?'<span class="chip d">Bonne affaire</span>':''}}</a>
 <div class="fb"><div class="ft" title="${{e(c.title)}}">${{e(c.title)}}</div>
 <div class="fp"><b>${{price}}</b>${{c.total&&c.currency==='EUR'?`<span>~${{eur(c.total)}} avec protection</span>`:''}}</div>
 <div class="tags">${{tags}}${{c.repeat?'<span>Republication possible</span>':''}}${{c.published&&c.seen>=c.published?'<span title="Entre publication déclarée et détection">Détection '+Math.round(c.seen-c.published)+' s</span>':''}}${{status?`<span style="color:var(--red)">${{status}}</span>`:''}}</div>
 ${{comparison(c)}}</div><a class="buy" href="${{e(c.url)}}" target="_blank" rel="noopener">Voir sur Vinted ↗</a></article>`;
}}
const normalize=value=>value.toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g,'');
const searchCache=new WeakMap();
let words=[];
function matches(c){{
 if(!eligible(c)||(OD.checked&&!c.deal))return false;
 if(maxPrice.value!==''&&(c.price==null||c.currency!=='EUR'||c.price>maxPrice.valueAsNumber))return false;
 if(!words.length)return true;
 if(!searchCache.has(c))searchCache.set(c,normalize([c.title,c.brand,c.tracker,c.size,c.cond].join(' ')));
 const text=searchCache.get(c);
 return words.every(word=>text.includes(word));
}}
function updatePending(){{
 latest.hidden=!pending;
 latest.textContent=pending===1?'Voir 1 nouvelle annonce':'Voir '+pending+' nouvelles annonces';
}}
function draw(){{
 words=normalize(search.value).trim().split(/\\s+/).filter(Boolean);
 const visible=[];
 const priority=c=>c.status==='active'?(c.advice?.[order.value]??-Infinity):-Infinity;
 const source=order.value==='recent'?D:D.slice().sort((a,b)=>priority(b)-priority(a)||b.rid-a.rid);
 for(const item of source){{if(matches(item))visible.push(item);if(visible.length===150)break;}}
 F.innerHTML=visible.map(card).join('');
 E.style.display=visible.length?'none':'';
 E.textContent=D.length?'Aucune annonce ne correspond à cette sélection.':'En attente des premières annonces.';
 pending=0;
 updatePending();
}}
function insertCard(c){{
 if(!matches(c))return;
 if(frozen||pending||F.getBoundingClientRect().top < -80||F.querySelector('details[open]')){{
   pending++;
   updatePending();
   return;
 }}
 if(order.value!=='recent'){{draw();return;}}
 F.insertAdjacentHTML('afterbegin',card(c));
 if(F.childElementCount>150)F.lastElementChild.remove();
 E.style.display='none';
}}
function setFrozen(value){{
 frozen=value;
 freeze.setAttribute('aria-pressed',String(value));
 freeze.textContent=value?'Reprendre':'Figer la grille';
 if(!value&&pending)draw();
}}
freeze.onclick=()=>setFrozen(!frozen);
latest.onclick=()=>{{
 setFrozen(false);
 if(pending)draw();
 window.scrollTo(0,0);
}};
let frame=0;
search.oninput=maxPrice.oninput=()=>{{cancelAnimationFrame(frame);frame=requestAnimationFrame(draw);}};
try{{$('snd').checked=localStorage.getItem('vt-feed-sound')!=='off';}}catch(_){{}}
$('snd').onchange=()=>{{try{{localStorage.setItem('vt-feed-sound',$('snd').checked?'on':'off');}}catch(_){{}}}};
OD.onchange=()=>{{try{{localStorage.setItem('od',OD.checked?'1':'0');}}catch(_){{}}draw();}};
const AC=window.AudioContext?new AudioContext():null;
function beep(deal){{if(!$('snd').checked||!AC)return;try{{const o=AC.createOscillator(),g=AC.createGain();
o.frequency.value=deal?1046:660;g.gain.setValueAtTime(.12,AC.currentTime);g.gain.exponentialRampToValueAtTime(.001,AC.currentTime+.35);
o.connect(g);g.connect(AC.destination);o.start();o.stop(AC.currentTime+.35);}}catch(_){{}}}}
// Une notification par annonce (tag = identifiant Vinted : jamais deux fois la même), clic = URL exacte.
// Plusieurs onglets ouverts : le registre partagé (localStorage) évite qu'un 2e onglet notifie la même annonce.
const notified=new Set();const SHARED='vt-notified';
function sharedSeen(id){{try{{const a=JSON.parse(localStorage.getItem(SHARED)||'[]');if(a.includes(id))return true;
 a.push(id);localStorage.setItem(SHARED,JSON.stringify(a.slice(-500)));}}catch(_){{}}return false;}}
const exactUrl=u=>{{try{{const x=new URL(u);return x.protocol==='https:'&&/^(www\\.)?vinted\\.[a-z.]{{2,6}}$/.test(x.hostname)&&/^\\/items\\/\\d+/.test(x.pathname)?x.href:null;}}catch(_){{return null;}}}};
function browserNotify(c){{try{{
 if(!eligible(c)||!browserReady()||notified.has(c.id))return;
 if(!(MODE==='toutes'||(MODE==='affaires'&&c.deal)))return;
 notified.add(c.id);
 if(notified.size>500)notified.delete(notified.values().next().value);
 const url=exactUrl(c.url);if(!url)return;
 const send=()=>{{if(!browserReady()||sharedSeen(c.id))return;
 const n=new Notification((c.deal?'Bonne affaire · ':'')+c.brand+' · '+(c.currency==='EUR'?eur(c.price):c.price+' '+c.currency),
  {{body:c.title+' · '+c.tracker+(c.est?' — revente ~'+eur(c.est):''),icon:c.photo||undefined,tag:'vinted-'+c.id}});
 n.onclick=ev=>{{ev.preventDefault();const w=window.open(url,'_blank');if(w)w.opener=null;else location.href=url;n.close();}};
 }};
 if(navigator.locks)navigator.locks.request('vt-notifications',send).catch(()=>{{}});
 else send();
}}catch(_){{/* Une permission refusée ne doit jamais bloquer la file. */}}}}
window.__vt={{browserNotify,notified}};
function drain(){{if(draining||!Q.length)return;draining=true;const c=Q.shift();
 try{{
  D.unshift(c);
  if(D.length>500)seenIds.delete(D.pop().id);
  if(!OD.checked||c.deal){{if(eligible(c)){{insertCard(c);beep(c.deal);}}}}
 }}
 finally{{
  if(Q.length)setTimeout(()=>{{draining=false;drain();}},document.hidden?0:Math.min(90,Math.floor(350/Q.length)));
  else draining=false;
 }}
}}
let polling=false,first=true;
async function tick(){{
 if(polling)return;
 polling=true;
 let retry=0;
 try{{
 // bn=1 : cette page se charge des notifications ; le serveur évite alors le doublon macOS.
 const response=await fetch('/api/feed?'+(first?'':'wait=1&')+'after='+last+'&bn='+(browserReady()?1:0)+'&_='+Date.now(),{{cache:'no-store',signal:AbortSignal.timeout(60000)}});
 if(!response.ok)throw Error();
 const r=await response.json();
 first=false;  // premier appel sans attente : l'état des sites s'affiche dès l'ouverture
 $('lstat').textContent=r.status;
 $('hpill').className='hpill '+r.health;$('hpill').textContent={{ok:'OK',degrade:'Dégradé',pause:'Pause',demarrage:'Démarrage',inactif:'Inactif'}}[r.health]||r.health;
 if(typeof r.notifications==='boolean'&&r.notifications!==notificationsOn&&!NT.disabled){{notificationsOn=r.notifications;paint();}}
 if(r.mode)MODE=r.mode;
 const dp=$('dpills');if(dp){{const ds=r.domains||[];dp.hidden=ds.length<2;
  dp.innerHTML=ds.map(d=>`<span class="dpill ${{e(d.status)}}" title="${{e(d.text)}}"><i></i>${{e(d.domain)}}<b>${{e({{ok:'OK',degrade:'dégradé',pause:'pause',demarrage:'connexion'}}[d.status]||d.status)}}</b></span>`).join('');}}
 if(r.items.length){{last=Math.max(last,...r.items.map(x=>x.rid));r.items.sort((a,b)=>a.rid-b.rid).forEach(c=>{{if(!seenIds.has(c.id)){{seenIds.add(c.id);browserNotify(c);Q.push(c);}}}});drain();}}
 }}catch(_){{retry=1500;$('hpill').className='hpill pause';$('hpill').textContent='Hors ligne';$('lstat').textContent='Serveur local injoignable';}}
 finally{{polling=false;if(retry)setTimeout(tick,retry);else tick();}}
}}
tick();
function updateAges(){{if(document.hidden)return;F.querySelectorAll('[data-t]').forEach(x=>{{
 const label=ago(+x.dataset.t);
 if(x.textContent!==label)x.textContent=label;
}});}}
setInterval(updateAges,1000);
document.addEventListener('visibilitychange',updateAges);
draw();}})();</script>"""
    return layout(con, "__feed", "Flux direct", body)


def logs_card():
    return f"""<details class="card logcard"><summary><h2>Journal de l’outil</h2><span class="h2s">Ce que fait le tracker en ce moment</span></summary>
<pre class="logs" id="logs">{esc(chr(10).join(list(LOGS)[-60:]))}</pre></details>"""


# Identifiants des filtres Vinted (ceux des URL /catalog?...).
GENRES = (("1904", "Femmes"), ("5", "Hommes"), ("1193", "Enfants"), ("1918", "Maison"))
ETATS = (("6", "Neuf avec étiquette"), ("1", "Neuf sans étiquette"), ("2", "Très bon état"),
         ("3", "Bon état"), ("4", "Satisfaisant"))
COULEURS = (("1", "Noir"), ("3", "Gris"), ("12", "Blanc"), ("4", "Beige"), ("2", "Marron"), ("9", "Bleu"),
            ("10", "Vert"), ("7", "Rouge"), ("5", "Rose"), ("6", "Violet"), ("8", "Jaune"), ("11", "Orange"),
            ("15", "Multicolore"))
LABELS = {"catalog": dict(GENRES), "status": dict(ETATS), "color": dict(COULEURS)}


def _num(x):
    try:
        v = float(str(x).replace(",", ".").replace("€", "").strip())
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def build_filter_url(f, multi=None):
    """Recherche Vinted à partir du formulaire.

    Base = l'URL collée (si fournie) : ses critères avancés (sous-catégorie, taille, marque par identifiant…)
    sont conservés tels quels. Les champs du formulaire s'ajoutent par-dessus : mots-clés et marque dans
    search_text, rayon/état/couleur dans leurs vrais paramètres, prix en remplacement.
    """
    multi = multi or {}
    params = []
    base = (f.get("url") or "").strip()
    if base:
        if not base.lower().startswith("http"):
            base = "https://" + base.lstrip("/")
        u = urlparse(base)
        params = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=False)
                  if k not in ("order", "page", "time", "search_id", "per_page")]
        # /catalog/1904-women ou /brand/362-carhartt : critère porté par le chemin
        m = re.match(r"/(catalog|brand)/(\d+)", u.path)
        if m:
            params.append(("catalog[]" if m.group(1) == "catalog" else "brand_ids[]", m.group(2)))
    have = {(k, v) for k, v in params}
    text = [v for k, v in params if k == "search_text"]
    params = [(k, v) for k, v in params if k != "search_text"]
    words = " ".join(x for x in [*text, f.get("keywords", ""), f.get("brand", "")] if x.strip())
    if words:
        params.append(("search_text", " ".join(dict.fromkeys(words.split()))))
    if f.get("gender") and ("catalog[]", f["gender"]) not in have:
        params.append(("catalog[]", f["gender"]))
    for key, name in (("condition", "status_ids[]"), ("color", "color_ids[]")):
        for v in multi.get(key, []):
            if v and (name, v) not in have:
                params.append((name, v))
    for key in ("price_from", "price_to"):
        v = _num(f.get(key))
        if v is not None:
            params = [(k, x) for k, x in params if k != key] + [(key, f"{v:g}")]
    params.append(("order", "newest_first"))
    host = "www.vinted.fr"
    if base:
        net = urlparse(base).netloc.lower()
        host = net if net.startswith("www.") else "www." + net
    return f"https://{host}/catalog?" + urlencode(params)


def validate_filter(con, f, multi):
    """(url, erreurs, critères lisibles). Aucune erreur = le filtre peut être créé."""
    errors = []
    name = f.get("name", "").strip()
    if not name:
        errors.append("Donne un nom au filtre.")
    elif len(name) > 60:
        errors.append("Nom trop long (60 caractères max).")
    elif con.execute("SELECT 1 FROM trackers WHERE name=? COLLATE NOCASE", (name,)).fetchone():
        errors.append(f"Un filtre « {name} » existe déjà : choisis un autre nom (ou supprime l'ancien).")
    for key, label in (("price_from", "Prix minimum"), ("price_to", "Prix maximum")):
        if f.get(key) and _num(f[key]) is None:
            errors.append(f"{label} : nombre positif attendu.")
    lo, hi = _num(f.get("price_from")), _num(f.get("price_to"))
    if lo is not None and hi is not None and lo > hi:
        errors.append("Le prix minimum dépasse le prix maximum.")
    url = None
    try:
        if f.get("url"):
            T.url_to_params(f["url"])  # message clair si ce n'est pas une recherche Vinted
        url = build_filter_url(f, multi)
        params = T.url_to_params(url)[1]
        if not (params.get("search_text") or any(k.startswith("attribute_ids[") for k in params)):
            errors.append("Filtre trop large : ajoute au moins un mot-clé, une marque, un rayon, un état, une couleur "
                          "ou une URL Vinted.")
    except ValueError as e:
        errors.append(str(e))
    return url, errors, (criteria_labels(url) if url else [])


def brand_names(con, tracker, limit=3):
    """Noms des marques réellement renvoyées pour ce filtre (l'URL ne contient que des identifiants)."""
    rows = con.execute("""SELECT brand, COUNT(*) n FROM items WHERE tracker=? AND brand IS NOT NULL
                          GROUP BY brand ORDER BY n DESC LIMIT ?""", (tracker, limit + 1)).fetchall()
    names = [r["brand"] for r in rows]
    return names[:limit], len(names) > limit


def criteria_labels(url, brands=None):
    """Critères lisibles d'un filtre, à partir des paramètres envoyés à l'API.
    `brands` = (noms, tronqué) appris des annonces collectées, pour afficher les marques par leur nom."""
    try:
        params = T.url_to_params(url)[1]
    except ValueError:
        return ["URL invalide"]
    out = []
    if params.get("search_text"):
        out.append(f"Recherche : {params['search_text']}")
    names = {"brand": "Marque", "catalog": "Catégorie", "size": "Taille", "status": "État",
             "color": "Couleur", "material": "Matière"}
    for key, value in params.items():
        if not key.startswith("attribute_ids["):
            continue
        attr = key[len("attribute_ids["):-1]
        ids = value.split(",")
        known = [LABELS.get(attr, {}).get(i) for i in ids]
        label = names.get(attr, attr.capitalize())
        if all(known):
            out.append(f"{label} : {', '.join(known)}")
        elif attr == "brand" and brands and brands[0]:
            out.append(f"{label} : {', '.join(brands[0])}{'…' if brands[1] else ''}")
        else:
            out.append(f"{label} : {len(ids)} choix")
    if params.get("price_from") or params.get("price_to"):
        out.append(f"Prix : {params.get('price_from', '0')}–{params.get('price_to', '∞')} €")
    return out or ["Toutes les annonces"]


def page_new(con, values=None, multi=None, errors=None):
    v = values or {}
    multi = multi or {}
    brands = [r[0] for r in con.execute(
        "SELECT DISTINCT brand FROM items WHERE brand IS NOT NULL AND brand!='' ORDER BY brand COLLATE NOCASE LIMIT 2000")]
    brand_options = ''.join(f'<option value="{esc(b)}">' for b in brands)
    gender_options = ''.join(
        f'<option value="{i}" {"selected" if v.get("gender") == i else ""}>{esc(n)}</option>' for i, n in GENRES)
    checks = lambda name, opts: ''.join(
        f'<label class="pick"><input type="checkbox" name="{name}" value="{i}" '
        f'{"checked" if i in multi.get(name, []) else ""}>{esc(n)}</label>' for i, n in opts)
    val = lambda k: esc(v.get(k, ""))
    err = ""
    if errors:
        err = '<div class="msg err" role="alert"><b>Le filtre n\'a pas été créé :</b><ul>' + "".join(
            f"<li>{esc(e)}</li>" for e in errors) + "</ul></div>"
    body = f"""<div class="top"><div><h1>Nouveau filtre</h1>
      <p class="sub">Construis ton filtre et reçois chaque nouvelle annonce dans le flux direct.</p></div></div>
    {err}
    <div class="newgrid">
    <div class="card form"><form method="post" action="/add" id="nf" novalidate>
        <label for="f-name">Nom du filtre</label>
        <input id="f-name" name="name" value="{val('name')}" placeholder="ex. Barbour homme" required maxlength="60" autofocus>
        <div class="step"><span>1</span>Partir d'une recherche Vinted <em>(recommandé)</em></div>
        <p class="h2s">Sur vinted.fr, règle sous-catégorie, tailles, marques… puis colle l'URL de la page de résultats.
        Tous ses critères sont conservés à l'identique.</p>
        <input name="url" value="{val('url')}" placeholder="https://www.vinted.fr/catalog?…" inputmode="url">
        <div class="step"><span>2</span>Ajouter ou affiner</div>
        <div class="filter-form-grid">
          <div><label>Mots-clés</label><input name="keywords" value="{val('keywords')}" placeholder="ex. veste wax"></div>
          <div><label>Marque <em>(cherchée dans le texte)</em></label><input name="brand" value="{val('brand')}" list="brand-list" placeholder="ex. Barbour"><datalist id="brand-list">{brand_options}</datalist></div>
          <div><label>Rayon</label><select name="gender"><option value="">Tous les rayons</option>{gender_options}</select></div>
          <div class="prices"><div><label>Prix min (€)</label><input name="price_from" value="{val('price_from')}" inputmode="decimal" placeholder="10"></div>
          <div><label>Prix max (€)</label><input name="price_to" value="{val('price_to')}" inputmode="decimal" placeholder="80"></div></div>
        </div>
        <label>État <em>(aucun coché = tous)</em></label><div class="picks">{checks("condition", ETATS)}</div>
        <label>Couleur <em>(aucune cochée = toutes)</em></label><div class="picks">{checks("color", COULEURS)}</div>
        <button class="btn pri" type="submit">Créer le filtre et activer le direct</button>
    </form></div>
    <div class="card preview" aria-live="polite"><h2>Ce filtre suivra</h2>
      <div id="pv"><p class="h2s">Remplis le formulaire : l'aperçu se met à jour.</p></div>
      <p class="foot">Une marque tapée ici est cherchée dans le titre et la description : des annonces qui la citent
      peuvent apparaître. Pour un filtre strict par marque, sélectionne-la sur vinted.fr et colle l'URL.</p>
    </div></div>
<script>(()=>{{const f=document.getElementById('nf'),pv=document.getElementById('pv');let t;
const e=s=>(s??'').toString().replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]);
async function up(){{try{{const r=await(await fetch('/api/preview',{{method:'POST',body:new URLSearchParams(new FormData(f))}})).json();
pv.innerHTML=(r.criteria.length?'<div class="filter-criteria">'+r.criteria.map(c=>`<span>${{e(c)}}</span>`).join('')+'</div>':'')
+(r.errors.length?'<ul class="perr">'+r.errors.map(x=>`<li>${{e(x)}}</li>`).join('')+'</ul>':'<p class="pok">Prêt à être créé.</p>')
+(r.url?`<a class="lk" href="${{e(r.url)}}" target="_blank" rel="noopener">Vérifier les résultats sur Vinted ↗</a>`:'');}}catch(_){{}}}}
f.addEventListener('input',()=>{{clearTimeout(t);t=setTimeout(up,250);}});up();}})();</script>"""
    return layout(con, "__new", "Nouveau filtre", body)


# ================================================================ serveur

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_html(self, body, code=200):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, to="/", msg="", kind="ok"):
        self.send_response(303)
        sep = "&" if "?" in to else "?"
        self.send_header("Location", to + (f"{sep}msg={quote(msg)}&kind={kind}" if msg else ""))
        self.end_headers()

    def send_json(self, obj, code=200, extra_headers=None):
        data = B.dumps(obj)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_download(self, data, ctype, filename):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def vinted_link_code(self):
        """Code de liaison pour l'extension : seulement depuis une extension Chrome, sur localhost."""
        from purchase import link as PL
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin") or ""
        # Une extension avec accès à localhost envoie Sec-Fetch-Site: none sans Origin ; une page web, elle,
        # envoie toujours son Origin (cross-site) : elle est refusée.
        from_ext = origin.startswith("chrome-extension://") or (
            not origin and self.headers.get("Sec-Fetch-Site") == "none" and self.headers.get("Sec-Fetch-Mode") == "cors")
        if not host.startswith(("localhost", "127.0.0.1")) or not from_ext:
            return self.send_json({"error": "réservé à l'extension de liaison"}, 403)
        con = T.db()
        try:
            return self.send_json({"code": PL.default_code(con)})
        finally:
            con.close()

    def vinted_link(self):
        """Reçoit la session Vinted du vrai Chrome (extension de liaison) et la chiffre en base."""
        from purchase import link as PL
        host = (self.headers.get("Host") or "").lower()
        if not host.startswith(("localhost", "127.0.0.1")):
            return self.send_json({"error": "local uniquement"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 2_000_000)) or b"{}")
        except (ValueError, TypeError):
            return self.send_json({"error": "requête illisible"}, 400)
        con = T.db()
        try:
            client = PL.client_for_code(con, self.headers.get("X-Link-Code"))
            if not client:
                return self.send_json({"error": "Code de liaison inconnu : copie-le depuis Réglages du tracker."}, 401)
            try:
                count = PL.save(con, client["id"], body.get("cookies"), body.get("user_agent"))
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            return self.send_json({"ok": True, "name": client["name"], "cookies": count})
        finally:
            con.close()

    # -- pont local des bots (extension V-Tools / Kops) ---------------------------------
    def bot_route(self, method):
        """/api/bots/<bot>/<action>. Jeton obligatoire ; ouvert aux origines d'extension (CORS)."""
        parts = urlparse(self.path).path.strip("/").split("/")
        if len(parts) != 4 or parts[:2] != ["api", "bots"]:
            return False
        bot, action = parts[2], parts[3]
        origin = self.headers.get("Origin") or ""
        cors = {"Access-Control-Allow-Origin": origin} if origin.startswith(
            ("chrome-extension://", "moz-extension://", "safari-web-extension://", "http://localhost", "http://127.0.0.1")) else {}
        if method == "OPTIONS":
            self.send_response(204)
            for k, v in dict(cors, **{"Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                                      "Access-Control-Allow-Headers": "Content-Type, X-VT-Token"}).items():
                self.send_header(k, v)
            self.end_headers()
            return True
        adapter = B.ADAPTERS.get(bot)
        if not adapter:
            return self.send_json({"error": f"bot inconnu : {bot}"}, 404, cors) or True
        if not B.check_token(self.headers.get("X-VT-Token")):
            return self.send_json({"error": "jeton manquant ou invalide (X-VT-Token)"}, 401, cors) or True
        payload = {}
        if method == "POST":
            n = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
                if not isinstance(payload, dict):
                    raise ValueError("objet JSON attendu")
            except ValueError as e:
                return self.send_json({"error": f"JSON invalide : {e}"}, 400, cors) or True
        con = T.db()
        try:
            if method == "GET" and action == "filters":
                return self.send_json(adapter.filters(con), 200, cors) or True
            if method == "POST" and action == "hello":
                adapter.hello(con, payload)
                return self.send_json({"ok": True, "status": adapter.status(con)}, 200, cors) or True
            if method == "POST" and action == "ack":
                adapter.ack(con, payload)
                return self.send_json({"ok": True}, 200, cors) or True
            if method == "POST" and action == "hits":
                res = adapter.hits(con, payload)
                if res["saved"]:
                    log(f"{adapter.label} : {res['saved']} annonce(s) remontée(s)")
                return self.send_json(dict(res, ok=True), 200, cors) or True
            return self.send_json({"error": "action inconnue"}, 404, cors) or True
        except ValueError as e:
            return self.send_json({"error": str(e)}, 400, cors) or True
        finally:
            con.close()

    def filters_post(self, f):
        cfg = T.load_config()
        con = T.db()
        path = urlparse(self.path).path
        name = f.get("name", "")
        try:
            if path in ("/api/filters/preview", "/filters/save"):
                editing = f.get("editing") or None
                if editing and not F.get(con, editing):
                    return self.redirect("/filters", "Filtre introuvable.", "err")
                data, errors, warnings = F.from_form(con, f, self.multi)
                errors += F.validate(con, data, editing)
                if path == "/api/filters/preview":
                    if not f.get("name"):
                        errors = [e for e in errors if e != "Donne un nom au filtre."]
                    c = data["criteria"]
                    return self.send_json({"url": F.url_from_criteria(c), "errors": errors, "warnings": warnings,
                                           "pills": [t for _, t in F.pills(con, c, data["meta"])],
                                           "niche": F.niche_preview(con, cfg, c, editing),
                                           "activity": RO.activity(con, c)})
                if errors:
                    body = UF.page_form(con, cfg, data, editing, errors, warnings)
                    return self.send_html(layout(con, "__filters", "Filtre", body), 400)
                saved = F.save(con, data, editing)
                log(f"Filtre « {saved} » {'modifié' if editing else 'créé'}")
                WAKE.set()
                note = (" " + " ".join(warnings)) if warnings else ""
                return self.redirect("/filters", f"Filtre « {saved} » {'enregistré' if editing else 'créé'}.{note}")
            if path == "/api/filters/parse":
                try:
                    c = F.criteria_from_url(f.get("url", ""))
                except ValueError as e:
                    return self.send_json({"error": str(e)})
                lab = {k: {i: F.labels(con, k).get(i) for i in c[k] if F.labels(con, k).get(i)} for k in ("brand", "size", "catalog")}
                return self.send_json({"criteria": c, "url": F.url_from_criteria(c), "labels": lab,
                                       "name": F.default_name(c)})
            if path == "/filters/import":
                try:
                    entries = F.parse_import(f.get("text", ""))
                except ValueError as e:
                    return self.redirect("/filters", str(e), "err")
                folder = f.get("folder", "").strip() or None
                rep = F.run_import(con, entries, f.get("conflict", "rename"), folder, source="import")
                log(f"Import : {len(rep['created'])} créé(s), {len(rep['skipped'])} ignoré(s), {len(rep['errors'])} refusé(s)")
                WAKE.set()
                return self.send_html(layout(con, "__filters", "Import", UF.page_import_report(rep)))
            if path == "/filters/import/undo":
                try:
                    names = F.undo_import(con, f.get("batch", ""))
                except ValueError as e:
                    return self.redirect("/filters", str(e), "err")
                log(f"Import annulé : {len(names)} filtre(s) retiré(s)")
                return self.redirect("/filters", f"Import annulé : {len(names)} filtre(s) retiré(s).")
            row = F.get(con, name)
            if not row:
                if path == "/filters/toggle":
                    return self.send_json({"error": "filtre introuvable"}, 404)
                return self.redirect("/filters", "Filtre introuvable.", "err")
            if path == "/filters/toggle":
                try:
                    F.toggle(con, name, f.get("field", ""))
                except ValueError:
                    return self.send_json({"error": "champ inconnu"}, 400)
                row = F.get(con, name)
                return self.send_json({"name": name, "active": bool(row["active"]), "live": bool(row["live"]),
                                       "bot_vtools": bool(row["bot_vtools"]), "bot_kops": bool(row["bot_kops"])})
            if path == "/filters/delete":
                F.delete(con, name)
                log(f"Filtre « {name} » supprimé")
                return self.redirect("/filters", f"« {name} » supprimé.")
            if path == "/filters/duplicate":
                c = F.criteria_from_url(row["url"])
                new = F._free_name(con, f"{name} (copie)"[:60], set())
                F.save(con, {"name": new, "folder": row["folder"] or "", "criteria": c, "active": False,
                             "live": bool(row["live"]), "bot_vtools": bool(row["bot_vtools"]),
                             "bot_kops": bool(row["bot_kops"]), "meta": F.meta_of(row)})
                return self.redirect(f"/filters/edit?name={quote(new)}", "Copie créée (inactive) : ajuste-la puis active-la.")
            if path == "/filters/apply-reco":
                r = F.recommend(con, cfg, row)
                if not r["ok"]:
                    return self.redirect("/filters", r["reason"], "err")
                F.set_price_max(con, name, r["price"])
                row = F.get(con, name)
                notes = []
                for k, a in B.ADAPTERS.items():
                    if row[a.column] and row["active"]:
                        st = a.status(con)
                        notes.append(f"{a.label} : " + ("nouvelle révision disponible pour l'extension." if st["connected"]
                                                         else "non connecté, la mise à jour partira à sa prochaine connexion."))
                log(f"Filtre « {name} » : prix max → {r['price']} € (recommandation)")
                return self.redirect("/filters", f"« {name} » : prix max mis à {r['price']} €. " + " ".join(notes))
            if path == "/filters/sync":
                con.execute("UPDATE trackers SET rev=COALESCE(rev,1)+1 WHERE name=?", (name,))
                con.commit()
                parts = []
                for k, a in B.ADAPTERS.items():
                    if not row[a.column]:
                        continue
                    st = a.status(con)
                    parts.append(f"{a.label} : " + ("révision envoyée à l'extension." if st["connected"]
                                                     else "non connecté, rien n'est envoyé pour l'instant."))
                return self.redirect("/filters", " ".join(parts) or "Aucun bot activé pour ce filtre.",
                                     "ok" if parts else "err")
            return self.send_html("Introuvable", 404)
        finally:
            con.close()

    def do_OPTIONS(self):
        if not self.bot_route("OPTIONS"):
            self.send_response(404)
            self.end_headers()

    def form(self):
        n = int(self.headers.get("Content-Length") or 0)
        q = parse_qs(self.rfile.read(n).decode("utf-8"))
        self.multi = {k: [x.strip() for x in v] for k, v in q.items()}  # cases à cocher multiples
        return {k: v[0].strip() for k, v in q.items()}

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path in ("/assets/flux-direct.webp", "/assets/logo-tracker.webp"):
            with open(os.path.join(T.BASE_DIR, u.path.lstrip("/")), "rb") as image_file:
                data = image_file.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/webp")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/api/health":
            con = T.db()
            try:
                trackers = con.execute(f"SELECT COUNT(*) FROM trackers WHERE {T.FILTER_SQL}").fetchone()[0]
                active = con.execute(f"SELECT COUNT(*) FROM trackers WHERE COALESCE(live,1)=1 AND {T.FILTER_SQL}").fetchone()[0]
                items = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
                sold = con.execute("SELECT COUNT(*) FROM items WHERE status='sold'").fetchone()[0]
                bots_status = {k: {x: v[x] for x in ("state", "connected", "text")} for k, v in B.statuses(con).items()}
            finally:
                con.close()
            live_state = L.STATE
            code, text = L.health()
            cfg = T.load_config()
            data = json.dumps({
                "ok": code in ("ok", "inactif", "demarrage"),
                "status": code, "status_text": text,
                "notifications": {"enabled": bool(cfg.get("notifications", True)), "mode": cfg.get("notif_mac"),
                                  "mac": "terminal-notifier" if L._notifier_path() else cfg.get("mac_secours")},
                "uptime_s": round(time.time() - STARTED_AT),
                "server": {"running": True, "analysis_running": STATE["running"]},
                "trackers": {"total": trackers, "direct": active},
                "bots": bots_status,
                "items": {"total": items, "sold": sold},
                "live": {k: live_state.get(k) for k in ("on", "filters", "primed", "requests", "new_items", "notified", "dupes",
                                                         "errors", "fail_streak", "reconnects", "backoff_until", "last_ok",
                                                         "last_status", "last_error", "last_new", "cycle_s", "median_cycle_s", "delay",
                                                         "outage_since", "last_recovery")},
                "domains": L.health_domains(),
                "threads": BACKGROUND[0].status() if BACKGROUND[0] else None,
            }, ensure_ascii=False, default=str).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/api/state":
            running, text = status_text()
            data = json.dumps({"running": running, "text": text, "logs": list(LOGS)[-60:],
                               "health": list(L.health())}, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path.startswith("/api/bots/"):
            if not self.bot_route("GET"):
                self.send_json({"error": "introuvable"}, 404)
            return
        if u.path == "/api/orders/status":
            return self.send_json({"running": ORD.STATE["running"], "message": ORD.STATE["message"]})
        if u.path == "/api/purchase/connect/status":
            client_id = q.get("client_id", "")
            self.send_json(PURCHASE_CONNECT.status(client_id))
            return
        cfg = T.load_config()
        con = T.db()
        try:
            if u.path in ("/filters/export.json", "/filters/export.txt"):
                names = [q["name"]] if q.get("name") else None
                if u.path.endswith(".json"):
                    data = json.dumps(F.export_all(con, names), ensure_ascii=False, indent=2).encode("utf-8")
                    fname = ("filtre_" + "".join(c if c.isalnum() else "_" for c in q["name"])) if names else "filtres"
                    return self.send_download(data, "application/json; charset=utf-8", f"{fname}.json")
                rows = F.export_all(con, names)["filters"]
                data = ("".join(f"# {r['name']}{' · ' + r['folder'] if r['folder'] else ''}\n{r['url']}\n" for r in rows)).encode("utf-8")
                return self.send_download(data, "text/plain; charset=utf-8", "filtres_vinted.txt")
            if u.path == "/api/home/deals":
                brands = DAILY.profitable(ledger.items(con), datetime.now().date())
                offers = DAILY.deals(feed_rows(con, cfg, limit=60), time.time(), brands)
                return self.send_json({"html": offers})
            if u.path == "/api/home/rising":
                picks = DAILY.discoveries(pieces(con, cfg))
                return self.send_json({"html": picks + DAILY.rising(niche_results(con,cfg))})
            if u.path == "/api/listing-insight":
                raw = q.get("id","")
                if not re.fullmatch(r"[1-9][0-9]{0,17}", raw):
                    return self.send_json({"error":"Annonce invalide"}, 400)
                return self.send_json(listing_insight(con,cfg,int(raw)))
            if u.path == "/api/feed":
                try:
                    after = int(q.get("after", "0"))
                except ValueError:
                    after = 0
                if q.get("bn") == "1":
                    L.STATE["browser_notif_at"] = time.time()
                revision = L.feed_revision
                items = feed_rows(con, cfg, after, 60)
                if not items and q.get("wait") == "1":
                    with L.feed_changed:
                        changed = L.feed_changed.wait_for(lambda: L.feed_revision != revision, timeout=2)
                    if changed:
                        items = feed_rows(con, cfg, after, 60)
                    cfg = T.load_config()
                data = json.dumps({"items": items, "status": live_status(),
                                   "health": L.health()[0], "on": L.STATE["on"],
                                   "domains": [{"domain": L.short(d), "status": v["status"], "text": v["status_text"]}
                                               for d, v in L.health_domains().items()],
                                   "notifications": bool(cfg.get("notifications", True)),
                                   "mode": cfg.get("notif_mac", "toutes"),
                                   "debug": L.STATE}, ensure_ascii=False, default=str).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                self.send_header("Pragma", "no-cache")
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # onglet fermé pendant la longue attente
                return
            if u.path == "/export":
                name = q.get("name", "")
                data = export_csv(con, name)
                fname = "".join(c if c.isalnum() else "_" for c in name) or "tracker"
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="ventes_{fname}.csv"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/api/vinted-link/code":   # l'extension de liaison récupère seule son code
                return self.vinted_link_code()
            if (u.path == "/opportunities" or u.path.startswith("/opportunities/") or u.path in RO.OLD_PATHS
                    or u.path == "/api/opportunities/flux"):
                if RO.get(self, con, cfg, u.path, q, sys.modules[__name__]):
                    return
            if u.path == "/feed":
                html_ = page_feed(con, cfg)
            elif u.path == "/purchase":
                html_ = layout(con, "__purchase", "Achat automatique", UA.page_purchase(con, cfg))
            elif u.path == "/extension-vinted.zip":
                from purchase import link as PL
                return self.send_download(PL.extension_zip(), "application/zip", "vinted-tracker-liaison.zip")
            elif u.path == "/carnet/export.json":
                import carnet as CN
                return self.send_download(CN.export_json(con), "application/json; charset=utf-8", "carnet-revente.json")
            elif u.path == "/carnet/export.csv":
                import carnet as CN
                return self.send_download(CN.export_csv(con), "text/csv; charset=utf-8", "carnet-revente.csv")
            elif u.path == "/dashboard":
                html_ = layout(con, "__dashboard", "Carnet de revente", UD.page_dashboard(con, cfg, q))
            elif u.path == "/settings":
                html_ = layout(con, "__settings", "Réglages", US.page_settings(con, cfg))
            elif u.path == "/":
                html_ = page_home(con, cfg)
            elif u.path in ("/new", "/filters/new"):
                seed = None
                if q.get("discover"):
                    name = q["discover"].strip()
                    params = {"search_text": q.get("niche_query") or name, "order": "newest_first"}
                    if q.get("niche_max", "").isdigit():
                        params["price_to"] = q["niche_max"]
                    cats = [c for c in (q.get("niche_catalog") or "").split(",") if c.isdigit()][:8]
                    if cats:
                        params["catalog[]"] = cats
                    if q.get("brand_id", "").isdigit():
                        params["brand_ids[]"] = int(q["brand_id"])
                        if not q.get("niche_query"):
                            params.pop("search_text")
                        F.remember_labels(con, "brand", {q["brand_id"]: q.get("niche_brand") or name})
                    seed_url = "https://www.vinted.fr/catalog?" + urlencode(params, doseq=True)
                    seed = {"name": name[:60], "folder": "Découvertes", "criteria": F.criteria_from_url(seed_url),
                            "active": True, "live": True, "bot_vtools": False, "bot_kops": False, "meta": {}}
                heading = None
                if q.get("from_scan"):
                    seed = RO.filter_seed(con, cfg, q) or seed
                    heading = "Nouveau filtre · Depuis ton scan" if seed else None
                html_ = layout(con, "__new", "Nouveau filtre", UF.page_form(con, cfg, data=seed, heading=heading))
            elif u.path == "/filters/edit":
                if not F.get(con, q.get("name", "")):
                    return self.redirect("/filters", "Filtre introuvable.", "err")
                html_ = layout(con, "__filters", "Modifier un filtre", UF.page_form(con, cfg, editing=q["name"]))
            elif u.path == "/filters":
                html_ = layout(con, "__filters", "Filtres", UF.page_list(con, cfg))
            elif u.path == "/t":
                html_ = page_tracker(con, cfg, q.get("name", ""))
                if html_ is None:
                    return self.redirect("/", "Tracker introuvable.", "err")
            else:
                return self.send_html("Introuvable", 404)
            if q.get("msg"):
                html_ = html_.replace("<main>", f'<main><div class="msg {esc(q.get("kind", "ok"))}">{esc(q["msg"])}</div>', 1)
            self.send_html(html_)
        finally:
            con.close()

    def do_POST(self):
        if self.path == "/api/vinted-link":   # extension Chrome de liaison : protégée par le code, pas par l'origine
            return self.vinted_link()
        if self.path.startswith("/api/bots/"):  # pont des extensions : protégé par jeton, pas par l'origine
            if not self.bot_route("POST"):
                self.send_json({"error": "introuvable"}, 404)
            return
        origin = self.headers.get("Origin") or ""
        if origin and not origin.startswith(("http://localhost", "http://127.0.0.1")):
            return self.send_html("Refusé", 403)
        if self.path.startswith("/api/carnet/import"):
            import carnet as CN
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            n = int(self.headers.get("Content-Length") or 0)
            con = T.db()
            try:
                items, trs = CN.import_data(con, self.rfile.read(min(n, 20_000_000)), name)
                return self.send_json({"items": items, "transfers": trs})
            except Exception as e:
                return self.send_json({"error": f"fichier illisible ({str(e)[:120]})"}, 400)
            finally:
                con.close()
        if self.path.startswith("/carnet/"):
            import carnet as CN
            f = self.form()
            con = T.db()
            try:
                if self.path == "/carnet/item":
                    CN.validate_entry(f)
                    CN.save_item(con, f, f.get("id") or None)
                    msg = "Article enregistré."
                elif self.path == "/carnet/item/delete":
                    CN.delete_item(con, f.get("id", ""))
                    msg = "Article supprimé."
                elif self.path == "/carnet/transfer":
                    CN.save_transfer(con, f)
                    msg = "Virement ajouté."
                elif self.path == "/carnet/transfer/received":
                    con.execute("UPDATE carnet_transfers SET received_at=? WHERE id=?", (CN.day(f.get("received_at")) or CN.today(), f.get("id", "")))
                    con.commit()
                    msg = "Date de réception enregistrée."
                elif self.path == "/carnet/transfer/delete":
                    CN.delete_transfer(con, f.get("id", ""))
                    msg = "Virement supprimé."
                else:
                    return self.send_html("Introuvable", 404)
            except ValueError as e:
                return self.redirect(self.headers.get("Referer") or "/dashboard", str(e), "err")
            finally:
                con.close()
            back = self.headers.get("Referer") or "/dashboard"
            back = back.split("://", 1)[-1].split("/", 1)[-1]
            back = "/" + back.split("&msg=")[0].split("?msg=")[0]
            return self.redirect(back, msg)
        f = self.form()
        if self.path == "/api/orders/sync":
            return self.send_json({"started": ORD.start_sync(), "message": ORD.STATE["message"]})
        if self.path == "/purchase/connect/start-form":
            client_id = f.get("client_id", "")
            con = T.db()
            try:
                PURCHASE_CONNECT.start(con, client_id)
            finally:
                con.close()
            return self.redirect("/settings", "Fenêtre Vinted ouverte : connecte-toi manuellement, puis valide.")
        if self.path == "/purchase/connect/finish-form":
            client_id = f.get("client_id", "")
            PURCHASE_CONNECT.finish(client_id)
            import time as _time
            state = None
            for _ in range(10):
                _time.sleep(0.5)
                state = PURCHASE_CONNECT.consume(client_id)
                if state:
                    break
            if state:
                con = T.db()
                try:
                    PURCHASE_CONNECT.save_session(con, client_id, state)
                finally:
                    con.close()
                return self.redirect("/settings", "Vinted est connecté et la session est chiffrée.")
            return self.redirect("/settings", "Session non détectée : vérifie la connexion Vinted puis réessaie.", "err")
        if self.path == "/purchase/link/new":
            name = (f.get("name") or "Mon compte Vinted").strip() or "Mon compte Vinted"
            import secrets
            client = purchase_client_payload({"name": name})
            client["api_token"] = secrets.token_urlsafe(24)
            now = purchase_now_iso()
            client.update({"consent_accepted_at": None, "consent_text_version": None, "session_state": None,
                           "session_updated_at": None, "created_at": now, "updated_at": now})
            con = T.db()
            try:
                purchase_insert(con, "purchase_clients", client)
                con.commit()
            finally:
                con.close()
            return self.redirect("/settings", "Profil créé : suis les étapes pour relier ton compte Vinted.")
        if self.path == "/purchase/connect/new":
            name = (f.get("name") or "Mon compte Vinted").strip() or "Mon compte Vinted"
            import secrets
            client = purchase_client_payload({"name": name})
            client["api_token"] = secrets.token_urlsafe(24)
            now = purchase_now_iso()
            client.update({"consent_accepted_at": None, "consent_text_version": None, "session_state": None,
                           "session_updated_at": None, "created_at": now, "updated_at": now})
            con = T.db()
            try:
                purchase_insert(con, "purchase_clients", client)
                con.commit()
                purchase_connect.start(con, client["id"])
            finally:
                con.close()
            return self.redirect("/settings", "Fenêtre Vinted ouverte : connecte-toi manuellement.")
        if self.path == "/api/purchase/connect/start":
            client_id = f.get("client_id", "")
            con = T.db()
            try:
                row = con.execute("SELECT id FROM purchase_clients WHERE id=?", (client_id,)).fetchone()
                if not row:
                    return self.send_json({"error": "client introuvable"}, 404)
                return self.send_json(PURCHASE_CONNECT.start(con, client_id))
            finally:
                con.close()
        if self.path == "/api/purchase/connect/finish":
            client_id = f.get("client_id", "")
            if PURCHASE_CONNECT.status(client_id).get("status") == "waiting":
                PURCHASE_CONNECT.finish(client_id)
                return self.send_json({"ok": True, "status": "capturing"}, 202)
            state = PURCHASE_CONNECT.consume(client_id)
            if not state:
                return self.send_json({"error": "session Vinted non prête"}, 409)
            con = T.db()
            try:
                PURCHASE_CONNECT.save_session(con, client_id, state)
                return self.send_json({"ok": True})
            finally:
                con.close()
        if self.path.startswith("/api/purchase/"):
            con = T.db()
            try:
                if handle_purchase_api(self, con, log, "POST", self.path):
                    return
            finally:
                con.close()
        if self.path == "/purchase/toggle":
            cfg_now = T.load_config()
            enabled = not bool(cfg_now.get("purchase_enabled", False))
            T.save_config({"purchase_enabled": enabled})
            log("Achat automatique " + ("activé" if enabled else "désactivé"))
            return self.redirect("/feed", "Achat automatique " + ("activé" if enabled else "désactivé") + ".")
        if self.path.startswith("/filters/") or self.path.startswith("/api/filters/"):
            return self.filters_post(f)
        if self.path == "/notifications":
            # Interrupteur général : ne touche pas au mode (toutes / affaires) choisi dans config.json
            on = f.get("enabled") == "1"
            # Si l'utilisateur réactive le bouton après avoir été en mode
            # « aucune », restaurer un canal utile : sinon l'interface disait
            # « activées » mais le filtre should_notify() continuait de tout
            # bloquer, y compris les notifications du navigateur.
            cfg_now = T.load_config()
            updates = {"notifications": on}
            if on and cfg_now.get("notif_mac") == "aucune":
                updates["notif_mac"] = "toutes"
            T.save_config(updates)
            log("Notifications " + ("réactivées" if on else "coupées"))
            data = json.dumps({"notifications": on}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/preview":
            con = T.db()
            try:
                url, errors, labels = validate_filter(con, f, self.multi)
            finally:
                con.close()
            if not f.get("name"):  # l'aperçu ne réclame pas le nom tant qu'on remplit les critères
                errors = [e for e in errors if e != "Donne un nom au filtre."]
            data = json.dumps({"url": url, "errors": errors, "criteria": labels}, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/add":
            con = T.db()
            try:
                url, errors, _ = validate_filter(con, f, self.multi)
                if errors:
                    return self.send_html(page_new(con, f, self.multi, errors), 400)
                name = f["name"].strip()
                con.execute("INSERT INTO trackers (name, url, created_at, live) VALUES (?,?,?,1)",
                            (name, url, T.iso(T.now())))
                con.commit()
            except sqlite3.Error as e:
                log(f"Création impossible : {e}")
                return self.redirect("/new", "Base occupée, réessaie dans quelques secondes.", "err")
            finally:
                con.close()
            log(f"Tracker « {name} » créé")
            WAKE.set()
            return self.redirect(f"/t?name={quote(name)}", "Tracker créé : suivi des ventes lancé et ajouté au flux direct.")
        if self.path == "/remove":
            name = f.get("name", "")
            try:
                con = T.db()
                con.execute("DELETE FROM trackers WHERE name=?", (name,))
                con.execute("DELETE FROM items WHERE tracker=?", (name,))
                con.commit()
                con.close()
            except Exception as e:
                log(f"Suppression impossible : {e}")
                return self.redirect("/", "Base occupée, réessaie dans quelques secondes.", "err")
            log(f"Tracker « {name} » supprimé")
            return self.redirect("/", f"« {name} » supprimé.")
        if self.path == "/live":
            name = f.get("name", "")
            try:
                con = T.db()
                con.execute("UPDATE trackers SET live = 1 - COALESCE(live, 1) WHERE name=?", (name,))
                con.commit()
                con.close()
            except Exception:
                return self.redirect(f"/t?name={quote(name)}", "Base occupée, réessaie.", "err")
            # Reste sur la page d'où vient le clic (liste des filtres ou fiche du tracker)
            ref = urlparse(self.headers.get("Referer") or "")
            back = "/filters" if ref.path == "/filters" else f"/t?name={quote(name)}"
            return self.redirect(back)
        if RO.post(self, urlparse(self.path).path, f, self.multi, sys.modules[__name__]):
            return
        if self.path in ("/pepites/reference", "/pepites/rejeter"):
            key = f.get("key", "")
            try:
                con = T.db()
                try:
                    name = (P.add_reference if self.path == "/pepites/reference" else P.reject)(con, key)
                finally:
                    con.close()
            except Exception:
                return self.redirect("/opportunities/niches", "Base occupée, réessaie.", "err")
            if not name:
                return self.redirect("/opportunities/niches", "Marque introuvable.", "err")
            msg = (f"« {name} » ajoutée aux marques de référence : ses vendeurs serviront à découvrir d’autres marques."
                   if self.path == "/pepites/reference" else
                   f"« {name} » exclue. Les vendeurs qui l’ont fait remonter comptent moins.")
            return self.redirect("/opportunities/niches", msg)
        if self.path == "/run":
            if not STATE["running"]:
                WAKE.set()
            ref = urlparse(self.headers.get("Referer") or "/")
            return self.redirect((ref.path or "/") + (f"?{ref.query.split('&msg=')[0]}" if ref.query and not ref.query.startswith("msg=") else ""), "Analyse lancée.")
        self.send_html("Introuvable", 404)


def main():
    if not T.HAS_CFFI:
        log("Attention : curl_cffi absent, Vinted risque de bloquer.")
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    # Analyse des ventes et flux direct : deux fils indépendants, supervisés (relancés s'ils meurent).
    global summaries_enabled
    summaries_enabled = True
    bg = Background().start()
    threading.Thread(target=warm_summaries, args=(bg.stop_event,), daemon=True, name="statistiques").start()
    # Catalogue complet des marques Vinted pour le champ « Marques » (rafraîchi chaque semaine).
    M.lancer_en_fond(log)
    log(f"Site lancé sur http://localhost:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        bg.stop(timeout=3)


if __name__ == "__main__":
    main()

