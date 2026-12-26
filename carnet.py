"""Carnet de revente : stock, ventes, virements, bilan mensuel, boosts, sauvegardes.

Mêmes règles que le « Studio Revente » de Léo :
- achats datés par la date d'entrée, ventes par la date de vente ;
- bénéfice = ventes à coût connu − prix d'achat − frais − boosts (international 7 jours, −10 % déjà inclus) ;
  les articles « prix d'achat inconnu » sont exclus des marges ;
- boost : coût estimé (barème du 26/10/2026, interpolé), total réellement payé, ou aucun ;
  sans prix connu, base provisoire de 55 € ;
- marges avant impôts et cotisations ; les virements sont suivis à part, ce ne sont pas de nouvelles ventes.
Les ventes et achats synchronisés depuis Vinted (orders.py) alimentent le carnet automatiquement.
"""
import csv
import math
from datetime import date
import io
import json
import re
import uuid

import tracker as T

SCHEMA = """
CREATE TABLE IF NOT EXISTS carnet_items (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    buy_price REAL,
    buy_unknown INTEGER NOT NULL DEFAULT 0,
    sale_price REAL,
    status TEXT NOT NULL DEFAULT 'a_publier',     -- a_publier | en_ligne | vendu
    added_at TEXT NOT NULL,                       -- date d'entrée (AAAA-MM-JJ)
    sold_at TEXT,
    fees REAL NOT NULL DEFAULT 0,
    boost_mode TEXT NOT NULL DEFAULT 'estime',    -- estime | reel | aucun
    boost_paid REAL,
    vinted_sale_id TEXT UNIQUE,
    vinted_buy_id TEXT UNIQUE,
    note TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS carnet_transfers (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    amount REAL NOT NULL,
    note TEXT,
    received_at TEXT
);
"""
STATUSES = {"a_publier": "À publier", "en_ligne": "En ligne", "vendu": "Vendu"}
BOOST_POINTS = [(15, 1.89), (50, 2.59), (55, 2.71), (70, 3.07), (155, 5.08)]   # barème du 26/10/2026, −10 % inclus
BOOST_BASE = 55.0


def ensure(con):
    con.executescript(SCHEMA)
    columns = {r[1] for r in con.execute("PRAGMA table_info(carnet_items)")}
    for field in ("brand", "category", "forecast"):
        if field not in columns:
            try:
                con.execute(f"ALTER TABLE carnet_items ADD COLUMN {field} " + ("INTEGER" if field=="forecast" else "TEXT"))
            except Exception:
                if field not in {r[1] for r in con.execute("PRAGMA table_info(carnet_items)")}:
                    raise


def today():
    return T.now().astimezone().date().isoformat()  # date du Mac : après minuit, UTC est encore la veille


def num(v):
    if v in (None, ""):
        return None
    try:
        value = float(str(v).replace(" ", "").replace(" ", "").replace(" ", "").replace("€", "").replace(",", "."))
        return round(value, 2) if math.isfinite(value) else None
    except ValueError:
        return None


def day(v):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", str(v or ""))
    if m:
        return m.group(1)
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(v or ""))
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else None


# ---------------------------------------------------------------- boost

def boost_estimate(price):
    """Coût estimé d'un boost international 7 jours (−10 % inclus), interpolé sur le barème."""
    p = num(price)
    if p is None:
        p = BOOST_BASE
    pts = BOOST_POINTS
    if p <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if p <= x1:
            return round(y0 + (y1 - y0) * (p - x0) / (x1 - x0), 2)
    (x0, y0), (x1, y1) = pts[-2], pts[-1]
    return round(y1 + (y1 - y0) / (x1 - x0) * (p - x1), 2)


def boost_cost(item):
    """Un pass par article vendu ou en ligne ; « aucun » = 0 ; « réel » = montant payé."""
    if item["boost_mode"] == "aucun" or item["status"] == "a_publier":
        return 0.0
    if item["boost_mode"] == "reel" and item["boost_paid"] is not None:
        return float(item["boost_paid"])
    return boost_estimate(item["sale_price"])


def profit(item):
    """Bénéfice d'un article vendu, None si le prix d'achat est inconnu."""
    if item["status"] != "vendu" or item["sale_price"] is None or item["buy_unknown"] or item["buy_price"] is None:
        return None
    return round(item["sale_price"] - item["buy_price"] - (item["fees"] or 0) - boost_cost(item), 2)


# ---------------------------------------------------------------- articles et virements

