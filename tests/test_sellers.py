"""Top Vendeurs, page vendeur, traces vendeur et favoris."""
import unittest
from datetime import timedelta

from helpers import T, TempEnv, add_tracker
import scans as S
import vendeurs as V
from test_scan import Resp


def sale(con, i, seller, price, tracker="f", brand="Carhartt", days_ago=1, cat=1206, domain="www.vinted.fr", login=None,
         pro=None, status="sold"):
    now = T.now()
    con.execute("""INSERT INTO items (id, tracker, domain, title, brand, price, url, photo, photos, first_seen, status, sold_at,
                   seller_id, seller_login, catalog_id, seller_pro) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (i, tracker, domain, f"{brand} {i}", brand, price, f"https://www.vinted.fr/items/{i}", f"https://img/{i}",
                 "[]", T.iso(now - timedelta(days=days_ago + 2)), status,
                 T.iso(now - timedelta(days=days_ago)) if status == "sold" else None, seller, login or f"v{seller}", cat, pro))


class Base(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.con = T.db()
        S.ensure(self.con)
        add_tracker(self.con, "f", "https://www.vinted.fr/catalog?search_text=x")
        add_tracker(self.con, "g", "https://www.vinted.fr/catalog?search_text=y")

    def tearDown(self):
        self.con.close()
        self.env.close()


class Ranking(Base):
    def test_rank_by_estimated_revenue_dedupes_items_across_trackers(self):
        for i in range(3):
            sale(self.con, i, 1, 100)
            sale(self.con, i, 1, 100, tracker="g")              # même annonce vue par un autre filtre : une fois
        for i in range(10, 15):
            sale(self.con, i, 2, 20)
        sale(self.con, 20, 3, 500, status="gone")               # retirée : jamais une vente
        self.con.commit()
        rows, total = V.ranking(self.con, "30")
        self.assertEqual(total, 2)
        self.assertEqual([r["id"] for r in rows], [1, 2])
        self.assertEqual(rows[0]["sales"], 3)
        self.assertEqual(rows[0]["ca"], 300)
        self.assertEqual(rows[0]["gamme"], "premium")
        self.assertEqual(rows[1]["gamme"], "petit")
        self.assertEqual(rows[0]["niche_brand"], "Carhartt")
        by_sales, _ = V.ranking(self.con, "30", sort="ventes")
        self.assertEqual(by_sales[0]["id"], 2)

    def test_filters_period_brand_country_gamme_pro_min(self):
        sale(self.con, 1, 1, 100, days_ago=40)
        sale(self.con, 2, 2, 400, brand="Lemaire", domain="www.vinted.de", pro=1)
        sale(self.con, 3, 3, 50, pro=0)
        sale(self.con, 4, 3, 50, pro=0)
        self.con.commit()
        ids = lambda **kw: {r["id"] for r in V.ranking(self.con, **kw)[0]}
        self.assertEqual(ids(period="30"), {2, 3})
        self.assertEqual(ids(period="90"), {1, 2, 3})
        self.assertEqual(ids(period="30", brands=["lemaire"]), {2})
        self.assertEqual(ids(period="30", countries=["www.vinted.de"]), {2})
        self.assertEqual(ids(period="30", gamme_key="luxe"), {2})
        self.assertEqual(ids(period="30", pro="pro"), {2})
        self.assertEqual(ids(period="30", pro="particulier"), {3})
        self.assertEqual(ids(period="30", min_sales=2), {3})
        self.assertEqual(ids(period="30", categories=["1206"]), {2, 3})
        self.assertEqual(V.gamme(None)[0], None)


class Profile(Base):
    def test_profile_periods_and_metrics(self):
        for i in range(4):
            sale(self.con, i, 7, 100 + i, days_ago=2)
        sale(self.con, 10, 7, 30, brand="Stussy", days_ago=40)
        self.con.commit()
        p = V.profile(self.con, 7, "30")
        self.assertEqual(p["cur"]["sales"], 4)
        self.assertEqual(p["cur"]["ca"], 406)
        self.assertEqual(p["prev"]["sales"], 1)
        self.assertEqual(p["top_brands"][0]["name"], "Carhartt")
        self.assertEqual(p["biggest"]["price"], 103)
        self.assertEqual(p["growth"]["brand"], "Carhartt")
        self.assertEqual(p["login"], "v7")
        self.assertTrue(p["url"].endswith("/member/7"))
        self.assertEqual(len(p["cards"]), 4)


class Traces(Base):
    def test_parse_profile(self):
        self.assertEqual(S.parse_profile("https://www.vinted.de/member/123456-jean"), (123456, "jean", "www.vinted.de"))
        self.assertEqual(S.parse_profile("www.vinted.fr/member/42")[0], 42)
        sale(self.con, 1, 99, 10, login="Marie")
        self.con.commit()
        self.assertEqual(S.parse_profile("@marie", self.con)[0], 99)
        with self.assertRaises(ValueError):
            S.parse_profile("inconnu", self.con)

    def test_trace_collects_wardrobe_detects_changes_and_sales(self):
        name, created = S.create_trace(self.con, 55, "jean")
        self.assertTrue(created)
        self.assertFalse(S.create_trace(self.con, 55)[1], "pas de doublon")
        row = S.get(self.con, name)
        self.assertEqual(row["kind"], "seller")

        def ward(i, price, title=None):
            return {"id": i, "title": title or f"Veste {i}", "brand": "Carhartt", "size": "M", "status": "Très bon état",
                    "price": {"amount": str(price), "currency_code": "EUR"}, "photos": [{"url": f"https://img/{i}"}],
                    "url": f"/items/{i}"}

        class Fake:
            def __init__(self):
                self.items = [ward(3, 50), ward(2, 40, "Pull laine"), ward(1, 30)]
                self.base = "https://www.vinted.fr"
                self.last_status = 200

            def __call__(self, domain, cfg):
                return self

            def wardrobe(self, uid, page=1, per_page=96):
                return Resp(200, self.items if page == 1 else [])

            def page(self, path):
                return Resp(200, text='{"is_closed":true}', url=self.base + path)
        fake = Fake()
        cfg = T.load_config()
        S._clients.clear()
        res = S.collect_trace(self.con, cfg, S.get(self.con, name), fake)
        self.assertEqual(res["new"], 3)
        self.assertEqual(res["events"], 0, "le premier passage n'est pas un changement")
        it = self.con.execute("SELECT * FROM items WHERE tracker=? AND id=3", (name,)).fetchone()
        self.assertEqual((it["brand"], it["seller_id"], it["seller_login"]), ("Carhartt", 55, "jean"))
        # 2e passage : baisse de prix, une annonce disparue, une nouvelle, une republication du pull
        fake.items = [ward(5, 45, "Pull laine"), ward(4, 60), ward(3, 42), ward(1, 30)]
        S.collect_trace(self.con, cfg, S.get(self.con, name), fake)
        kinds = sorted(r[0] for r in self.con.execute("SELECT kind FROM trace_events WHERE tracker=?", (name,)))
        self.assertEqual(kinds, ["baisse", "nouvelle", "nouvelle"])
        self.assertEqual(self.con.execute("SELECT missing FROM items WHERE tracker=? AND id=2", (name,)).fetchone()[0], 1)
        res = S.verify(self.con, cfg, fake)
        self.assertEqual(res["result"], {"sold": 1})
        # 3e passage : le pull revient avec un nouvel identifiant → republication
        fake.items = [ward(6, 45, "Pull laine 2")] + fake.items
        S.collect_trace(self.con, cfg, S.get(self.con, name), fake)
        self.assertIn("republication", [r[0] for r in self.con.execute("SELECT kind FROM trace_events WHERE tracker=?", (name,))])
        card = V.trace_card(self.con, S.get(self.con, name))
        self.assertEqual(card["sold_24"], 1)
        self.assertGreaterEqual(card["changes"], 4)
        S._clients.clear()


class Favorites(Base):
    def test_toggle_folders_move_and_delete(self):
        self.assertTrue(S.fav_toggle(self.con, "vendeur", "7", "v7", {"href": "/opportunities/seller?id=7"}))
        self.assertFalse(S.fav_toggle(self.con, "vendeur", "7", "v7"), "second clic : retiré")
        S.fav_toggle(self.con, "vendeur", "7", "v7")
        S.fav_toggle(self.con, "modele", "scan|carhartt|detroit", "Detroit")
        S.folder_create(self.con, "Vestes")
        fid = self.con.execute("SELECT id FROM favorites WHERE kind='modele'").fetchone()[0]
        S.fav_move(self.con, fid, "Vestes")
        self.assertEqual(S.fav_folders(self.con), ["Vestes"])
        S.folder_rename(self.con, "Vestes", "Workwear")
        self.assertEqual(self.con.execute("SELECT folder FROM favorites WHERE id=?", (fid,)).fetchone()[0], "Workwear")
        S.folder_delete(self.con, "Workwear")
        self.assertEqual(S.fav_folders(self.con), [])
        self.assertEqual(len(S.fav_list(self.con)), 2, "les favoris restent, sans dossier")
        with self.assertRaises(ValueError):
            S.folder_create(self.con, "  ")


if __name__ == "__main__":
    unittest.main()
