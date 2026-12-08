#!/usr/bin/env python3
"""
Vinted Tracker : site local.
Lance `python3 server.py` puis ouvre http://localhost:8765
La collecte et la vérification tournent en arrière-plan tant que le site est lancé.
"""
import collections
import html
import json
import os
import statistics
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tracker as T  # noqa: E402
import live as L  # noqa: E402

PORT = 8765
LOGS = collections.deque(maxlen=300)
STATE = {"running": False, "last_end": None, "next": None}
WAKE = threading.Event()
STARTED_AT = time.time()


def log(msg):
    line = f"[{datetime.now().strftime('%d/%m %H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOGS.append(line)


T.log = log


# ================================================================ travail en fond

def worker():
    try:
        con = T.db()
        row = con.execute("SELECT url FROM trackers LIMIT 1").fetchone()
        con.close()
        T.diag(T.load_config(), row["url"] if row else None)
    except Exception as e:
        log(f"Diagnostic impossible : {e}")
    while True:
        cfg = T.load_config()
        STATE["running"] = True
        try:
            con = T.db()
            live_count = con.execute(
                "SELECT COUNT(*) FROM trackers WHERE COALESCE(live,1)=1"
            ).fetchone()[0]
            if con.execute("SELECT COUNT(*) FROM trackers").fetchone()[0]:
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
            con.close()
        except Exception as e:
            log(f"Erreur d'analyse : {e}")
        finally:
            STATE["running"] = False
            STATE["last_end"] = time.time()
        wait = cfg["intervalle_cycle_minutes"] * 60
        STATE["next"] = time.time() + wait
        WAKE.wait(wait)
        WAKE.clear()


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


def days_between(a, b):
    return (T.parse_iso(b) - T.parse_iso(a)).total_seconds() / 86400


def tracker_data(con, name, cfg):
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
    for r in sorted(sold, key=lambda r: r["sold_at"] or "", reverse=True)[:600]:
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
    return {
        "total": len(rows), "sold": len(sold), "active": stats["active"], "gone": stats["gone"],
        "unsold": stats["unsold"], "rate": stats["rate"], "median_price": stats["median_price"],
        "median_listed": stats["median_price_all"], "median_days": med(sell_days),
        "brands": stats["brands"], "per_day": per_day, "cards": cards,
    }


# ================================================================ styles