def items(con):
    ensure(con)
    # Keep the original row for reversals. Manual entries have no order to exclude.
    sql = "SELECT c.* FROM carnet_items c"
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vt_orders'").fetchone():
        sql += """ WHERE NOT EXISTS (
            SELECT 1 FROM vt_orders o WHERE o.id=c.vinted_sale_id AND o.kind='sold'
            AND (o.state='annulee' OR upper(coalesce(o.currency,'EUR'))!='EUR'))
            AND NOT EXISTS (
            SELECT 1 FROM vt_orders o WHERE o.id=c.vinted_buy_id AND o.kind='purchased'
            AND (o.state='annulee' OR upper(coalesce(o.currency,'EUR'))!='EUR'))"""
    return [dict(r) for r in con.execute(sql+" ORDER BY COALESCE(c.sold_at, c.added_at) DESC, c.updated_at DESC")]


def validate_entry(data):
    for field, label in (("buy_price","achat"),("sale_price","vente"),("boost_paid","boost"),("fees","frais")):
        raw = data.get(field)
        if raw in (None, "") or (field=="buy_price" and data.get("buy_unknown")=="1"):
            continue
        value = num(raw)
        if value is None or value < 0:
            raise ValueError(f"Montant invalide ({label}). Indique un montant positif ou nul.")
    for field in ("added_at","sold_at"):
        if data.get(field):
            try:
                date.fromisoformat(data[field])
            except (TypeError, ValueError):
                raise ValueError("Date invalide. Vérifie la date d’entrée et celle de vente.") from None
    if data.get("sale_price") and data.get("added_at") and data.get("sold_at") and data["sold_at"] < data["added_at"]:
        raise ValueError("La vente ne peut pas précéder l’entrée en stock.")


def save_item(con, data, item_id=None):
    """Création ou modification. Un prix de vente renseigné = article vendu."""
    ensure(con)
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("Le nom de l'article est obligatoire.")
    sale = num(data.get("sale_price"))
    unknown = 1 if str(data.get("buy_unknown") or "") in ("1", "on", "true", "True") else 0
    status = data.get("status") or ("vendu" if sale is not None else "a_publier")
    if sale is not None:
        status = "vendu"
    elif status == "vendu":
        status = "en_ligne"
    row = {"name": name[:200], "buy_price": None if unknown else num(data.get("buy_price")), "buy_unknown": unknown,
           "sale_price": sale, "status": status if status in STATUSES else "a_publier",
           "added_at": day(data.get("added_at")) or today(),
           "sold_at": (day(data.get("sold_at")) or today()) if sale is not None else None,
           "fees": num(data.get("fees")) or 0.0,
           "boost_mode": data.get("boost_mode") if data.get("boost_mode") in ("estime", "reel", "aucun") else "estime",
           "boost_paid": num(data.get("boost_paid")), "note": (data.get("note") or "").strip()[:500] or None,
           "updated_at": T.iso(T.now())}
    for field in ("brand", "category"):
        if field in data:
            row[field] = (data.get(field) or "").strip()[:80] or None
    if not item_id and data.get("forecast"):
        raw = str(data["forecast"])
        if raw.isascii() and raw.isdigit() and 0 < int(raw) <= 99999999:
            row["forecast"] = int(raw)
    if item_id:
        sets = ", ".join(f"{k}=?" for k in row)
        con.execute(f"UPDATE carnet_items SET {sets} WHERE id=?", (*row.values(), item_id))
    else:
        item_id = "it_" + uuid.uuid4().hex[:12]
        con.execute(f"INSERT INTO carnet_items (id, {', '.join(row)}) VALUES (?{', ?' * len(row)})", (item_id, *row.values()))
    con.commit()
    return item_id


def delete_item(con, item_id):
    con.execute("DELETE FROM carnet_items WHERE id=?", (item_id,))
    con.commit()


def transfers(con):
    ensure(con)
    return [dict(r) for r in con.execute("SELECT * FROM carnet_transfers ORDER BY date DESC")]


def save_transfer(con, data, tid=None):
    ensure(con)
    amount = num(data.get("amount"))
    if amount is None:
        raise ValueError("Le montant du virement est obligatoire.")
    row = (day(data.get("date")) or today(), amount, (data.get("note") or "").strip()[:300] or None,
           day(data.get("received_at")))
    if tid:
        con.execute("UPDATE carnet_transfers SET date=?, amount=?, note=?, received_at=? WHERE id=?", (*row, tid))
    else:
        con.execute("INSERT INTO carnet_transfers (id, date, amount, note, received_at) VALUES (?,?,?,?,?)",
                    ("vi_" + uuid.uuid4().hex[:12], *row))
    con.commit()


