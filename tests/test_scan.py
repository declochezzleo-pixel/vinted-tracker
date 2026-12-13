"""Scans de catégorie : tracker kind='scan', file séparée, détection des ventes, statut, niches, filtre pré-rempli."""
import unittest
from datetime import timedelta

from helpers import T, TempEnv, add_tracker
import scans as S
import routes_opportunites as RO
import filtres as F


class Resp:
    def __init__(self, status=200, items=None, text="", url="", headers=None, total_pages=1):
        self.status_code = status
        self._items = items or []
        self.text = text
        self.url = url
        self.headers = headers or {}
        self.total_pages = total_pages

    def json(self):
        return {"items": self._items, "pagination": {"current_page": 1, "total_pages": self.total_pages}}


def vitem(i, brand="Burberry", price=120, title=None, seller=7, business=False):
    return {"id": i, "title": title or f"Trench {brand} modèle {i}", "price": {"amount": str(price), "currency_code": "EUR"},
            "item_box": {"first_line": brand, "second_line": "M · Très bon état"}, "url": f"/items/{i}-x",
            "user": {"id": seller, "login": f"v{seller}", "business": business},
            "photo": {"url": f"https://img/{i}.jpg"}, "photos": [{"url": f"https://img/{i}.jpg"}]}


class FakeVinted:
    """Recherche : `market[catalog]` = annonces en ligne (plus récentes d'abord). Pages : vendues / retirées."""

    def __init__(self, market, sold=(), gone=(), script=None):
        self.market, self.sold, self.gone = market, set(sold), set(gone)
        self.script = list(script or [])
        self.calls, self.pages = [], []
        self.last_status = 200

    def __call__(self, domain, cfg):          # fabrique : une instance par site
        self.base = "https://" + domain
        return self

    def search(self, params):
        self.calls.append(dict(params))
        if self.script:
            code = self.script.pop(0)
            self.last_status = code
            return Resp(code, headers={"Retry-After": "60"})
        cat = params.get("attribute_ids[catalog]", "")
        per = int(params.get("per_page", 96))
        page = int(params.get("page", 1))
        items = self.market.get(cat, [])
        return Resp(200, items[(page - 1) * per: page * per], total_pages=max(1, -(-len(items) // per)))

    def page(self, path):
        i = int(path.rsplit("/", 1)[-1])
        self.pages.append(i)
        self.last_status = 200
        if i in self.gone:
            return Resp(404, url=f"{self.base}{path}")
        return Resp(200, text='{"is_closed":%s}' % ("true" if i in self.sold else "false"), url=f"{self.base}{path}")


CRIT = {"search_text": "", "catalog": ["1834"], "brand": [], "status": [], "price_from": 80.0, "price_to": None,
        "domains": ["www.vinted.fr"], "extra": []}


class Base(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv(scan_pause_s=0, scan_repasse_minutes=0)
        self.con = T.db()
        S.ensure(self.con)
        S._clients.clear()
        S.STATE.update(next_at=0, tick=0)
        self.con.execute("INSERT INTO ref_labels (kind, vid, name) VALUES ('brand', '364', 'Burberry')")
        self.con.commit()
        S._brand_ids["at"] = 0

    def tearDown(self):
        S._clients.clear()
        self.con.close()
        self.env.close()

    def run_engine(self, fake, n=1):
        out = []
        for _ in range(n):
            S.STATE["next_at"] = 0
            out.append(S.run_once(self.con, T.load_config(), factory=fake, force=True))
        return out


class Creation(Base):
    def test_scan_is_a_tracker_of_kind_scan_hidden_from_filters(self):
        add_tracker(self.con, "Mon filtre", "https://www.vinted.fr/catalog?search_text=x")
        name = S.create(self.con, dict(CRIT))
        row = self.con.execute("SELECT * FROM trackers WHERE name=?", (name,)).fetchone()
        self.assertEqual(row["kind"], "scan")
        self.assertEqual(row["live"], 0, "jamais dans le flux direct")
        self.assertIn("catalog[]=1834", row["url"].replace("%5B%5D", "[]"))
        self.assertEqual([r["name"] for r in F.export_all(self.con)["filters"]], ["Mon filtre"])
        self.assertEqual(len(self.con.execute(f"SELECT * FROM trackers WHERE {T.FILTER_SQL}").fetchall()), 1)
        self.assertIn("Trenchs", S.meta(row)["title"])
        self.assertIn("Europe de l'Ouest", S.default_title(self.con, dict(CRIT, domains=list(S.REGIONS["ouest"][1]))))

    def test_filter_collect_ignores_scans(self):
        name = S.create(self.con, dict(CRIT))
        calls = []

        class Boom:
            def __init__(self, *a):
                pass

            def search(self, p):
                calls.append(p)
                raise AssertionError("la collecte des filtres ne doit pas lire un scan")
        T._clients.clear()
        orig = T.Vinted
        T.Vinted = Boom
        try:
            T.collect(self.con, T.load_config())
        finally:
            T.Vinted = orig
            T._clients.clear()
        self.assertEqual(calls, [])
        self.assertTrue(S.get(self.con, name))

    def test_form_criteria_region_and_url(self):
        c = S.criteria_from_form({"region": "ouest", "price_from": "80"}, {"catalog": ["1834"], "status": ["2"]})
        self.assertEqual(c["domains"], S.REGIONS["ouest"][1])
        self.assertEqual(c["price_from"], 80)
        c2 = S.criteria_from_form({"url": "https://www.vinted.de/catalog?catalog[]=1230&price_from=50"}, {})
        self.assertEqual(c2["catalog"], ["1230"])
        self.assertEqual(c2["domains"], ["www.vinted.de"])
        with self.assertRaises(ValueError):
            S.criteria_from_form({"url": "https://example.com"}, {})
        self.assertTrue(S.validate({"catalog": [], "search_text": "", "brand": [], "price_from": None, "price_to": None}))

    def test_slices_one_per_site_and_category(self):
        c = dict(CRIT, catalog=["1834", "1230"], domains=["www.vinted.fr", "www.vinted.de"])
        self.assertEqual(len(S.slices(c)), 4)
        domain, cat, params = S.slice_params(c, "www.vinted.de|1230")
        self.assertEqual((domain, cat), ("www.vinted.de", 1230))
        self.assertEqual(params["attribute_ids[catalog]"], "1230")
        self.assertEqual(params["price_from"], "80")


class Engine(Base):
    def test_collect_detect_sales_and_never_count_removed(self):
        name = S.create(self.con, dict(CRIT))
        market = {"1834": [vitem(i) for i in range(110, 100, -1)]}
        fake = FakeVinted(market)
        res = self.run_engine(fake)[0]
        self.assertEqual(res["action"], "scan")
        self.assertEqual(res["new"], 10)
        row = self.con.execute("SELECT * FROM items WHERE tracker=? AND id=105", (name,)).fetchone()
        self.assertEqual(row["catalog_id"], 1834, "catégorie de la tranche")
        self.assertEqual(row["brand_id"], 364, "marque retrouvée dans le catalogue local")
        self.assertEqual(row["seller_pro"], 0)
        # deux annonces disparaissent : l'une vendue, l'autre retirée
        market["1834"] = [vitem(i) for i in range(110, 100, -1) if i not in (105, 106)]
        fake.sold, fake.gone = {105}, {106}
        S.STATE["tick"] = 0          # tour pair : vérification d'abord… rien à vérifier, donc collecte
        self.run_engine(fake)
        missing = {r[0] for r in self.con.execute("SELECT id FROM items WHERE tracker=? AND missing=1", (name,))}
        self.assertEqual(missing, {105, 106})
        S.STATE["tick"] = 1          # tour suivant pair : vérification
        out = self.run_engine(fake)[0]
        self.assertEqual(out["action"], "verification")
        st = {r["id"]: r["status"] for r in self.con.execute("SELECT id, status FROM items WHERE tracker=?", (name,))}
        self.assertEqual(st[105], "sold")
        self.assertEqual(st[106], "gone")
        rows = S.scan_rows(self.con, name)
        ov = S.overview(self.con, T.load_config(), S.get(self.con, name), rows)
        self.assertEqual(ov["sold"], 1, "une annonce retirée n'est jamais comptée comme vendue")
        self.assertEqual(ov["gone"], 1)

    def test_filter_check_leaves_scan_items_to_their_own_queue(self):
        name = S.create(self.con, dict(CRIT))
        self.con.execute("""INSERT INTO items (id, tracker, domain, first_seen, status, missing) VALUES
                            (1, ?, 'www.vinted.fr', '2026-01-01T00:00:00Z', 'active', 1)""", (name,))
        self.con.commit()
        T._clients.clear()
        T.check(self.con, T.load_config())     # aucune requête : rien à vérifier côté filtres
        self.assertIn("rien à vérifier", " ".join(self.env.logs))

    def test_429_pauses_queue_without_raising(self):
        S.create(self.con, dict(CRIT))
        fake = FakeVinted({"1834": []}, script=[429])
        res = S.run_once(self.con, T.load_config(), factory=fake, force=True)
        self.assertIn("429", res["error"])
        self.assertGreater(S.STATE["next_at"], 0)
        self.assertFalse(S.run_once(self.con, T.load_config(), factory=fake)["ran"], "pause respectée")

    def test_status_reliable_after_days_and_sales(self):
        cfg = T.load_config()
        name = S.create(self.con, dict(CRIT))
        st = S.status(self.con, cfg, S.get(self.con, name), [])
        self.assertFalse(st["reliable"])
        self.assertTrue(st["text"].startswith("Collecte en cours · J+0 · 0 annonces suivies"))
        old = T.iso(T.now() - timedelta(days=6))
        self.con.execute("UPDATE trackers SET created_at=? WHERE name=?", (old, name))
        rows = [{"status": "sold"}] * 30
        self.assertTrue(S.status(self.con, cfg, S.get(self.con, name), rows)["reliable"])
        T.save_config({"scan_fiable_ventes": 50})
        self.assertFalse(S.status(self.con, T.load_config(), S.get(self.con, name), rows)["reliable"])


def fill(con, name, brand, n, sold, price=100, cat=1834, start=1, seller=None, title=None):
    now = T.now()
    for i in range(start, start + n):
        is_sold = i - start < sold
        con.execute("""INSERT INTO items (id, tracker, domain, title, brand, price, url, photo, photos, first_seen, status, sold_at,
                       seller_id, seller_login, catalog_id, size) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (i, name, "www.vinted.fr", title or f"{brand} piece {i}", brand, price, f"https://www.vinted.fr/items/{i}",
                     "p", "[]", T.iso(now - timedelta(days=4)), "sold" if is_sold else "active",
                     T.iso(now - timedelta(days=1)) if is_sold else None, seller or i, f"s{seller or i}", cat, "M"))
    con.commit()


class Analysis(Base):
    def test_niches_score_badges_and_weak_under_5(self):
        name = S.create(self.con, dict(CRIT))
        fill(self.con, name, "Burberry", 30, 20, price=150, start=1)
        fill(self.con, name, "Rare", 4, 4, price=150, start=100)
        fill(self.con, name, "Lent", 30, 2, price=40, start=200)
        row = S.get(self.con, name)
        ns = {n["brand"]: n for n in S.niches(self.con, T.load_config(), row, S.scan_rows(self.con, name))}
        self.assertEqual(ns["Burberry"]["badge"], "bonne")
        self.assertEqual(ns["Burberry"]["brand_id"], 364)
        self.assertEqual(ns["Burberry"]["catalog"], "Trenchs")
        self.assertEqual(ns["Rare"]["badge"], "faible", "moins de 5 produits analysés")
        self.assertEqual(ns["Lent"]["badge"], "faible")
        self.assertGreater(ns["Burberry"]["score"], ns["Lent"]["score"])
        self.assertAlmostEqual(ns["Burberry"]["rate"], 20 / 30)

    def test_reposts_counted_once_unless_included(self):
        name = S.create(self.con, dict(CRIT))
        now = T.now()
        for i, (seen, status, last) in enumerate((("10", "gone", "11"), ("12", "gone", "13"), ("14", "active", "15")), 1):
            self.con.execute("""INSERT INTO items (id, tracker, domain, title, brand, price, first_seen, last_seen, status, seller_id)
                                VALUES (?,?,?,?,?,?,?,?,?,9)""",
                             (i, name, "www.vinted.fr", f"Trench Burberry taille {36 + i}", "Burberry", 100,
                              T.iso(now - timedelta(days=30 - int(seen))), T.iso(now - timedelta(days=30 - int(last))), status))
        # deux annonces identiques en ligne en même temps (deux tailles) : ce n'est pas une republication
        fill(self.con, name, "Burberry", 2, 0, seller=11, title="Trench Burberry", start=50)
        self.con.commit()
        self.assertEqual(sorted(r["id"] for r in S.scan_rows(self.con, name)), [1, 50, 51])
        self.assertEqual(len(S.scan_rows(self.con, name, include_reposts=True)), 5)

    def test_buy_price_after_fees(self):
        cfg = {"frais_protection_pct": 5, "frais_protection_fixe": 0.7}
        self.assertEqual(S.buy_price(100, 2, cfg), 46)       # (50 − 0,7) / 1,05 = 46,95 → 46
        self.assertIsNone(S.buy_price(None, 2, cfg))
        self.assertAlmostEqual(S.margin(100, 46, cfg), 100 - (46 * 1.05 + 0.7))

    def test_filter_seed_from_scan_niche(self):
        c = dict(CRIT, status=["2"], domains=["www.vinted.de"])
        name = S.create(self.con, c, title="Trenchs ≥ 80 €")
        seed = RO.filter_seed(self.con, T.load_config(), {"from_scan": name, "niche_brand": "Burberry",
                                                           "brand_id": "364", "niche_catalog": "1834"})
        cr = seed["criteria"]
        self.assertEqual(cr["brand"], ["364"])
        self.assertEqual(cr["catalog"], ["1834"])
        self.assertEqual(cr["status"], ["2"])
        self.assertEqual(cr["price_from"], 80)
        self.assertEqual(cr["domain"], "www.vinted.de")
        self.assertEqual(seed["folder"], "Trenchs ≥ 80 €")
        m = RO.filter_seed(self.con, T.load_config(), {"from_scan": name, "niche_brand": "Burberry", "kw": "kensington",
                                                        "niche_max": "46"})
        self.assertEqual(m["criteria"]["search_text"], "kensington")
        self.assertEqual(m["criteria"]["price_to"], 46)

    def test_activity_levels(self):
        add_tracker(self.con, "f", "https://www.vinted.fr/catalog?search_text=x")
        now = T.now()
        for i in range(70):
            self.con.execute("INSERT INTO items (id, tracker, domain, title, brand, price, first_seen) VALUES (?,?,?,?,?,?,?)",
                             (i, "f", "www.vinted.fr", "veste", "Burberry" if i < 5 else "Autre", 50, T.iso(now - timedelta(hours=i))))
        self.con.commit()
        a = RO.activity(self.con, {"brand": ["364"], "catalog": [], "search_text": "", "price_from": None, "price_to": None})
        self.assertEqual(a["n7"], 5)
        self.assertEqual(a["level"], "strict")
        b = RO.activity(self.con, {"brand": [], "catalog": [], "search_text": "veste", "price_from": None, "price_to": None})
        self.assertEqual(b["n7"], 70)
        self.assertEqual(b["level"], "ok")
        self.assertIsNone(RO.activity(self.con, {"brand": [], "catalog": [], "search_text": "", "price_from": None,
                                                 "price_to": None})["n7"])

    def test_delete_scan_removes_items_and_favorites(self):
        name = S.create(self.con, dict(CRIT))
        fill(self.con, name, "Burberry", 3, 1)
        S.fav_toggle(self.con, "scan", name, "x")
        S.fav_toggle(self.con, "niche", f"{name}|burberry|1834", "x")
        self.assertTrue(S.delete(self.con, name))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM items WHERE tracker=?", (name,)).fetchone()[0], 0)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM favorites").fetchone()[0], 0)

    def test_export_csv(self):
        name = S.create(self.con, dict(CRIT))
        fill(self.con, name, "Burberry", 3, 1)
        data = S.export_scan(self.con, name).decode("utf-8")
        self.assertIn("Prix estimé", data)
        self.assertIn("vendue", data)
        self.assertEqual(len(data.strip().splitlines()), 4)


if __name__ == "__main__":
    unittest.main()
