"""Présélection locale sur le catalogue exploré, indépendante des filtres d'achat."""
from datetime import timedelta

import tracker as T

INTERVAL = 180
SCHEMA = """
CREATE TABLE IF NOT EXISTS mk_pool (
    seller_id INTEGER PRIMARY KEY, priority INTEGER NOT NULL, listings INTEGER NOT NULL,
    days INTEGER NOT NULL, sales INTEGER NOT NULL, latest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mk_coverage (
    id INTEGER PRIMARY KEY, updated TEXT, listings INTEGER, sellers INTEGER, selling INTEGER
);
"""


def refresh(con, stop=None):
    """Un passage par annonce publique. Seule la liste courte est persistée.

    Le calcul se fait en table temporaire sur la connexion du fil de fond pour
    laisser les autres lecteurs et les écritures du flux direct avancer.
    """
    now = T.now()
    since = T.iso(now - timedelta(days=14))
    con.executescript(SCHEMA)
    con.execute("DROP TABLE IF EXISTS temp.pool_activity")
    # Une annonce par (id, tracker). La détection d'une vente peut être propagée
    # à tous les trackers : exclure les recoupements sauf contrôle indépendant.
    con.execute("""CREATE TEMP TABLE pool_activity AS
        SELECT i.seller_id AS sid, count(*) AS n, count(DISTINCT substr(i.first_seen,1,10)) AS days,
               max(i.first_seen) AS latest,
               sum(CASE WHEN i.status='sold' AND i.sold_at BETWEEN ? AND ?
                   AND (EXISTS (SELECT 1 FROM mk_sample s WHERE s.item_id=i.id
                                AND (s.st48='sold' OR s.st7='sold'))
                        OR NOT EXISTS (SELECT 1 FROM items p WHERE p.id=i.id AND p.tracker!=i.tracker))
                   THEN 1 ELSE 0 END) AS sales
        FROM items i NOT INDEXED WHERE i.tracker='__exploration__' AND i.seller_id>0
        AND i.first_seen BETWEEN ? AND ? GROUP BY i.seller_id""",
        (since, T.iso(now), since, T.iso(now)))
    n, sellers, selling = con.execute(
        "SELECT coalesce(sum(n),0),count(*),coalesce(sum(sales>0),0) FROM pool_activity").fetchone()
    # Alterner vendeurs avec vente observée et dressings régulièrement alimentés.
    # Les publications seules ne donnent jamais un taux de vente.
    picks = {}
    for offset, (condition, order) in enumerate((
            ("sales>0", "sales DESC, days DESC, latest DESC"),
            ("days>=2 AND n>=4", "days DESC, n DESC, latest DESC"))):
        rows = con.execute(f"""SELECT sid,n,days,sales,latest FROM pool_activity a
            WHERE {condition} AND NOT EXISTS (SELECT 1 FROM mk_sellers m WHERE m.id=a.sid)
            ORDER BY {order},sid LIMIT 1000""")
        for i, row in enumerate(rows):
            picks.setdefault(row[0], (row[0], 2*i+offset, *row[1:]))
    con.execute("DROP TABLE temp.pool_activity")
    if stop and stop.is_set():
        return
    with con:
        con.execute("DELETE FROM mk_pool")
        con.executemany("INSERT INTO mk_pool VALUES (?,?,?,?,?,?)", picks.values())
        con.execute("INSERT OR REPLACE INTO mk_coverage VALUES (1,?,?,?,?)",
                    (T.iso(T.now()), n, sellers, selling))
    return sellers


def coverage(con):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='mk_coverage'").fetchone():
        return None
    row = con.execute("SELECT * FROM mk_coverage WHERE id=1").fetchone()
    return dict(row) if row else None


def candidate(con):
    state = coverage(con)
    if not state or state["updated"] < T.iso(T.now() - timedelta(minutes=15)):
        return None
    row = con.execute("""SELECT seller_id FROM mk_pool p WHERE NOT EXISTS
                         (SELECT 1 FROM mk_sellers m WHERE m.id=p.seller_id)
                         ORDER BY priority LIMIT 1""").fetchone()
    return (row[0], "catalogue") if row else None


def worker(stop, log):
    import marche
    first = True
    while not stop.is_set():
        try:
            con = T.db()
            try:
                marche.ensure(con)
                con.set_progress_handler(lambda: int(stop.is_set()), 50000)
                n = refresh(con, stop)
                if first and n is not None:
                    log(f"Marché · {n} vendeurs repérés dans l’exploration sur 14 jours")
                    first = False
            finally:
                con.close()
        except Exception as exc:
            if not stop.is_set():
                log(f"Analyse locale des vendeurs : {exc}")
        stop.wait(INTERVAL)


def shortlist(con, limit=100):
    if not coverage(con):
        return []
    return con.execute("""SELECT p.*, (SELECT i.seller_login FROM items i
            WHERE i.seller_id=p.seller_id AND i.tracker='__exploration__' AND i.seller_login IS NOT NULL
            LIMIT 1) AS login FROM mk_pool p
        WHERE NOT EXISTS (SELECT 1 FROM mk_sellers m WHERE m.id=p.seller_id)
        ORDER BY p.priority LIMIT ?""", (limit,)).fetchall()
