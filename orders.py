"""Tes ventes et tes achats Vinted, pour le tableau de bord.

Synchronisation « comme un humain » : le tracker ouvre « Mes commandes » dans sa fenêtre Chrome déjà connectée
(profil .chrome-vinted, voir purchase/connect.py), parcourt les ventes puis les achats en faisant défiler la
page lentement (6 à 12 s entre deux défilements), et lit les réponses que la page charge elle-même
(api.vinted.fr/escrow-orders/...). Il n'envoie aucune requête de son côté. Au plus une synchronisation toutes
les 6 h, sauf si tu cliques sur « Synchroniser ».

Le format exact des réponses n'a pas pu être vérifié contre le vrai Vinted : la lecture est volontairement
souple (plusieurs noms de champs possibles) et la dernière réponse brute est gardée dans diag/ en cas d'échec.
"""
import json
import os
import random
import re
import threading
import time

import tracker as T

SCHEMA = """
CREATE TABLE IF NOT EXISTS vt_orders (
    id TEXT NOT NULL,
    kind TEXT NOT NULL,              -- sold | purchased
    title TEXT, brand TEXT, photo TEXT, url TEXT,
    price REAL, currency TEXT,
    status TEXT,                     -- texte affiché par Vinted
    state TEXT,                      -- en_cours | finalisee | annulee
    date TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (id, kind)
);
CREATE TABLE IF NOT EXISTS vt_orders_sync (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_at TEXT, last_ok TEXT, message TEXT
);
"""
SYNC_EVERY_H = 6
URL = "https://www.vinted.fr/my_orders?order_type={kind}"
STATE = {"running": False, "message": ""}
LOCK = threading.Lock()


def ensure(con):
    con.executescript(SCHEMA)


# ---------------------------------------------------------------- lecture des réponses de Vinted

def _num(v):
    if isinstance(v, dict):
        v = v.get("amount", v.get("value", v.get("numeric")))
    try:
        return float(str(v).replace(",", ".").replace(" ", "").replace("€", "").strip())
    except (TypeError, ValueError):
        return None


def _first(d, *keys):
    for k in keys:
        cur = d
        for part in k.split("."):
            if isinstance(cur, list):
                cur = cur[0] if cur else None
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur not in (None, "", [], {}):
            return cur
    return None


def state_of(text, raw=None):
    """Vinted : « Commande finalisée », « annulée », « remboursée »… → trois états simples."""
    t = f"{text or ''} {raw or ''}".lower()
    if any(w in t for w in ("annul", "rembours", "cancel", "refund", "échou", "failed")):
        return "annulee"
    if any(w in t for w in ("finalis", "terminé", "complete", "completed", "finished", "succeeded")):
        return "finalisee"
    return "en_cours"


def _order_lists(js):
    """Toutes les listes d'objets qui ressemblent à des commandes, où qu'elles soient dans la réponse."""
    found = []

    def walk(x):
        if isinstance(x, list) and x and all(isinstance(i, dict) for i in x):
            if any(("title" in i or "item_title" in i or "items" in i or "item" in i) for i in x):
                found.append(x)
                return
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(js)
    return found


def parse(js, kind):
    out = []
    for lst in _order_lists(js):
        for o in lst:
            oid = _first(o, "transaction_id", "id", "order_id", "conversation_id")
            if oid is None:
                continue
            status = _first(o, "status_title", "status.title", "transaction_user_status", "status", "state")
            raw = _first(o, "status", "state", "transaction_status")
            date = _first(o, "date", "updated_at", "created_at", "status_updated_at", "created_at_ts")
            if isinstance(date, (int, float)):
                date = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(date))
            price = _num(_first(o, "price", "total_price", "item_price", "price_numeric", "amount", "items.price",
                                "item.price"))
            brand = _first(o,"brand_title","brand.title","brand.name","items.brand_title","item.brand_title",
                           "items.brand.title","item.brand.title","brand")
            out.append({
                "id": str(oid), "kind": kind,
                "title": _first(o, "title", "item_title", "items.title", "item.title"),
                "brand": brand.strip() if isinstance(brand,str) else None,
                "photo": _first(o, "photo.url", "photo.thumbnails.url", "items.photo.url", "item.photo.url", "image.url"),
                "url": _first(o, "url", "item.url", "items.url"),
                "price": price,
                "currency": _first(o, "price.currency_code", "currency", "total_price.currency_code") or "EUR",
                "status": str(status) if status is not None else None,
                "state": state_of(status if isinstance(status, str) else None, raw if isinstance(raw, str) else None),
                "date": str(date) if date else None,
            })
    return out


