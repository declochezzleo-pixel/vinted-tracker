import datetime as dt
import sqlite3
import unittest
from unittest.mock import patch

import tracker as T
import carnet as C
import ui_dashboard as UI
import ui_filtres as UF
import niches as N
import server as S


class TestInsights(unittest.TestCase):
    def setUp(self):
        with patch.object(T, "DB_PATH", ":memory:"):
            self.db = T.db()
        self.addCleanup(self.db.close)
        C.ensure(self.db)

    def test_budget(self):
        item = {"price":50,"currency":"EUR"}
        sales = [{"price":p} for p in (90,100,110,120,130)]
        self.assertEqual(S.market_advice({},item,sales[:2]),{})
        a = S.market_advice({"niche_livraison_eur":5},item,sales)
        self.assertEqual(a["gain"],51.8)
        self.assertEqual(a["downside"],41.8)
        self.assertEqual(a["cap"],42)
        self.assertEqual(S.market_advice({},dict(item,currency="GBP"),sales),{})

    def test_dashboard(self):
        today = dt.date(2026,12,15)
        for i in range(3):
            C.save_item(self.db,dict(name="Veste",brand="<Test>",category="Mode",added_at="2026-12-01",
                                     sold_at="2026-12-11",buy_price=50,sale_price=100,boost_mode="aucun"))
        page = UI._performance(C.items(self.db),None,None,today)
        for expected in ("310 €","100,0%","10,0 j","&lt;Test&gt;","Mode"):
            self.assertIn(expected,page)
        self.assertIn('3 ventes bénéficiaires',page)
        self.db.execute("UPDATE carnet_items SET buy_unknown=1")
        self.assertNotIn("310 €",UI._performance(C.items(self.db),None,None,today))
        backup=C.export_json(self.db)
        self.db.execute("DELETE FROM carnet_items")
        C.import_data(self.db,backup)
        self.assertEqual(C.items(self.db)[0]["category"],"Mode")

    def test_signals(self):
        now=T.now()
        rows=[dict(start=now-dt.timedelta(days=d),covered=True,hours=6 if i<n else None,
                   size="M",price=60) for d,n in ((4,6),(12,3)) for i in range(10)]
        self.assertEqual(N.signals(rows,rows[:3],now)["trend"],30)
        self.assertIsNone(N.signals(rows[:15],[],now)["trend"])
        self.assertEqual(N.signals(rows,rows[:3],now)["dimensions"][0][1],"M")

    def test_filter_hints(self):
        first=dict(name="A",url="https://www.vinted.fr/catalog?a=1&b=2",week_old=True,active=True,live=True,fallen={"total":0})
        second=dict(first,name="B",url="https://www.vinted.fr/catalog?b=2&a=1&page=2")
        hint=UF.filter_hints([first,second])
        self.assertIn("mêmes critères",hint)
        self.assertIn("aucune nouveauté",hint)

    def test_repost(self):
        now=T.now()
        self.assertIsNone(T.publication_epoch({}))
        self.assertEqual(T.publication_epoch({"created_at_ts":1700000000000}),1700000000)
        for i in (1,2):
            data=T.parse_item(dict(id=i,title="Veste",price=50,currency="EUR",color="Bleu",created_at_ts=1700000000),"https://www.vinted.fr")
            data.update(seller_id=4,size="M")
            T.insert_item(self.db,"test","fr",data,T.iso(now-dt.timedelta(days=3-i)))
        self.db.execute("UPDATE items SET status='gone' WHERE id=1")
        rows=self.db.execute("SELECT * FROM items WHERE id=2").fetchall()
        self.assertEqual(rows[0]["shade"],"Bleu")
        self.assertEqual(S.repost_ids(self.db,rows),{2})
        self.db.execute("UPDATE items SET size='L' WHERE id=1")
        self.assertFalse(S.repost_ids(self.db,rows))