def delete_transfer(con, tid):
    con.execute("DELETE FROM carnet_transfers WHERE id=?", (tid,))
    con.commit()


# ---------------------------------------------------------------- liens avec Vinted (orders.py)

def from_vinted(con):
    """Ventes Vinted finalisées ou en cours → articles vendus (prix d'achat à compléter) ;
    achats Vinted → articles en stock « à publier » avec leur prix d'achat. Sans doublon."""
    ensure(con)
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vt_orders'").fetchone():
        return 0
    rows = con.execute("""SELECT * FROM vt_orders WHERE state != 'annulee'
                          AND upper(coalesce(currency,'EUR'))='EUR' AND kind IN ('sold','purchased')""")
    added = 0
    stamp = T.iso(T.now())
    for o in rows:
        name = (o["title"] or "Article Vinted")[:200]
        d = day(o["date"]) or today()
        brand = (o["brand"] or "").strip()[:80] or None
        field = "vinted_sale_id" if o["kind"] == "sold" else "vinted_buy_id"
        if con.execute(f"SELECT 1 FROM carnet_items WHERE {field}=?", (o["id"],)).fetchone():
            if brand:
                con.execute(f"UPDATE carnet_items SET brand=? WHERE {field}=? AND (brand IS NULL OR brand='')",
                            (brand, o["id"]))
            continue
        if o["kind"] == "sold":
            con.execute("""INSERT INTO carnet_items (id, name, buy_price, buy_unknown, sale_price, status, added_at, sold_at,
                           fees, boost_mode, vinted_sale_id, updated_at, brand) VALUES (?,?,NULL,1,?, 'vendu', ?, ?, 0, 'estime', ?, ?, ?)""",
                        ("it_" + uuid.uuid4().hex[:12], name, o["price"], d, d, o["id"], stamp, brand))
        else:
            con.execute("""INSERT INTO carnet_items (id, name, buy_price, buy_unknown, status, added_at, fees, boost_mode,
                           vinted_buy_id, updated_at, brand) VALUES (?,?,?,?, 'a_publier', ?, 0, 'estime', ?, ?, ?)""",
                        ("it_" + uuid.uuid4().hex[:12], name, o["price"], 0 if o["price"] is not None else 1, d, o["id"], stamp, brand))
        added += 1
    con.commit()
    return added


# ---------------------------------------------------------------- bilan

def month_of(d):
    return str(d or "")[:7] or None


def summary(con, month=None, start=None, end=None):
    """Chiffres d'une période : mois (AAAA-MM) ou dates incluses ; tout si rien."""
    def inside(d):
        if not d:
            return False
        if month:
            return d.startswith(month)
        return (not start or d >= start) and (not end or d <= end)

    its = items(con)
    sold = [i for i in its if i["status"] == "vendu" and inside(i["sold_at"])]
    bought = [i for i in its if inside(i["added_at"])]
    known = [i for i in sold if profit(i) is not None]
    ca = round(sum(i["sale_price"] or 0 for i in sold), 2)
    boosts = round(sum(boost_cost(i) for i in its if (i["status"] == "vendu" and inside(i["sold_at"]))
                       or (i["status"] == "en_ligne" and inside(i["added_at"]))), 2)
    return {
        "ca": ca, "n_ventes": len(sold),
        "achats": round(sum(i["buy_price"] or 0 for i in bought if not i["buy_unknown"]), 2), "n_achats": len(bought),
        "frais": round(sum(i["fees"] or 0 for i in sold), 2), "boosts": boosts,
        "benefice": round(sum(profit(i) for i in known), 2), "ca_connu": round(sum(i["sale_price"] for i in known), 2),
        "inconnus": len(sold) - len(known),
        "panier": round(ca / len(sold), 2) if sold else None,
        "stock": sum(1 for i in its if i["status"] != "vendu"),
        "stock_valeur": round(sum(i["buy_price"] or 0 for i in its if i["status"] != "vendu" and not i["buy_unknown"]), 2),
        "virements": round(sum(t["amount"] for t in transfers(con) if inside(t["date"])), 2),
        "attente": sum(1 for t in transfers(con) if not t["received_at"]),
    }


def months(con, n=12):
    its = items(con)
    keys = sorted({month_of(i["sold_at"]) for i in its if i["status"] == "vendu" and i["sold_at"]})[-n:]
    out = []
    for m in keys:
        s = summary(con, month=m)
        out.append((m, s["ca"], s["benefice"]))
    return out