def save(con, orders):
    ensure(con)
    stamp = T.iso(T.now())
    for o in orders:
        con.execute("""INSERT INTO vt_orders (id, kind, title, brand, photo, url, price, currency, status, state, date, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(id, kind) DO UPDATE SET title=COALESCE(excluded.title, title),
                         brand=COALESCE(excluded.brand, brand), photo=COALESCE(excluded.photo, photo),
                         url=COALESCE(excluded.url, url), price=COALESCE(excluded.price, price),
                         currency=excluded.currency, status=excluded.status, state=excluded.state,
                         date=COALESCE(excluded.date, date), updated_at=excluded.updated_at""",
                    (o["id"], o["kind"], o["title"], o["brand"], o["photo"], o["url"], o["price"], o["currency"],
                     o["status"], o["state"], o["date"], stamp))
    con.commit()
    return len(orders)


def _log_sync(con, ok, message):
    ensure(con)
    stamp = T.iso(T.now())
    con.execute("""INSERT INTO vt_orders_sync (id, last_at, last_ok, message) VALUES (1, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET last_at=excluded.last_at,
                   last_ok=COALESCE(excluded.last_ok, last_ok), message=excluded.message""",
                (stamp, stamp if ok else None, message))
    con.commit()


def sync_info(con):
    ensure(con)
    r = con.execute("SELECT last_at, last_ok, message FROM vt_orders_sync WHERE id=1").fetchone()
    return {"last_at": r[0], "last_ok": r[1], "message": r[2]} if r else {"last_at": None, "last_ok": None, "message": None}


def due(con):
    last = sync_info(con)["last_at"]
    if not last:
        return True
    try:
        return (T.now() - T.parse_iso(last)).total_seconds() > SYNC_EVERY_H * 3600
    except Exception:
        return True


# ---------------------------------------------------------------- navigation lente dans « Mes commandes »

def _human_pause(lo=6, hi=12):
    time.sleep(random.uniform(lo, hi))


def browse(page, kind, collect, max_scrolls=15):
    """Ouvre « Mes commandes » (ventes ou achats) et fait défiler doucement jusqu'à ne plus rien charger."""
    page.goto(URL.format(kind=kind), wait_until="domcontentloaded")
    _human_pause(4, 7)
    before, still = -1, 0
    for _ in range(max_scrolls):
        n = len(collect[kind])
        if n == before:
            still += 1
            if still >= 2:
                break
        else:
            still = 0
        before = n
        page.mouse.wheel(0, random.randint(700, 1300))
        _human_pause()


