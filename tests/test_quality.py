import unittest

from helpers import T, L, TempEnv, add_tracker, item
import carnet as C
import orders as O


class Quality(unittest.TestCase):
    def setUp(self):
        env = TempEnv()
        self.addCleanup(env.close)
        self.db = T.db()
        self.addCleanup(self.db.close)
        add_tracker(self.db,"test","https://www.vinted.fr/catalog?search_text=barbour")

    def test_title_category_conflict(self):
        for title, category in (("Veste Ralph Lauren",1813),("Pull",2052),("Veste pull",None),
                                ("Sweater",1206),("Veste cuir",1811)):
            kind, warning = L.classify(title,"Exemple",category)
            self.assertIsNone(kind)
            self.assertTrue(warning)
        self.assertEqual(L.classify("Veste en jean","Exemple",1224),("veste en jean",""))
        self.assertEqual(L.classify("Col rond","Exemple",1813),("pull",""))
        self.assertEqual(L.classify("Pull","Exemple",None),("pull",""))

    def test_models_and_bad_history(self):
        for i, (name,category) in enumerate([("Bedale",2052)]*3 + [("Ashby",2052),("Bedale",1813)],1):
            d = T.parse_item(item(i,10*i,"Barbour","Veste "+name),"https://www.vinted.fr")
            d["catalog_id"] = category
            T.insert_item(self.db,"test","www.vinted.fr",d,T.iso(T.now()))
        self.db.execute("UPDATE items SET status='sold'")
        self.db.commit()
        def estimate(name,category):
            return L.appraise(self.db,{},"test","Barbour",10,11,"Veste "+name,catalog_id=category)
        self.assertEqual(estimate("Bedale",2052)[:2],(20,3))
        self.assertEqual(estimate("Ashby",2052)[:2],(None,1))
        self.assertEqual(estimate("Bedale",1813)[:2],(None,0))

    def test_costs_and_threshold(self):
        cfg={"niche_livraison_eur":5,"alerte_marge_min_eur":15,"alerte_marge_min_pct":0}
        sales=[{"price":70}]*5
        a=L.valuation(cfg,50,None,"EUR",sales)
        self.assertEqual((a["paid"],a["gain"],a["deal"]),(58.2,11.8,False))
        self.assertEqual(L.appraise(self.db,cfg,"test","A",50,None,sales=sales)[3:],(11.8,False))
        self.assertEqual(L.valuation(cfg,50,53,"EUR",sales)["paid"],58)
        self.assertIsNone(L.valuation(cfg,50,None,"GBP",sales))
        self.assertIsNone(L.valuation(cfg,50,None,"EUR",sales[:2]+[{"price":float("inf")}]))

    def test_cancelled_sale_preserves_edits(self):
        order=dict(id="1",kind="sold",title="Veste",brand="Barbour",photo=None,url=None,
                   price=75,currency="EUR",status="",state="finalisee",date="2026-12-01")
        O.save(self.db,[order,dict(order,id="2",currency="GBP")])
        self.assertEqual(C.from_vinted(self.db),1)
        row=C.items(self.db)[0]
        self.assertEqual(row["brand"],"Barbour")
        C.save_item(self.db,dict(row,brand="Ma marque",buy_unknown=0,buy_price=20),row["id"])
        O.save(self.db,[dict(order,state="annulee")])
        self.assertEqual(C.summary(self.db)["ca"],0)
        O.save(self.db,[order])
        C.from_vinted(self.db)
        self.assertEqual(C.items(self.db)[0]["brand"],"Ma marque")
        self.assertEqual(C.summary(self.db)["ca"],75)

    def test_invalid_entry(self):
        for value in ("NaN","-10","inf","invalide"):
            with self.assertRaises(ValueError):
                C.validate_entry({"buy_price":value})
        with self.assertRaises(ValueError):
            C.validate_entry(dict(sale_price="40",sold_at="2026-01-01",added_at="2026-03-01"))
        C.validate_entry({"buy_price":"0","sale_price":"1 250,50"})

    def test_nested_catalog_and_brand(self):
        raw = dict(id=29, title="Veste", catalog={"id":1813}, brand={"title":"Test"})
        parsed = T.parse_item(raw,"https://www.vinted.fr")
        self.assertEqual(parsed["catalog_id"],1813)
        self.assertEqual(O.parse([raw],"sold")[0]["brand"],"Test")
