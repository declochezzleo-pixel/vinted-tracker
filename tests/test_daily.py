import datetime as dt
import unittest
import daily

DAY = dt.date(2026,12,15)
SALE = dict(name="Test", brand="Veste", status="vendu", sold_at="2026-12-10", added_at="2026-12-01",
            buy_price=20, sale_price=30, buy_unknown=0, boost_mode="aucun",fees=0)
OFFER = dict(id=45, seen=99999, price=40, n=7, status="active", deal=True, brand="Veste",
             title="A < B", advice=dict(quality="intermédiaire",downside=30,cap=40))


class DailyTest(unittest.TestCase):
    def test_empty(self):
        self.assertIn("Démarrer mon carnet",daily.personal([], DAY))
        self.assertIn("Aucune annonce",daily.deals([], 100000))
        self.assertIn("Aucune niche",daily.rising([]))

    def test_partial(self):
        page=daily.personal([SALE,dict(SALE,buy_unknown=1,name="<b>"),dict(SALE,sold_at="2026-11-28")],DAY)
        for label in ("Bénéfice partiel","10,00 €","60,00 €","&lt;b&gt;","vue=incompletes"):
            self.assertIn(label,page)
        self.assertNotIn(">20,00 €<",page)

    def test_inventory(self):
        items=[dict(SALE,status="en_ligne",name="A",added_at="2026-11-15"),
               dict(SALE,status="a_publier",name="B",added_at="2026-11-10",buy_unknown=1)]
        page=daily.personal(items,DAY)
        for label in ("A · achat 20,00 €","30 j en stock","B · achat à renseigner","Revoir le prix (1)","Publier (1)"):
            self.assertIn(label,page)

    def test_exclusions(self):
        for changes in (dict(repeat=True),dict(deal=False),dict(n=4),dict(seen=1000),dict(status="sold"),
                        dict(advice=dict(quality="limité",cap=40,downside=20))):
            self.assertIn("Aucune annonce",daily.deals([dict(OFFER,**changes)],100000))

    def test_order_and_links(self):
        preferred=daily.profitable([SALE]*3,DAY)
        self.assertEqual(preferred,{"veste"})
        self.assertFalse(daily.profitable([SALE]*2,DAY))
        rows=[dict(OFFER,id=3,title="Négociation",price=60),dict(OFFER,id=4,title="Autre",brand="X"),
              dict(OFFER,url="https://invalid.example/items/45")]
        output=daily.deals(rows,100000,preferred)
        self.assertLess(output.index("A &lt; B"),output.index("Autre"))
        self.assertLess(output.index("Autre"),output.index("Négociation"))
        self.assertNotIn("invalid.example",output)
        self.assertIn("https://www.vinted.fr/items/45",output)

    def test_trends(self):
        row=dict(brand_key="a",brand="A&B",type="Veste",name="A&B",stage="confirmed",rate=.42,
                 mature=50,score=.3,buy=45,signals={"trend":12})
        output=daily.rising([row,dict(row,signals={"trend":15}),dict(row,stage="early",signals={"trend":20})])
        self.assertIn("A%26B",output)
        self.assertIn("+15 points",output)
        self.assertEqual(output.count("<a "),1)