def run_sync(con=None, opener=None):
    """Synchronisation complète. `opener` (tests) renvoie un faux navigateur."""
    from purchase import connect as PC
    with LOCK:
        if STATE["running"]:
            return False
        STATE.update(running=True, message="Synchronisation en cours : la fenêtre Chrome du tracker parcourt tes commandes…")
    own = con is None
    con = con or T.db()
    collect = {"sold": [], "purchased": []}
    current = {"kind": "sold"}
    last_raw = {}
    try:
        def on_response(resp):
            if "escrow-orders" not in resp.url and "my_orders" not in resp.url:
                return
            try:
                js = resp.json()
            except Exception:
                return
            last_raw["js"] = js
            collect[current["kind"]].extend(parse(js, current["kind"]))

        if opener:
            page, close = opener(on_response)
            _sync_pages(page, current, collect)
            close()
        else:
            exe = PC.chrome_path()
            if not exe:
                raise RuntimeError("Google Chrome est introuvable sur ce Mac.")
            import subprocess
            from playwright.sync_api import sync_playwright
            os.makedirs(PC.PROFILE, exist_ok=True)
            proc = subprocess.Popen([exe, f"--user-data-dir={PC.PROFILE}", f"--remote-debugging-port={PC.PORT}",
                                     "--no-first-run", "--no-default-browser-check", "about:blank"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                with sync_playwright() as pw:
                    browser = None
                    for _ in range(30):
                        try:
                            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PC.PORT}")
                            break
                        except Exception:
                            time.sleep(1)
                    if browser is None:
                        raise RuntimeError("Chrome ne répond pas : ferme la fenêtre Chrome du tracker et réessaie.")
                    page = browser.contexts[0].pages[0] if browser.contexts[0].pages else browser.contexts[0].new_page()
                    page.on("response", on_response)
                    _sync_pages(page, current, collect)
            finally:
                proc.terminate()
        total = save(con, collect["sold"] + collect["purchased"])
        import carnet
        carnet.from_vinted(con)          # ventes et achats Vinted → carnet (prix d'achat à compléter)
        if total == 0:
            os.makedirs(T.DIAG_DIR, exist_ok=True)
            with open(os.path.join(T.DIAG_DIR, "commandes.json"), "w") as f:
                json.dump(last_raw.get("js"), f, ensure_ascii=False, indent=1)
            msg = ("Aucune commande lue. Es-tu bien relié (Réglages) ? La réponse de Vinted est gardée dans "
                   "diag/commandes.json pour ajuster la lecture.")
            _log_sync(con, False, msg)
        else:
            msg = (f"{len({o['id'] for o in collect['sold']})} vente(s) et "
                   f"{len({o['id'] for o in collect['purchased']})} achat(s) synchronisés.")
            _log_sync(con, True, msg)
        STATE["message"] = msg
        return total > 0
    except Exception as exc:
        msg = f"Synchronisation impossible : {str(exc)[:200]}"
        _log_sync(con, False, msg)
        STATE["message"] = msg
        return False
    finally:
        STATE["running"] = False
        if own:
            con.close()


def _sync_pages(page, current, collect):
    for kind in ("sold", "purchased"):
        current["kind"] = kind
        browse(page, kind, collect)
        _human_pause(5, 9)


def start_sync():
    if STATE["running"]:
        return False
    threading.Thread(target=run_sync, daemon=True).start()
    return True


# ---------------------------------------------------------------- chiffres du tableau de bord

def month_of(date):
    m = re.match(r"(\d{4})-(\d{2})", str(date or ""))
    return f"{m.group(1)}-{m.group(2)}" if m else None


def stats(con):
    ensure(con)
    rows = [dict(r) for r in con.execute("SELECT * FROM vt_orders WHERE upper(coalesce(currency,'EUR'))='EUR' ORDER BY COALESCE(date, updated_at) DESC")]
    sold = [r for r in rows if r["kind"] == "sold"]
    bought = [r for r in rows if r["kind"] == "purchased"]

    def total(lst, states=("finalisee", "en_cours")):
        return round(sum(r["price"] or 0 for r in lst if r["state"] in states), 2)

    ca, spent = total(sold, ("finalisee",)), total(bought, ("finalisee", "en_cours"))
    done_sold = [r for r in sold if r["state"] == "finalisee"]
    months = {}
    for r in rows:
        m = month_of(r["date"])
        if not m or r["state"] == "annulee":
            continue
        e = months.setdefault(m, {"ventes": 0.0, "achats": 0.0})
        e["ventes" if r["kind"] == "sold" else "achats"] += r["price"] or 0
    brands = {}
    for r in done_sold:
        if r["brand"]:
            b = brands.setdefault(r["brand"], {"n": 0, "ca": 0.0})
            b["n"] += 1
            b["ca"] += r["price"] or 0
    try:
        auto = [dict(r) for r in con.execute(
            "SELECT title, brand, price_eur, status, item_url, updated_at FROM purchase_jobs "
            "WHERE status IN ('paid','dry_run_ok','awaiting_manual_confirmation') ORDER BY updated_at DESC LIMIT 20")]
    except Exception:
        auto = []
    return {
        "ca": ca, "achats": spent, "marge": round(ca - spent, 2),
        "n_ventes": len(done_sold), "n_achats": sum(1 for r in bought if r["state"] != "annulee"),
        "panier": round(ca / len(done_sold), 2) if done_sold else None,
        "en_cours": {"ventes": sum(1 for r in sold if r["state"] == "en_cours"),
                     "achats": sum(1 for r in bought if r["state"] == "en_cours")},
        "annulees": sum(1 for r in rows if r["state"] == "annulee"),
        "mois": sorted(months.items())[-12:],
        "marques": sorted(brands.items(), key=lambda kv: -kv[1]["ca"])[:8],
        "ventes": sold[:30], "achats_liste": bought[:30], "auto": auto,
    }
