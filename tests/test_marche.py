"""Mesure du marché : rythme réel des vendeurs (compteur de ventes) et vitesse de vente des catégories."""
import json
import unittest
from datetime import timedelta

from helpers import T, TempEnv, add_tracker
import marche as MK


class Resp:
    def __init__(self, status=200, data=None, text=""):
        self.status_code, self._data, self.text, self.headers = status, data, text, {}
        self.url = "https://www.vinted.fr/items/1"

    def json(self):
        return self._data


class FakeVinted:
    """Faux Vinted : profils avec compteur de ventes, dressings et pages d'annonce."""

    def __init__(self, domain="www.vinted.fr", cfg=None):
        self.base = "https://www.vinted.fr"
        self.inline_retry = True
        self.last_status = 200
        self.given = {}
        self.sold = set()
        self.calls = []

    def user(self, sid):
        self.calls.append(("user", sid))
        return Resp(200, {"user": {"login": f"v{sid}", "given_item_count": self.given.get(sid, 10), "item_count": 40,
                                   "business": False, "feedback_count": 12, "feedback_reputation": 1.0,
                                   "country_iso_code": "FR", "email": "jamais@stocke.fr"}})

    def wardrobe(self, sid, page=1, per_page=96):
        self.calls.append(("wardrobe", sid))
        items = [{"title": "Veste en cuir Schott", "brand": "Schott", "price": {"amount": "180.0"},
                  "photo": {"url": "https://img/a"}, "url": "https://www.vinted.fr/items/9"},
                 {"title": "Pull laine", "brand": "Barbour", "price": {"amount": "60.0"}}]
        return Resp(200, {"items": items})

    def page(self, path):
        self.calls.append(("page", path))
        item = int(path.rsplit("/", 1)[1])
        closed = "true" if item in self.sold else "false"
        return Resp(200, text=f'"is_closed":{closed}')