CSS = """
:root{--bg:#f3f4f1;--card:#fff;--line:#e5e7e2;--ink:#151816;--mute:#6d736e;--soft:#f6f7f4;
--g:#43c22b;--g2:#2f9e1c;--gs:#eaf8e3;--blue:#3d5fd8;--bs:#e9eefe;--red:#d64535}
*{box-sizing:border-box}html,body{margin:0}
body{font:14px/1.45 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:var(--bg);color:var(--ink);
-webkit-font-smoothing:antialiased}
a{color:inherit}
.app{display:grid;grid-template-columns:248px 1fr;min-height:100vh}
aside{background:var(--card);border-right:1px solid var(--line);padding:18px 14px;display:flex;flex-direction:column;gap:6px;
position:sticky;top:0;height:100vh;overflow:auto}
.logo{display:flex;align-items:center;gap:10px;padding:4px 8px 16px;font-weight:700;font-size:15.5px;text-decoration:none}
.mark{width:30px;height:30px;border-radius:9px;background:var(--g);display:grid;place-items:center;color:#0d2a07;
font-weight:800;font-size:13px;letter-spacing:-.5px;box-shadow:inset 0 -2px 0 rgba(0,0,0,.12)}
.navh{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute);padding:14px 10px 6px}
.nav{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border-radius:9px;
text-decoration:none;color:var(--ink);font-weight:500}
.nav:hover{background:var(--soft)}
.nav.on{background:var(--g);color:#0d2a07;font-weight:600}
.nav .n{font-size:11.5px;background:var(--soft);color:var(--mute);border-radius:20px;padding:1px 8px;font-weight:600}
.nav.on .n{background:rgba(255,255,255,.45);color:#0d2a07}
.nav span.t{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.newbtn{margin:8px 2px 0;display:block;text-align:center;border:1px dashed #cfd3cc;border-radius:9px;padding:8px;
text-decoration:none;color:var(--mute);font-weight:500}
.newbtn:hover{border-color:var(--g);color:var(--g2)}
.side-foot{margin-top:auto;border-top:1px solid var(--line);padding:14px 8px 2px;font-size:12.5px;color:var(--mute)}
.dot{width:8px;height:8px;border-radius:50%;background:#b9bdb7;display:inline-block;margin-right:7px}
.dot.on{background:var(--g);box-shadow:0 0 0 4px var(--gs);animation:p 1.2s infinite}
@keyframes p{50%{opacity:.35}}
.side-foot form{margin-top:10px}
main{padding:28px 34px 60px;min-width:0}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;margin-bottom:22px}
h1{font-size:24px;margin:0;letter-spacing:-.02em}
.sub{color:var(--mute);margin:4px 0 0;font-size:13.5px}
.sub a{color:var(--g2);text-decoration:none;font-weight:500}
.btn{font:inherit;font-size:13px;font-weight:500;border:1px solid var(--line);background:var(--card);color:var(--ink);
padding:8px 14px;border-radius:9px;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;gap:6px}
.btn:hover{border-color:#cfd3cc}
.btn.pri{background:var(--g);border-color:var(--g);color:#0d2a07;font-weight:600}
.btn.pri:hover{background:#4fd136}
.btn.dan{color:var(--red)}
.btn.full{width:100%;justify-content:center}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 22px;margin-bottom:18px}
.card h2{font-size:15px;margin:0 0 2px}
.card .h2s{color:var(--mute);font-size:12.5px;margin:0 0 14px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:18px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px}
.kpi b{display:block;font-size:24px;letter-spacing:-.02em;font-variant-numeric:tabular-nums;margin-top:6px}
.kpi span{font-size:12.5px;color:var(--mute)}
.kpi small{display:block;font-size:11.5px;color:var(--mute);margin-top:2px}
.kpi.hl b{color:var(--g2)}
.msg{border-radius:10px;padding:11px 14px;margin-bottom:18px;font-size:13.5px}
.msg.ok{background:var(--gs);color:#1f6b12}.msg.err{background:#fdecea;color:#9b2a1f}
.warn{background:#fff6e0;color:#7a5a00;border-radius:10px;padding:10px 14px;font-size:13px;margin-bottom:18px}
.chart{display:flex;align-items:flex-end;gap:6px;height:150px;padding-top:10px}
.bar{flex:1;display:flex;flex-direction:column;align-items:center;gap:6px;height:100%;justify-content:flex-end}
.bar i{display:block;width:100%;max-width:38px;border-radius:7px 7px 3px 3px;background:linear-gradient(180deg,#5fd645,#43c22b);
min-height:3px;position:relative}
.bar i.z{background:#e9ebe6}
.bar em{font-style:normal;font-size:11px;color:var(--mute)}
.bar b{font-size:11px;font-weight:600;color:var(--ink)}
table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:9px 8px;border-bottom:1px solid var(--line);font-size:13.5px}
th{font-size:12px;color:var(--mute);font-weight:500}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tr:last-child td{border-bottom:0}
.sc{display:flex;align-items:center;gap:8px;justify-content:flex-end}
.sc .tr{width:70px;height:6px;border-radius:6px;background:#eceee9;overflow:hidden}
.sc .tr i{display:block;height:100%;background:var(--g);border-radius:6px}
.filters{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px;align-items:center}
.filters select,.filters input{font:inherit;font-size:13px;border:1px solid var(--line);border-radius:9px;padding:7px 10px;
background:var(--card);color:var(--ink)}
.filters input{width:92px}
.filters .count{margin-left:auto;color:var(--mute);font-size:12.5px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(400px,1fr));gap:12px}
.it{display:grid;grid-template-columns:auto 1fr auto;gap:14px;border:1px solid var(--line);border-radius:13px;padding:11px;
background:var(--card);transition:box-shadow .2s,border-color .2s}
.it:hover{border-color:#cfd6cb;box-shadow:0 4px 18px rgba(20,30,15,.06)}
.it.fresh{border-color:var(--g);box-shadow:0 0 0 3px var(--gs),0 6px 24px rgba(67,194,43,.18)}
.ph{display:grid;grid-template-columns:78px 40px;grid-template-rows:1fr 1fr;gap:4px;height:106px;position:relative}
.ph img{width:100%;height:100%;object-fit:cover;border-radius:8px;background:#eef0ec;display:block}
.ph img:first-child{grid-row:1/3}
.ph.one{grid-template-columns:78px}
.fav{position:absolute;top:5px;left:5px;background:rgba(255,255,255,.92);border-radius:20px;font-size:10.5px;font-weight:600;
padding:1px 6px;color:#d0344a}
.inf{min-width:0;display:flex;flex-direction:column;gap:3px}
.row1{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.brand{font-weight:700;font-size:13.5px}
.pill{font-size:11px;background:var(--soft);border:1px solid var(--line);color:var(--mute);border-radius:20px;padding:0 7px}
.ttl{font-size:12.5px;color:#3c423d;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.meta{font-size:11.5px;color:var(--mute)}
.pr{font-weight:700;font-size:15px;margin-top:auto}
.lk{font-size:12px;color:var(--blue);text-decoration:none;font-weight:500}
.lk:hover{text-decoration:underline}
.rt{display:flex;flex-direction:column;align-items:flex-end;justify-content:space-between;gap:6px;text-align:right}
.ago{font-size:11.5px;color:var(--mute);white-space:nowrap}
.in{font-size:11.5px;background:var(--bs);color:var(--blue);border-radius:20px;padding:2px 9px;font-weight:600;white-space:nowrap}
.new{font-size:10px;font-weight:700;background:var(--g);color:#0d2a07;border-radius:6px;padding:1px 6px;letter-spacing:.04em}
.empty{color:var(--mute);text-align:center;padding:36px 10px}
.tg{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px}
.tc{display:block;text-decoration:none;border:1px solid var(--line);border-radius:13px;padding:16px;background:var(--card)}
.tc:hover{border-color:var(--g)}
.tc h3{margin:0 0 10px;font-size:14.5px}
.tc .l{display:flex;justify-content:space-between;font-size:12.5px;color:var(--mute);padding:3px 0}
.tc .l b{color:var(--ink);font-variant-numeric:tabular-nums}
.form label{display:block;font-size:12.5px;color:var(--mute);margin:0 0 5px;font-weight:500}
.form input{width:100%;font:inherit;font-size:14px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;
background:var(--soft);margin-bottom:14px}
.form input:focus{outline:2px solid var(--gs);border-color:var(--g);background:#fff}
.steps{margin:0 0 18px;padding-left:18px;color:var(--mute);font-size:13px}
.steps li{margin:3px 0}
.logs{font:11.5px/1.6 ui-monospace,Menlo,monospace;color:var(--mute);max-height:220px;overflow:auto;white-space:pre-wrap;margin:0}
.foot{color:var(--mute);font-size:12px;margin-top:6px}
.livedot{width:8px;height:8px;border-radius:50%;background:var(--g);box-shadow:0 0 0 3px var(--gs);animation:p 1.4s infinite}
.nav.on .livedot{background:#0d2a07;box-shadow:none}
.lbar{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:18px}
.lstat{font-size:13px;color:var(--mute);display:flex;align-items:center;gap:8px}
.chk{font-size:13px;color:var(--mute);display:flex;align-items:center;gap:6px;cursor:pointer}
.fgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(195px,1fr));gap:12px}
.fc{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;display:flex;flex-direction:column;animation:in .35s ease}
@keyframes in{from{opacity:0;transform:translateY(-8px)}to{opacity:1;transform:none}}
.fc.deal{border-color:var(--g);box-shadow:0 0 0 3px var(--gs),0 8px 26px rgba(67,194,43,.2)}
.fimg{position:relative;aspect-ratio:4/5;background:#e9ebe6}
.fimg img{width:100%;height:100%;object-fit:cover;display:block}
.chip{position:absolute;top:9px;font-size:11.5px;font-weight:600;background:rgba(20,22,20,.72);color:#fff;border-radius:20px;
padding:3px 9px;max-width:62%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chip.l{left:9px}.chip.r{right:9px}
.chip.d{top:auto;bottom:9px;left:9px;background:var(--g);color:#0d2a07}
.fb{padding:11px 12px 12px;display:flex;flex-direction:column;gap:6px;flex:1}
.ft{font-weight:600;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fp{display:flex;align-items:baseline;gap:7px}.fp b{font-size:17px}.fp span{font-size:12px;color:var(--mute)}
.tags{display:flex;flex-wrap:wrap;gap:5px}
.tags span{font-size:11px;background:var(--soft);border:1px solid var(--line);border-radius:20px;padding:1px 8px;color:#4a514b}
.est{font-size:12px;color:var(--mute);border-top:1px dashed var(--line);padding-top:7px;margin-top:auto}
.est b{color:var(--ink)}.est .pos{color:var(--g2);font-weight:700}.est .neg{color:var(--red);font-weight:600}
.buy{display:block;text-align:center;background:var(--g);color:#0d2a07;font-weight:700;text-decoration:none;padding:10px;font-size:13.5px}
.buy:hover{background:#4fd136}
@media(max-width:900px){.app{grid-template-columns:1fr}aside{position:static;height:auto}.grid{grid-template-columns:1fr}}

/* Product UI polish: neutral surfaces, clear hierarchy, restrained accent. */
:root{--bg:#f7f8fa;--card:#fff;--line:#e4e7eb;--ink:#17201b;--mute:#68736d;--soft:#f1f4f2;
--g:#2fae4a;--g2:#22843a;--gs:#e8f6ec;--blue:#3567b8;--bs:#edf3ff;--red:#c53b38}
body{letter-spacing:-.005em}
.app{grid-template-columns:264px 1fr}
aside{padding:22px 16px;background:#fbfcfb;box-shadow:8px 0 24px rgba(24,35,28,.025)}
.logo{padding:3px 9px 22px;font-size:16px;letter-spacing:-.02em}
.mark{width:32px;height:32px;border-radius:10px;background:#193b29;color:#fff;box-shadow:none}
.nav{padding:10px 11px;border:1px solid transparent;color:#344039}
.nav:hover{background:#f0f4f1;border-color:#e4ebe5}
.nav.on{background:#e5f4e9;color:#1d6f34;border-color:#cfe8d5}
.nav.on .n{background:#c9e8d0;color:#1d6f34}
.newbtn{margin:12px 2px 0;padding:9px;border-color:#cbd6ce;background:#fff}
main{max-width:1540px;width:100%;padding:34px 42px 72px}
.top{margin-bottom:26px}
h1{font-size:27px;font-weight:720;letter-spacing:-.035em}
.sub{font-size:14px;color:#718078}
.btn{border-radius:10px;padding:9px 14px;box-shadow:0 1px 1px rgba(20,30,22,.03)}
.btn.pri{background:#193b29;border-color:#193b29;color:#fff}
.btn.pri:hover{background:#245239;border-color:#245239}
.card,.kpi,.tc,.it{box-shadow:0 1px 2px rgba(22,35,27,.025)}
.card{border-radius:16px;padding:22px 24px;margin-bottom:20px}
.kpis{gap:14px;margin-bottom:20px}
.kpi{border-radius:16px;padding:18px 20px}
.kpi b{font-size:26px}
.kpi.hl{background:#f0f8f2;border-color:#d6ebda}
.kpi.hl b{color:#22843a}
.lbar{background:#fff;border:1px solid var(--line);border-radius:14px;padding:11px 13px;margin-bottom:20px;box-shadow:0 1px 2px rgba(22,35,27,.025)}
.lstat{font-weight:600;color:#33433a;margin-right:auto}
.lstat .dot{margin-right:1px}
.chk{padding:7px 9px;border-radius:8px;color:#56635a}
.chk:hover{background:var(--soft)}
.chk input{accent-color:var(--g2)}
.fgrid{grid-template-columns:repeat(auto-fill,minmax(225px,1fr));gap:16px}
.fc{border-radius:16px;border-color:#e1e6e2;box-shadow:0 2px 6px rgba(23,36,28,.035);transition:transform .18s,box-shadow .18s,border-color .18s}
.fc:hover{transform:translateY(-2px);border-color:#b9d8c0;box-shadow:0 10px 26px rgba(23,36,28,.10)}
.fc.deal{border-color:#58b56b;box-shadow:0 0 0 3px #e8f6ec,0 10px 26px rgba(47,174,74,.14)}
.fimg{background:#eef1ef}
.chip{background:rgba(22,31,26,.76);font-size:11px;padding:4px 9px}
.chip.d{background:#dff3e3;color:#216b34}
.fb{padding:13px 14px 14px;gap:7px}
.ft{font-size:14px;line-height:1.3}
.fp b{font-size:18px}
.tags span{background:#f4f6f5;border-color:#e1e6e2;color:#56635a}
.buy{background:#193b29;color:#fff;padding:11px;font-size:13px;letter-spacing:.005em}
.buy:hover{background:#245239}
.empty{background:#fff;border:1px dashed #d4ddd6;border-radius:14px}
@media(max-width:1100px){main{padding:28px 24px}.fgrid{grid-template-columns:repeat(auto-fill,minmax(210px,1fr))}}
@media(max-width:640px){main{padding:22px 14px 48px}.top{align-items:stretch;flex-direction:column}.top .btn{align-self:flex-start}.lbar{align-items:stretch}.lstat{width:100%}.fgrid{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.fc{border-radius:13px}.fb{padding:10px}.ft{font-size:12.5px}.fp b{font-size:16px}.fp span{font-size:10.5px}.tags span{font-size:10px;padding:1px 6px}.buy{font-size:12px;padding:9px 5px}}
.filter-form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 14px}
.filter-form-grid select{width:100%;font:inherit;font-size:14px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--soft);color:var(--ink);margin-bottom:14px}
details summary{user-select:none}
@media(max-width:640px){.filter-form-grid{grid-template-columns:1fr}}
.topbar{display:flex;align-items:center;gap:24px;height:58px;margin:-34px -42px 32px;padding:0 42px;border-bottom:1px solid #2a2d35;background:#0d0f14;color:#aeb3c0;font-size:15px}
.topbar a{text-decoration:none}.topbar a:hover{color:#fff}.topbrand{display:flex;align-items:center;gap:9px;color:#fff!important;font-size:18px;font-weight:700}.topbrand .mark{width:28px;height:28px;background:#d7ff38;color:#111; font-size:11px}
.topsep{color:#444956}.topsearch{margin-left:auto;width:min(360px,32vw);padding:10px 15px;border-radius:11px;background:#1a1d25;color:#757b89;border:1px solid #292d38}.topnew{background:#d7ff38;color:#111!important;border-radius:10px;padding:10px 14px;font-weight:650}
body{background:#0b0d12;color:#f4f5f7}.app{grid-template-columns:238px 1fr}.app aside{background:#101218;border-right:1px solid #282c35;color:#dfe2e8}.app main{background:#0b0d12}
.logo{color:#fff!important}.nav{color:#aeb3c0}.nav:hover{background:#1b1e27;border-color:#2a2f3a}.nav.on{background:#242832;color:#fff;border-color:#303642}.nav .n{background:#1b1e27;color:#9da4b2}.nav.on .n{background:#d7ff38;color:#101218}.navh{color:#707787}.newbtn{border-color:#3a404d;color:#aeb3c0;background:#151820}.side-foot{border-color:#2a2e38}.btn{background:#171a22;border-color:#303642;color:#e8eaf0}.btn:hover{border-color:#586171}.btn.pri{background:#d7ff38;border-color:#d7ff38;color:#101218}.btn.pri:hover{background:#e2ff70}
h1{color:#fff;font-size:29px}.sub{color:#8e96a5}.card,.kpi,.tc,.it,.fc,.lbar,.filter-table{background:#171a22;border-color:#2a2f39;color:#eef0f4;box-shadow:none}.card h2,.kpi b,.tc .l b,.ft,.fp b,.est b{color:#f4f5f7}.kpi span,.kpi small,.tc .l,.meta,.ago,.lstat,.chk,.est{color:#929aaa}.kpi.hl{background:#1b2a25;border-color:#305941}.kpi.hl b{color:#aef34d}.filters select,.filters input,.form input,.filter-form-grid select,.filters-toolbar input{background:#171a22;color:#eef0f4;border-color:#303642}.empty{background:#171a22;border-color:#343b49;color:#929aaa}.lbar{background:#151820}.fimg{background:#20242d}.tags span,.filter-criteria span{background:#222630;border-color:#343b49;color:#b1b8c5}.buy{background:#d7ff38;color:#111}.buy:hover{background:#e2ff70}.chip.d{background:#d7ff38;color:#111}.fc.deal{border-color:#b9e63a;box-shadow:0 0 0 2px #334c20}.filter-head{background:#11141a;color:#858d9d}.filter-row{border-color:#2a2f39}.filter-name a{color:#f4f5f7}.filter-activity{color:#aeb3c0}.filter-activity b{color:#d7ff38}.topbar+.top{margin-top:0}
@media(max-width:900px){.topbar{margin:-28px -24px 26px;padding:0 24px}.topbar a:not(.topbrand),.topsep{display:none}.topsearch{margin-left:auto;width:42px;font-size:0}.topsearch:first-letter{font-size:20px}.app{grid-template-columns:1fr}}
@media(max-width:640px){.topbar{margin:-22px -14px 22px;padding:0 14px}.topbrand{font-size:16px}.topnew{font-size:12px;padding:8px}.topsearch{display:none}}
.filters-toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:16px}
.filters-toolbar input{flex:1;min-width:220px;font:inherit;padding:10px 13px;border:1px solid var(--line);border-radius:10px;background:#fff}
.filter-table{width:100%;overflow:auto;border:1px solid var(--line);border-radius:14px;background:#fff}
.filter-row{display:grid;grid-template-columns:minmax(180px,1.3fr) minmax(230px,2fr) 120px 130px 100px 82px;align-items:center;gap:14px;padding:14px 16px;border-bottom:1px solid var(--line);min-width:900px}
.filter-row:last-child{border-bottom:0}.filter-head{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--mute);background:#fafbfa;padding-top:11px;padding-bottom:11px}
.filter-name{font-weight:650}.filter-criteria{display:flex;gap:6px;flex-wrap:wrap}.filter-criteria span{font-size:11px;padding:4px 8px;border-radius:7px;background:var(--soft);border:1px solid var(--line);color:#55635a;white-space:nowrap;max-width:150px;overflow:hidden;text-overflow:ellipsis}
.filter-activity{color:var(--mute);font-variant-numeric:tabular-nums}.filter-activity b{color:var(--ink)}
.switch{position:relative;width:42px;height:24px;display:inline-block}.switch input{opacity:0;width:0;height:0}.slider{position:absolute;inset:0;border-radius:20px;background:#dfe4e0;cursor:pointer}.slider:before{content:"";position:absolute;width:18px;height:18px;left:3px;top:3px;border-radius:50%;background:#fff;transition:.18s;box-shadow:0 1px 3px #0002}.switch input:checked+.slider{background:#baff35}.switch input:checked+.slider:before{transform:translateX(18px);background:#17201b}
"""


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
        """SELECT t.name, COALESCE(SUM(i.status='sold'),0) AS s FROM trackers t
           LEFT JOIN items i ON i.tracker=t.name GROUP BY t.name ORDER BY t.name""").fetchall()
    nav = "".join(
        f'<a class="nav {"on" if active == t["name"] else ""}" href="/t?name={quote(t["name"])}">'
        f'<span class="t">{esc(t["name"])}</span><span class="n">{t["s"]}</span></a>' for t in trackers)
    running, stxt = status_text()
    banner = f'<div class="msg {kind}">{esc(msg)}</div>' if msg else ""
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)} · Vinted Tracker</title>
<style>{CSS}</style></head><body><div class="app">
<aside>
  <a class="logo" href="/"><span class="mark">VT</span>Vinted Tracker</a>
  <a class="nav {'on' if active == '__feed' else ''}" href="/feed"><span class="t">Flux direct</span><span class="livedot"></span></a>
  <a class="nav {'on' if active == '__filters' else ''}" href="/filters"><span class="t">Filtres</span></a>
  <a class="nav {'on' if active == '__home' else ''}" href="/"><span class="t">Vue d'ensemble</span></a>
  <div class="navh">Trackers</div>
  {nav or '<div class="sub" style="padding:0 10px">Aucun tracker</div>'}
  <a class="newbtn" href="/new">+ Nouveau tracker</a>
  <div class="side-foot">
    <div><span class="dot {'on' if running else ''}" id="dot"></span><span id="stxt">{esc(stxt)}</span></div>
    <form method="post" action="/run"><button class="btn full" type="submit">Analyser maintenant</button></form>
  </div>