# ---------------------------------------------------------------- sauvegardes

FIELDS = ["id", "name", "buy_price", "buy_unknown", "sale_price", "status", "added_at", "sold_at", "fees",
          "boost_mode", "boost_paid", "note", "brand", "category"]


def export_json(con):
    return json.dumps({"version": 1, "exported_at": T.iso(T.now()), "items": items(con), "transfers": transfers(con)},
                      ensure_ascii=False, indent=1).encode("utf-8")


def export_csv(con):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Article", "Prix d'achat", "Prix d'achat inconnu", "Prix de vente", "Statut", "Date d'entrée",
                "Date de vente", "Frais", "Boost", "Bénéfice", "Marque", "Catégorie"])
    for i in items(con):
        p = profit(i)
        w.writerow([i["name"], i["buy_price"] if i["buy_price"] is not None else "", "oui" if i["buy_unknown"] else "",
                    i["sale_price"] if i["sale_price"] is not None else "", STATUSES[i["status"]], i["added_at"],
                    i["sold_at"] or "", i["fees"], boost_cost(i), "" if p is None else p, i["brand"], i["category"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")   # BOM : accents corrects dans Excel


def _pick(d, *keys):
    low = {str(k).lower(): v for k, v in d.items()}
    for k in keys:
        if k.lower() in low and low[k.lower()] not in (None, ""):
            return low[k.lower()]
    return None


def _import_row(con, d):
    name = _pick(d, "name", "nom", "article", "titre", "title", "Nom de l'article")
    if not name:
        return False
    buy = _pick(d, "buy_price", "prix_achat", "prixAchat", "purchasePrice", "Prix d'achat", "cost")
    unknown = _pick(d, "buy_unknown", "prix_achat_inconnu", "unknownCost", "costUnknown", "Prix d'achat inconnu")
    sale = _pick(d, "sale_price", "prix_vente", "prixVente", "salePrice", "Prix de vente", "price")
    status = str(_pick(d, "status", "statut") or "").lower()
    status = {"vendu": "vendu", "sold": "vendu", "en ligne": "en_ligne", "en_ligne": "en_ligne", "online": "en_ligne",
              "listed": "en_ligne", "à publier": "a_publier", "a_publier": "a_publier", "draft": "a_publier"}.get(status, "")
    save_item(con, {
        "name": str(name), "buy_price": buy, "forecast":_pick(d,"forecast"),
        "buy_unknown": "1" if str(unknown).lower() in ("1", "true", "oui", "yes") or (buy in (None, "") and sale) else "",
        "sale_price": sale, "status": status or None,
        "added_at": _pick(d, "added_at", "date_entree", "dateEntree", "createdAt", "Date d'entrée", "date"),
        "sold_at": _pick(d, "sold_at", "date_vente", "dateVente", "soldAt", "Date de vente"),
        "fees": _pick(d, "fees", "frais"), "boost_mode": _pick(d, "boost_mode", "boostMode"),
        "boost_paid": _pick(d, "boost_paid", "boostPaid", "boostCost", "boost"), "brand": _pick(d, "brand", "marque"), "category": _pick(d, "category", "catégorie"), "note": _pick(d, "note", "notes")})
    return True


def import_data(con, raw, filename=""):
    """Restaure une sauvegarde (JSON de ce carnet ou de l'ancien Studio Revente) ou un CSV. Ajoute, ne supprime rien."""
    ensure(con)
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    n_items = n_tr = 0
    if filename.lower().endswith(".csv") or not text.lstrip().startswith(("{", "[")):
        sample = text[:2000]
        delim = ";" if sample.count(";") >= sample.count(",") else ","
        for d in csv.DictReader(io.StringIO(text), delimiter=delim):
            n_items += _import_row(con, d)
        return n_items, n_tr
    js = json.loads(text)
    lists = js if isinstance(js, list) else None
    if lists is None:
        lists = _pick(js, "items", "articles", "stock", "products") or []
        for t in _pick(js, "transfers", "virements") or []:
            if isinstance(t, dict) and _pick(t, "amount", "montant") is not None:
                save_transfer(con, {"date": _pick(t, "date"), "amount": _pick(t, "amount", "montant"),
                                    "note": _pick(t, "note"), "received_at": _pick(t, "received_at", "receivedAt", "date_reception")})
                n_tr += 1
    for d in lists:
        if isinstance(d, dict):
            n_items += _import_row(con, d)
    return n_items, n_tr