def explo(con, i, title, price=60, hours=60, seller=None, brand="Marque"):
    con.execute("""INSERT INTO items (id, tracker, domain, title, brand, price, currency, url, first_seen, status, seller_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (i, MK.EXPLORATION, "www.vinted.fr", title, brand, price, "EUR", f"https://www.vinted.fr/items/{i}",
                 T.iso(T.now() - timedelta(hours=hours)), "active", seller))


class Base(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.con = T.db()
        MK.ensure(self.con)
        MK.STATE.update(next_at=0, tick=0, wrr={})
        MK._clients.clear()
        self.v = FakeVinted()
        self.factory = lambda *a: self.v

    def tearDown(self):
        MK._clients.clear()
        self.con.close()
        self.env.close()


class Sellers(Base):
    def test_discovery_uses_profile_counts_and_unifies_families(self):
        for sid, brand in enumerate(("Ralph Lauren", "Polo Ralph Lauren", "RRL", "LAUREN Ralph Lauren", "Alden"), 1):
            MK.store_profile(self.con, sid, {"given_item_count": 1000-sid, "item_count": 5}, T.iso(T.now()))
            self.con.execute("UPDATE mk_sellers SET mix=? WHERE id=?", (json.dumps({"brands":[[brand,1]]}), sid))
        rows, n = MK.seller_ranking(self.con, {}, discover=True)
        self.assertEqual([r["id"] for r in rows], [1, 2, 3, 5])
        self.assertIsNone(rows[0]["rate"])
        self.assertIsNone(rows[0]["ca"])
        self.assertEqual(MK.seller_ranking(self.con, {}, brand="Ralph Lauren", discover=True)[1], 4)
        self.assertEqual(MK.seller_ranking(self.con, {})[1], 0)

    def test_market_sample_precedes_personal_sales(self):
        stamp = T.iso(T.now())
        self.con.execute("INSERT INTO mk_sample(item_id,first_seen,seller_id,st48) VALUES (10,?,23,'sold')", (stamp,))
        self.con.execute("""INSERT INTO items(id,tracker,domain,first_seen,seller_id,status,sold_at)
                          VALUES (1,'pull RL','www.vinted.fr',?,1,'sold',?)""", (stamp, stamp))
        self.assertEqual(MK.next_candidate(self.con, {}), (23, "echantillon"))

    def test_rate_comes_from_the_sales_counter_between_two_readings(self):
        two_days = T.iso(T.now() - timedelta(days=2))
        MK.store_profile(self.con, 7, {"login": "v7", "given_item_count": 100, "item_count": 30}, two_days, "ventes")
        MK.store_profile(self.con, 7, {"login": "v7", "given_item_count": 110, "item_count": 28}, T.iso(T.now()))
        row = self.con.execute("SELECT * FROM mk_sellers WHERE id=7").fetchone()
        self.assertAlmostEqual(row["rate"], 5, places=1)
        self.assertEqual(row["snaps"], 2)
        # une seule lecture : pas de rythme
        MK.store_profile(self.con, 8, {"login": "v8", "given_item_count": 5}, T.iso(T.now()))
        self.assertIsNone(self.con.execute("SELECT rate FROM mk_sellers WHERE id=8").fetchone()[0])

    def test_no_contact_details_are_stored(self):
        MK.fetch_profile(self.con, {}, self.v, 3)
        dump = json.dumps([dict(r) for r in self.con.execute("SELECT * FROM mk_sellers")])
        self.assertNotIn("jamais@stocke.fr", dump)

    def test_candidates_start_with_sellers_whose_sales_were_seen(self):
        add_tracker(self.con, "f", "https://www.vinted.fr/catalog?search_text=x")
        self.con.execute("""INSERT INTO items (id, tracker, domain, title, price, first_seen, status, sold_at, seller_id)
                            VALUES (1,'f','www.vinted.fr','Pull',50,?, 'sold', ?, 42)""",
                         (T.iso(T.now() - timedelta(days=2)), T.iso(T.now())))
        self.con.commit()
        self.assertEqual(MK.next_candidate(self.con, {}), (42, "ventes"))
        MK.fetch_profile(self.con, {}, self.v, 42, "ventes")
        self.assertNotEqual((MK.next_candidate(self.con, {}) or (None,))[0], 42)

    def test_ranking_orders_by_rate_and_reads_what_fast_sellers_sell(self):
        old = T.iso(T.now() - timedelta(days=1))
        for sid, a, b in ((1, 10, 12), (2, 10, 40), (3, 10, 10)):
            MK.store_profile(self.con, sid, {"login": f"v{sid}", "given_item_count": a}, old)
            MK.store_profile(self.con, sid, {"login": f"v{sid}", "given_item_count": b}, T.iso(T.now()))
        self.con.commit()
        row = MK.next_wardrobe(self.con, {})
        self.assertEqual(row["id"], 2)                    # le plus rapide d'abord
        MK.read_wardrobe(self.con, {}, self.v, row)
        rows, total = MK.seller_ranking(self.con, {})
        self.assertEqual([r["id"] for r in rows], [2, 1, 3])
        self.assertIn("veste en cuir", rows[0]["kinds"])
        self.assertIn("Schott", rows[0]["brands"])
        self.assertEqual(rows[0]["price"], 120)
        self.assertEqual([r["id"] for r in MK.seller_ranking(self.con, {}, kind="veste")[0]], [2])

    def test_slow_sellers_stop_being_refreshed(self):
        old = T.iso(T.now() - timedelta(days=2))
        MK.store_profile(self.con, 5, {"given_item_count": 10}, old)
        MK.store_profile(self.con, 5, {"given_item_count": 10}, T.iso(T.now() - timedelta(days=1)))
        self.con.commit()
        self.assertIsNone(MK.next_refresh(self.con, {}))


class Categories(Base):
    def test_sample_is_checked_at_48h_and_feeds_category_speed(self):
        for i in range(1, 31):
            explo(self.con, i, f"Pull laine {i}", seller=100 + i)
        explo(self.con, 99, "Article sans type")
        explo(self.con, 98, "Pull trop récent", hours=10)
        self.con.commit()
        self.v.sold = set(range(1, 11))
        for _ in range(40):
            MK.STATE["tick"] = 1
            nxt = MK.next_sample(self.con, {})
            if not nxt:
                break
            MK.check_sample(self.con, {}, self.v, *nxt)
        n = self.con.execute("SELECT COUNT(*) FROM mk_sample").fetchone()[0]
        self.assertEqual(n, 30)                           # ni l'annonce sans type ni la trop récente
        self.assertEqual(self.con.execute("SELECT status FROM items WHERE id=1").fetchone()[0], "sold")
        rows = MK.categories(self.con, {}, min_sample=25)
        pull = next(r for r in rows if r["kind"] == "pull")
        self.assertEqual((pull["sample"], pull["sold48"]), (30, 10))
        self.assertAlmostEqual(pull["rate"], 1 / 3)
        self.assertEqual(pull["sales"], 10)
        self.assertLess(pull["score"], pull["rate"])

    def test_small_samples_rank_below_big_ones(self):
        rows = [{"kind": "a", "score": MK.wilson(15, 25), "sales": 3, "price": 10, "asked": 10},
                {"kind": "b", "score": MK.wilson(60, 100), "sales": 60, "price": 10, "asked": 10}]
        self.assertEqual(MK.sort_categories(rows)[0]["kind"], "b")


class Queue(Base):
    def test_run_once_alternates_actions_and_pauses_on_429(self):
        explo(self.con, 1, "Veste en cuir", seller=9)
        self.con.commit()
        seen = set()
        for _ in range(6):
            res = MK.run_once(self.con, {"marche_pause_s": 0}, factory=self.factory, force=True)
            seen.add(res.get("action"))
        self.assertIn("echantillon", seen)
        self.assertIn("vendeur", seen)
        self.v.page = lambda path: Resp(429)
        self.v.last_status = 429
        self.con.execute("DELETE FROM mk_sample")
        self.con.commit()
        MK.STATE["wrr"] = {"echantillon": 1000}
        res = MK.run_once(self.con, {"marche_pause_s": 0}, factory=self.factory, force=True)
        self.assertIn("429", res.get("error", ""))
        MK.STATE.update(next_at=0, last_error=None)
        self.assertEqual(MK.run_once(self.con, {}, factory=self.factory)["reason"], "pause")
        self.assertIn("429", MK.STATE["last_error"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM mk_sample").fetchone()[0], 0)


class Pages(Base):
    def test_pages_render_with_data(self):
        import ui_marche as UM
        old = T.iso(T.now() - timedelta(days=1))
        MK.store_profile(self.con, 1, {"login": "rapide", "given_item_count": 10}, old)
        MK.store_profile(self.con, 1, {"login": "rapide", "given_item_count": 20}, T.iso(T.now()))
        html = UM.page_sellers(self.con, {}, *MK.seller_ranking(self.con, {}), {}, MK.seller_counts(self.con, {}))
        self.assertIn("rapide", html)
        self.assertIn("10,0", html)
        for i in range(1, 31):
            explo(self.con, i, f"Jean droit {i}")
        self.con.commit()
        rows = MK.categories(self.con, {})
        html = UM.page_categories(self.con, {}, rows, {}, MK.sample_counts(self.con), 14)
        self.assertIn("Catégories", html)


if __name__ == "__main__":
    unittest.main()


class Regressions(unittest.TestCase):
    def test_pep_meta_numbers_come_back_as_numbers(self):
        """pep_meta.value est en TEXT : « now - _meta('market_sync') » plantait à chaque tour."""
        import pepites as P
        env = TempEnv()
        con = T.db()
        try:
            P.ensure(con)
            con.execute("INSERT OR REPLACE INTO pep_meta VALUES('market_sync', ?)", (1797287341,))
            self.assertEqual(P._meta(con, "market_sync"), 1797287341)
            self.assertGreater(1797290000.5 - P._meta(con, "market_sync"), 0)
            self.assertEqual(P._meta(con, "absent"), 0)
        finally:
            con.close()
            env.close()