</aside>
<main><div class="topbar"><a class="topbrand" href="/"><span class="mark">VT</span> Vinted Tracker</a><span class="topsep">|</span><a href="/feed">Flux direct</a><a href="/filters">Filtres</a><div class="topsearch">⌕&nbsp; Rechercher dans tes trackers…</div><a href="/new" class="topnew">+ Nouveau filtre</a></div>{banner}{body}</main></div>
<script>
let wasRunning={str(running).lower()};
async function poll(){{try{{const s=await (await fetch('/api/state')).json();
document.getElementById('stxt').textContent=s.text;
document.getElementById('dot').className='dot'+(s.running?' on':'');
const lg=document.getElementById('logs');if(lg){{const b=lg.scrollTop+lg.clientHeight>=lg.scrollHeight-10;
lg.textContent=s.logs.join('\\n');if(b)lg.scrollTop=lg.scrollHeight;}}
const typing=[...document.querySelectorAll('input')].some(i=>i===document.activeElement||(i.type!=='hidden'&&i.value));
if(wasRunning&&!s.running&&!typing)location.reload();wasRunning=s.running;}}catch(e){{}}}}
setInterval(poll,5000);
const lg=document.getElementById('logs');if(lg)lg.scrollTop=lg.scrollHeight;
</script></body></html>"""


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
    trackers = [r["name"] for r in con.execute("SELECT name FROM trackers ORDER BY name")]
    if not trackers:
        body = """<div class="top"><div><h1>Bienvenue</h1>
        <p class="sub">Crée ton premier tracker pour voir ce qui se vend vraiment sur Vinted.</p></div></div>
        <div class="card"><h2>Comment ça marche</h2><ol class="steps">
        <li>Sur vinted.fr, règle une recherche : marque, catégorie, prix, état…</li>
        <li>Copie l'adresse de la page de résultats et colle-la dans un nouveau tracker.</li>
        <li>L'outil relève les nouvelles annonces toutes les 30 min et repère celles qui se vendent.</li>
        <li>Après quelques jours, tu vois les marques qui partent, à quel prix et en combien de temps.</li></ol>
        <a class="btn pri" href="/new">+ Créer un tracker</a></div>"""
        return layout(con, "__home", "Vue d'ensemble", body + logs_card())
    datas = {n: tracker_data(con, n, cfg) for n in trackers}
    tot = sum(d["total"] for d in datas.values())
    sold = sum(d["sold"] for d in datas.values())
    per_day = collections.OrderedDict()
    for d in datas.values():
        for k, v in d["per_day"].items():
            per_day[k] = per_day.get(k, 0) + v
    all_cards = sorted((c for d in datas.values() for c in d["cards"]), key=lambda c: c["ago"] if c["ago"] is not None else 1e9)
    prices = [c["price"] for c in all_cards]
    tcards = "".join(f"""<a class="tc" href="/t?name={quote(n)}"><h3>{esc(n)}</h3>
      <div class="l">Ventes détectées<b>{d['sold']}</b></div>
      <div class="l">Taux de vente<b>{pct(d['rate'])}</b></div>
      <div class="l">Prix médian vendu<b>{eur(d['median_price'])}</b></div>
      <div class="l">Délai médian<b>{duration(d['median_days'])}</b></div>
      <div class="l">Meilleure marque<b>{esc(d['brands'][0]['brand']) if d['brands'] else '—'}</b></div></a>"""
                     for n, d in datas.items())
    body = f"""<div class="top"><div><h1>Vue d'ensemble</h1>
      <p class="sub">{len(trackers)} tracker(s) · mis à jour en continu</p></div>
      <a class="btn pri" href="/new">+ Nouveau tracker</a></div>
    <div class="kpis">
      <div class="kpi"><span>Annonces suivies</span><b>{tot}</b></div>
      <div class="kpi hl"><span>Ventes détectées</span><b>{sold}</b></div>
      <div class="kpi"><span>Taux de vente</span><b>{pct(sold / tot if tot else None)}</b></div>
      <div class="kpi"><span>Prix médian vendu</span><b>{eur(med(prices))}</b></div>
    </div>
    <div class="card"><h2>Ventes détectées</h2><p class="h2s">14 derniers jours, tous trackers</p>{chart(per_day)}</div>
    <div class="card"><h2>Tes trackers</h2><p class="h2s">Clique pour le détail</p><div class="tg">{tcards}</div></div>
    <div class="card"><h2>Dernières ventes</h2><p class="h2s">Tous trackers confondus</p>
      {cards_block(all_cards[:12], with_filters=False)}</div>
    {logs_card()}"""
    return layout(con, "__home", "Vue d'ensemble", body)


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
    <div class="card"><h2>Dernières ventes</h2><p class="h2s">Annonces vendues récemment sur ce tracker ({d['sold']} au total)</p>
      {cards_block(d['cards'], with_filters=True)}</div>"""
    return layout(con, name, name, body)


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
${{c.cond?`<span class="pill">${{e(c.cond)}}</span>`:''}}${{fresh?'<span class="new">NEW</span>':''}}</div>
<div class="ttl">${{e(c.title)}}</div><div class="meta">${{c.size?'Taille '+e(c.size):''}}</div>
<div class="pr">${{eur(c.price)}}</div><a class="lk" href="${{e(c.url)}}" target="_blank" rel="noopener">Voir l'annonce ↗</a></div>
<div class="rt"><span class="ago">Vendu il y a ${{dur(c.ago)}}</span><span class="in">Vendu en ${{dur(c.in)}}</span></div></div>`;}}
function draw(){{let L=D.slice();if(sel('fb')){{const b=sel('fb').value,cd=sel('fc').value,mn=parseFloat(sel('fmin').value),mx=parseFloat(sel('fmax').value),s=sel('fs').value;
L=L.filter(c=>(!b||c.brand===b)&&(!cd||c.cond===cd)&&(isNaN(mn)||c.price>=mn)&&(isNaN(mx)||c.price<=mx));
if(s==='fast')L.sort((a,b)=>(a.in??1e9)-(b.in??1e9));if(s==='pdesc')L.sort((a,b)=>(b.price??0)-(a.price??0));
if(s==='pasc')L.sort((a,b)=>(a.price??0)-(b.price??0));sel('fn').textContent=L.length+' vente(s)';}}
G.innerHTML=L.slice(0,lim).map(card).join('')||'<div class="empty">Aucune vente avec ces filtres.</div>';
M.style.display=L.length>lim?'':'none';}}
M.onclick=()=>{{lim+=24;draw();}};draw();}})();</script>"""


def feed_rows(con, cfg, after=0, limit=80):
    rows = con.execute(
        """SELECT i.rowid AS rid, i.* FROM items i JOIN trackers t ON t.name=i.tracker
           WHERE i.live_seen=1 AND i.rowid>? ORDER BY i.rowid DESC LIMIT ?""", (after, limit)).fetchall()
    out = []
    for r in rows:
        try:
            photos = json.loads(r["photos"] or "[]")
        except ValueError:
            photos = []
        est, n, scope, margin, deal = L.appraise(con, cfg, r["tracker"], r["brand"], r["price"], r["total"])
        out.append({"id": r["id"], "rid": r["rid"], "tracker": r["tracker"], "title": r["title"], "brand": r["brand"],
                    "size": r["size"], "cond": r["condition"], "price": r["price"], "total": r["total"],
                    "url": r["url"], "photo": (photos[0] if photos else r["photo"]), "favs": r["favs"],
                    "seen": T.parse_iso(r["first_seen"]).timestamp(), "status": r["status"],
                    "est": est, "n": n, "scope": scope, "margin": margin, "deal": deal})
    return out


def live_status():
    S = L.STATE
    if not S["on"]:
        return "Aucun filtre en direct"
    cyc = S.get("cycle_s") or (S["filters"] * (S["delay"] or 1.0))
    txt = f"En direct · {S['filters']} filtre(s) · chaque filtre relu toutes les ~{cyc:.0f} s"
    if S.get("last_new"):
        sec = int(time.time() - S["last_new"])
        txt += f" · dernière nouveauté il y a {sec // 60} min {sec % 60:02d} s" if sec >= 60 else f" · dernière nouveauté il y a {sec} s"
    if S["last"] and time.time() - S["last"] > 30:
        txt = "En pause : Vinted freine, reprise automatique…"
    if S.get("last_error") and S.get("last_status") not in (None, 200):
        txt += f" · dernière erreur {S['last_error']}"
    return txt.replace(".", ",")


def page_feed(con, cfg):
    data = json.dumps(feed_rows(con, cfg), ensure_ascii=False).replace("</", "<\\/")
    body = f"""<div class="top"><div><h1>Flux direct</h1>
      <p class="sub">Les nouvelles annonces de tous tes filtres, dès qu'elles sont mises en ligne.</p></div></div>
    <div class="lbar">
      <span class="lstat"><span class="dot on" id="ldot"></span><span id="lstat">Connexion…</span></span>
      <label class="chk"><input type="checkbox" id="onlydeal"> Bonnes affaires seulement</label>
      <label class="chk"><input type="checkbox" id="snd" checked> Son</label>
      <button class="btn" id="notif">Activer les notifications du navigateur</button>
      <button class="btn" id="notifToggle" type="button">Notifications : activées</button>
    </div>
    <div class="fgrid" id="feed"></div>
    <div class="empty" id="fempty" style="display:none">Rien pour l'instant. Les nouvelles annonces de tes filtres apparaîtront ici en direct.</div>
<script>(()=>{{
let D={data};let last=D.length?Math.max(...D.map(x=>x.rid)):0;
const F=document.getElementById('feed'),E=document.getElementById('fempty'),OD=document.getElementById('onlydeal');
const Q=[];let draining=false;
const seenIds=new Set();D=D.filter(c=>{{if(seenIds.has(c.id))return false;seenIds.add(c.id);return true;}});
let notificationsOn=true;try{{notificationsOn=localStorage.getItem('notifications')!=='0';}}catch(_){{}}
const NT=document.getElementById('notifToggle');
function paintNotifications(){{NT.textContent='Notifications : '+(notificationsOn?'activées':'coupées');NT.classList.toggle('pri',notificationsOn);}}
paintNotifications();
NT.onclick=async()=>{{notificationsOn=!notificationsOn;try{{localStorage.setItem('notifications',notificationsOn?'1':'0');}}catch(_){{}}
 await fetch('/notifications',{{method:'POST',headers:{{'Content-Type':'application/x-www-form-urlencoded'}},body:'enabled='+(notificationsOn?'1':'0')}});paintNotifications();}};
const e=s=>(s??'').toString().replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]);
const eur=x=>x==null?'—':(Math.round(x*100)/100).toFixed(2).replace('.',',')+' €';
const ago=t=>{{const s=Math.max(0,Date.now()/1000-t);if(s<60)return'il y a '+Math.round(s)+' s';if(s<3600)return'il y a '+Math.round(s/60)+' min';
if(s<86400)return'il y a '+Math.round(s/3600)+' h';return'il y a '+Math.round(s/86400)+' j';}};
try{{OD.checked=localStorage.getItem('od')==='1';}}catch(_){{}}
function card(c){{
 const est=c.est==null?`<div class="est">Revente : pas encore de données sur ce filtre</div>`:
  `<div class="est">Revente ~<b>${{eur(c.est)}}</b> <span style="opacity:.7">(${{c.n}} ${{c.scope}})</span><br>
   Marge <span class="${{c.margin>=0?'pos':'neg'}}">${{c.margin>=0?'+':''}}${{eur(c.margin)}}</span></div>`;
 return `<div class="fc ${{c.deal?'deal':''}}"><div class="fimg">${{c.photo?`<img loading="lazy" src="${{e(c.photo)}}" alt="">`:''}}
 <span class="chip l">${{e(c.tracker)}}</span><span class="chip r" data-t="${{c.seen}}">${{ago(c.seen)}}</span>
 ${{c.deal?'<span class="chip d">Bonne affaire</span>':''}}</div>
 <div class="fb"><div class="ft" title="${{e(c.title)}}">${{e(c.title)}}</div>
 <div class="fp"><b>${{eur(c.price)}}</b>${{c.total?`<span>~${{eur(c.total)}} avec protection</span>`:''}}</div>
 <div class="tags">${{[c.brand,c.size,c.cond].filter(Boolean).map(x=>`<span>${{e(x)}}</span>`).join('')}}${{c.status==='sold'?'<span style="color:var(--red)">Vendu</span>':''}}</div>
 ${{est}}</div><a class="buy" href="${{e(c.url)}}" target="_blank" rel="noopener">Voir sur Vinted ↗</a></div>`;}}
function draw(){{const Lst=OD.checked?D.filter(c=>c.deal):D;F.innerHTML=Lst.slice(0,150).map(card).join('');E.style.display=Lst.length?'none':'';}}
OD.onchange=()=>{{try{{localStorage.setItem('od',OD.checked?'1':'0');}}catch(_){{}}draw();}};
const AC=window.AudioContext?new AudioContext():null;
function beep(deal){{if(!document.getElementById('snd').checked||!AC)return;try{{const o=AC.createOscillator(),g=AC.createGain();
o.frequency.value=deal?1046:660;g.gain.setValueAtTime(.12,AC.currentTime);g.gain.exponentialRampToValueAtTime(.001,AC.currentTime+.35);
o.connect(g);g.connect(AC.destination);o.start();o.stop(AC.currentTime+.35);}}catch(_){{}}}}
document.getElementById('notif').onclick=()=>{{if('Notification' in window)Notification.requestPermission();if(AC)AC.resume();}};
function browserNotify(c){{
 if(!notificationsOn||!('Notification' in window)||Notification.permission!=='granted')return;
 const n=new Notification((c.deal?'Bonne affaire · ':'Nouvelle annonce · ')+c.brand+' · '+eur(c.price),{{body:c.title+(c.est?' — revente ~'+eur(c.est):''),icon:c.photo||undefined,tag:'vinted-'+c.rid,renotify:true}});
 n.onclick=()=>{{window.focus();window.open(c.url,'_blank','noopener,noreferrer');n.close();}};
}}
function drain(){{if(draining||!Q.length)return;draining=true;const c=Q.shift();
 const show=!OD.checked||c.deal;if(show){{D=[c].concat(D).slice(0,500);draw();beep(c.deal);browserNotify(c);}}
 setTimeout(()=>{{draining=false;drain();}},350);
}}
async function tick(){{try{{const r=await(await fetch('/api/feed?after='+last+'&_='+Date.now(),{{cache:'no-store'}})).json();
 document.getElementById('lstat').textContent=r.status;
 document.getElementById('ldot').className='dot'+(r.on?' on':'');
 if(r.items.length){{last=Math.max(last,...r.items.map(x=>x.rid));r.items.sort((a,b)=>a.rid-b.rid).forEach(c=>{{if(!seenIds.has(c.id)){{seenIds.add(c.id);Q.push(c);}}}});drain();}}
}}catch(_){{}}}}
setInterval(tick,1000);tick();
setInterval(()=>document.querySelectorAll('[data-t]').forEach(x=>x.textContent=ago(+x.dataset.t)),1000);
draw();}})();</script>"""
    return layout(con, "__feed", "Flux direct", body)


def logs_card():
    return f"""<div class="card"><h2>Journal</h2><p class="h2s">Ce que fait l'outil en ce moment</p>
<pre class="logs" id="logs">{esc(chr(10).join(list(LOGS)[-60:]))}</pre></div>"""


def build_filter_url(f):
    """Construit une recherche Vinted depuis le formulaire sans effacer l'option URL avancée."""
    terms = [f.get(k, "") for k in ("keywords", "brand", "category", "gender", "size", "condition", "color", "material", "style") if f.get(k, "")]
    params = {"order": f.get("order") or "newest_first", "per_page": "96"}
    if terms:
        params["search_text"] = " ".join(terms)
    if f.get("price_from"):
        params["price_from"] = f["price_from"]
    if f.get("price_to"):
        params["price_to"] = f["price_to"]
    return "https://www.vinted.fr/catalog?" + urlencode(params)


def page_new(con):
    brands = sorted({r[0] for r in con.execute("SELECT DISTINCT brand FROM items WHERE brand IS NOT NULL AND brand!='' ORDER BY brand").fetchall()})
    sizes = sorted({r[0] for r in con.execute("SELECT DISTINCT size FROM items WHERE size IS NOT NULL AND size!='' ORDER BY size").fetchall()})
    conditions = sorted({r[0] for r in con.execute("SELECT DISTINCT condition FROM items WHERE condition IS NOT NULL AND condition!='' ORDER BY condition").fetchall()})
    brand_options = ''.join(f'<option value="{esc(b)}">' for b in brands)
    size_options = ''.join(f'<option value="{esc(s)}">{esc(s)}</option>' for s in sizes)
    condition_options = ''.join(f'<option value="{esc(c)}">{esc(c)}</option>' for c in conditions)
    categories = ('Vêtements', 'Vestes et manteaux', 'Pulls et sweats', 'Chemises', 'Pantalons',
                  'Chaussures', 'Sacs', 'Accessoires', 'Enfants', 'Maison')
    category_options = ''.join(f'<option value="{esc(c)}">{esc(c)}</option>' for c in categories)
    body = f"""<div class="top"><div><h1>Nouveau tracker</h1>
      <p class="sub">Construis ton filtre et reçois chaque nouvelle annonce dans le flux direct.</p></div></div>
    <div class="card form" style="max-width:820px"><h2>Créer un filtre</h2><p class="h2s">Les champs sont combinés dans une recherche Vinted actualisée automatiquement.</p>
      <form method="post" action="/add">
        <label>Nom du filtre</label><input name="name" placeholder="ex. Barbour homme" required autofocus>
        <div class="filter-form-grid">
          <div><label>Mots-clés</label><input name="keywords" placeholder="ex. wax, veste, vintage"></div>
          <div><label>Marque</label><input name="brand" list="brand-list" placeholder="Toutes les marques ou saisir une marque"><datalist id="brand-list">{brand_options}</datalist></div>
          <div><label>Catégorie</label><select name="category"><option value="">Toutes les catégories</option>{category_options}</select></div>
          <div><label>Sexe</label><select name="gender"><option value="">Tous</option><option>Femme</option><option>Homme</option><option>Enfant</option><option>Unisexe</option></select></div>
          <div><label>Taille</label><select name="size"><option value="">Toutes les tailles</option>{size_options}</select></div>
          <div><label>État</label><select name="condition"><option value="">Tous les états</option>{condition_options}</select></div>
          <div><label>Couleur</label><select name="color"><option value="">Toutes les couleurs</option><option>Noir</option><option>Bleu</option><option>Marron</option><option>Beige</option><option>Gris</option><option>Blanc</option><option>Vert</option><option>Rouge</option><option>Rose</option><option>Violet</option><option>Jaune</option><option>Orange</option><option>Multicolore</option></select></div>
          <div><label>Matière</label><select name="material"><option value="">Toutes les matières</option><option>Cuir</option><option>Coton</option><option>Laine</option><option>Cachemire</option><option>Lin</option><option>Polyester</option><option>Jean</option><option>Velours</option><option>Fourrure</option><option>Similicuir</option></select></div>
          <div><label>Style / coupe</label><input name="style" placeholder="ex. vintage, oversize, workwear"></div>
          <div><label>Vendeur</label><select name="seller"><option value="">Tous les vendeurs</option><option>Particulier</option><option>Professionnel</option></select></div>
          <div><label>Prix maximum (€)</label><input name="price_to" type="number" min="0" step="0.01" placeholder="ex. 80"></div>
          <div><label>Prix minimum (€)</label><input name="price_from" type="number" min="0" step="0.01" placeholder="ex. 10"></div>
          <div><label>Ordre</label><select name="order"><option value="newest_first">Plus récentes d'abord</option><option value="price_low_to_high">Prix croissant</option><option value="price_high_to_low">Prix décroissant</option></select></div>
        </div>
        <details style="margin:8px 0 16px"><summary style="cursor:pointer;color:var(--mute);font-size:13px">Recherche Vinted avancée (optionnel)</summary>
          <label style="margin-top:12px">URL complète</label><input name="url" placeholder="Colle une URL Vinted si tu veux conserver des filtres avancés">
        </details>
        <button class="btn pri" type="submit">Créer le filtre et activer le direct</button>
      </form></div>"""
    return layout(con, "__new", "Nouveau tracker", body)


def page_filters(con):
    rows = con.execute("SELECT * FROM trackers ORDER BY name COLLATE NOCASE").fetchall()
    items = []
    for t in rows:
        count = con.execute("SELECT COUNT(*) FROM items WHERE tracker=?", (t["name"],)).fetchone()[0]
        recent = con.execute("SELECT COUNT(*) FROM items WHERE tracker=? AND live_seen=1 AND first_seen >= datetime('now','-24 hours')", (t["name"],)).fetchone()[0]
        live = (t["live"] if "live" in t.keys() else 1) != 0
        params = T.url_to_params(t["url"])[1]
        criteria = []
        for key, label in (("search_text", "Recherche"), ("brand_ids[]", "Marque"), ("catalog_ids[]", "Catégorie"),
                           ("size_ids[]", "Taille"), ("status_ids[]", "État"), ("color_ids[]", "Couleur"),
                           ("material_ids[]", "Matière")):
            value = params.get(key) or params.get(key.replace("[]", ""))
            if value: criteria.append(f"{label} : {value}")
        if params.get("price_from") or params.get("price_to"):
            criteria.append(f"Prix : {params.get('price_from','0')}–{params.get('price_to','∞')} €")
        if not criteria: criteria.append("URL personnalisée")
        items.append(f"""<div class="filter-row" data-name="{esc(t['name'].lower())}">
          <div class="filter-name"><a href="/t?name={quote(t['name'])}">{esc(t['name'])}</a></div>
          <div class="filter-criteria">{''.join(f'<span title="{esc(c)}">{esc(c)}</span>' for c in criteria[:6])}</div>
          <div class="filter-activity"><b>{recent}</b> nouvelles<br><small>{count} suivies</small></div>
          <div class="filter-activity">{esc(t['created_at'][:10])}</div>
          <div><form method="post" action="/live"><input type="hidden" name="name" value="{esc(t['name'])}"><label class="switch" title="Activer ou désactiver le direct"><input type="checkbox" onchange="this.form.submit()" {'checked' if live else ''}><span class="slider"></span></label></form></div>
          <div><a class="btn" href="/t?name={quote(t['name'])}">Ouvrir</a></div>
        </div>""")
    body = f"""<div class="top"><div><h1>Filtres</h1><p class="sub">Gère tes recherches, leur activité et leur flux direct.</p></div><a class="btn pri" href="/new">+ Nouveau filtre</a></div>
    <div class="filters-toolbar"><input id="filterSearch" placeholder="Rechercher un filtre…"><span class="sub">{len(rows)} filtre(s)</span></div>
    <div class="filter-table"><div class="filter-row filter-head"><div>Nom</div><div>Critères</div><div>Activité</div><div>Créé le</div><div>Direct</div><div></div></div>
    {''.join(items) or '<div class="empty">Aucun filtre. Crée ton premier filtre pour commencer.</div>'}</div>
    <script>(()=>{{const q=document.getElementById('filterSearch');q.oninput=()=>document.querySelectorAll('.filter-row[data-name]').forEach(r=>r.style.display=r.dataset.name.includes(q.value.toLowerCase())?'':'none')}})();</script>"""
    return layout(con, "__filters", "Filtres", body)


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

    def form(self):
        n = int(self.headers.get("Content-Length") or 0)
        q = parse_qs(self.rfile.read(n).decode("utf-8"))
        return {k: v[0].strip() for k, v in q.items()}

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/health":
            con = T.db()
            try:
                trackers = con.execute("SELECT COUNT(*) FROM trackers").fetchone()[0]
                active = con.execute("SELECT COUNT(*) FROM trackers WHERE COALESCE(live,1)=1").fetchone()[0]
                items = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
                sold = con.execute("SELECT COUNT(*) FROM items WHERE status='sold'").fetchone()[0]
            finally:
                con.close()
            live_state = L.STATE
            data = json.dumps({
                "ok": bool(live_state["on"] and live_state["last_status"] in (None, 200)),
                "uptime_s": round(time.time() - STARTED_AT),
                "server": {"running": True, "analysis_running": STATE["running"]},
                "trackers": {"total": trackers, "direct": active},
                "items": {"total": items, "sold": sold},
                "live": {k: live_state.get(k) for k in ("on", "filters", "requests", "new_items", "errors", "last_status", "last_error", "last_new", "cycle_s")},
            }, ensure_ascii=False, default=str).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/api/state":
            running, text = status_text()
            data = json.dumps({"running": running, "text": text, "logs": list(LOGS)[-60:]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)
            return
        cfg = T.load_config()
        con = T.db()
        try:
            if u.path == "/api/feed":
                try:
                    after = int(q.get("after", "0"))
                except ValueError:
                    after = 0
                data = json.dumps({"items": feed_rows(con, cfg, after, 60), "status": live_status(),
                                   "on": L.STATE["on"], "debug": L.STATE}, ensure_ascii=False, default=str).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                self.send_header("Pragma", "no-cache")
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/feed":
                html_ = page_feed(con, cfg)
            elif u.path == "/":
                html_ = page_home(con, cfg)
            elif u.path == "/new":
                html_ = page_new(con)
            elif u.path == "/filters":
                html_ = page_filters(con)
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
        origin = self.headers.get("Origin") or ""
        if origin and not origin.startswith(("http://localhost", "http://127.0.0.1")):
            return self.send_html("Refusé", 403)
        f = self.form()
        if self.path == "/notifications":
            cfg = T.load_config()
            cfg["notif_mac"] = "toutes" if f.get("enabled") == "1" else "aucune"
            with open(T.CONFIG_PATH, "w", encoding="utf-8") as out:
                json.dump(cfg, out, indent=2, ensure_ascii=False)
            self.send_response(204)
            self.end_headers()
            return
        if self.path == "/add":
            name, url = f.get("name", ""), f.get("url", "")
            # URL complète prioritaire si elle est renseignée ; sinon le
            # constructeur de filtres produit une recherche Vinted valide.
            if not url:
                url = build_filter_url(f)
            if not name:
                return self.redirect("/new", "Donne un nom au tracker.", "err")
            try:
                T.url_to_params(url)
            except ValueError as e:
                return self.redirect("/new", str(e), "err")
            try:
                con = T.db()
                con.execute("INSERT OR REPLACE INTO trackers (name, url, created_at) VALUES (?,?,?)",
                            (name, url, T.iso(T.now())))
                con.commit()
                con.close()
            except Exception as e:
                log(f"Création impossible : {e}")
                return self.redirect("/new", "Base occupée, réessaie dans quelques secondes.", "err")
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
            return self.redirect(f"/t?name={quote(name)}")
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
    threading.Thread(target=worker, name="analysis", daemon=True).start()
    # Le flux direct doit être lancé indépendamment de l'analyse lente.  Le
    # wrapper rend une panne de démarrage visible dans le journal au lieu de
    # laisser le site afficher un faux état « en direct ».
    def direct_worker():
        log("Flux direct démarré")
        try:
            L.run(log)
        except Exception as e:
            log(f"Flux direct arrêté : {e}")

    threading.Thread(target=direct_worker, name="live-feed", daemon=True).start()
    log(f"Site lancé sur http://localhost:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
