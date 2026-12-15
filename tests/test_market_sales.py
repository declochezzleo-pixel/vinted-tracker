from datetime import timedelta
import unittest

from helpers import T, L, TempEnv
import marche as MK
import market_sales as MS
import pepites as P
import ui_pieces as UI


class Sales(unittest.TestCase):
    def setUp(self):
        env = TempEnv()
        self.addCleanup(env.close)
        self.db = T.db()
        self.addCleanup(self.db.close)
        P.ensure(self.db)
        MK.ensure(self.db)
        self.now = T.iso(T.now())
        self.db.execute("""INSERT INTO pep_brands(key,name,brand_id,status,first_seen)
            VALUES('fulsap','Fulsap',824,'observation',?)""", (self.now,))

    def sale(self, ident, seller, price=95, days=0, title="Veste homme"):
        stamp = T.iso(T.now()-timedelta(days=days))
        self.db.execute("""INSERT INTO pep_items(id,brand_key,seller_id,first_seen,
            status,sold_at,title,price,currency,condition)
            VALUES(?,'fulsap',?,?,'sold',?,?,?,'EUR','Bon état')""",
            (ident,seller,stamp,stamp,title,price))

    def query(self, **kw):
        return L.comparable_sales(self.db, "Nouveau", "Fulsap", "Veste homme", 99, **kw)

    def test_strict_scope(self):
        self.sale(1,11)
        self.sale(2,12,title="Veste femme")
        self.sale(3,13,title="Lot de vestes homme")
        self.sale(4,14,days=31)
        self.sale(5,15,title="Pull homme")
        self.sale(6,16)
        self.sale(7,17)
        self.sale(8,18)
        self.sale(99,19)
        self.db.execute("UPDATE pep_items SET currency='USD' WHERE id=6")
        self.db.execute("UPDATE pep_items SET status='gone' WHERE id=7")
        self.db.execute("UPDATE pep_items SET sold_at=NULL WHERE id=8")
        self.assertEqual([x['id'] for x in self.query()], [1])
        self.assertFalse(self.query(brand_id=42))
        self.assertFalse(self.query(condition="Neuf avec étiquette"))

    def test_one_listing_once_and_cache_rollback(self):
        self.sale(1,11)
        for t in ("Test","Nouveau"):
            self.db.execute("""INSERT INTO items(tracker,id,brand,domain,first_seen,sold_at,status,price,title,seller_id)
                VALUES(?,1,'Fulsap','www.vinted.fr',?,?,'sold',95,'Veste homme',11)""",(t,self.now,self.now))
        self.db.commit()
        self.assertEqual([s["outside"] for s in self.query()], [False])
        self.sale(2,12)
        self.assertEqual(len(self.query()),2)
        self.db.rollback()
        self.assertEqual(len(self.query()),1)

    def test_cross_filter_proof_and_limits(self):
        for i in range(1,6):
            self.sale(i,10+i,price=100+i)
        s = self.query()
        self.assertEqual(MS.support(s),dict(vendors=5,outside=5,diverse=True))
        self.assertTrue(L.valuation({},20,22,"EUR",s)["deal"])
        r, = MS.pieces(self.db, {}, (), (),seller=11)
        self.assertEqual((r["sold"],r["sellers"],r["own"]),(5,5,1))
        self.assertIn("brand_id=824", r["create"])
        self.assertIn("niche_max=",r["create"])
        self.assertIn("niche_catalog=",r["create"])
        self.assertFalse(MS.pieces(self.db,{}, {"fulsap"}, ()))
        self.assertFalse(MS.pieces(self.db,{}, (), (),seller=99))
        page = UI.page([r],{},11,'"><svg>',30,True)
        self.assertIn("Tester un filtre",page)
        self.assertNotIn("<svg>",page)
        self.db.execute("UPDATE pep_items SET seller_id=11 WHERE id<=4")
        self.assertFalse(L.valuation({},20,22,"EUR",self.query())["deal"])
        self.assertIsNone(MS.pieces(self.db,{},(),())[0]["buy"])

    def test_slots_and_small_sample(self):
        self.sale(1,12)
        self.assertFalse(MS.pieces(self.db,{},(),()))
        self.sale(2,13)
        self.assertIsNone(MS.pieces(self.db,{},(),())[0]["buy"])
        self.assertEqual(MK.next_candidate(self.db,{}),(12,"niches"))
        MK.store_profile(self.db,12,{"given_item_count":40},self.now)
        self.assertIsNone(MK.next_candidate(self.db,{"vendeurs_suivis_max":1}))
