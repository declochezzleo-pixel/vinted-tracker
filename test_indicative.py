from datetime import date
import unittest
import tracker
import pilotage
import market_sales


class IndicativeTests(unittest.TestCase):
    def setUp(self):
        self.row=dict(id=50,title="Pull en laine",brand="Exemple",condition="Bon état",
                      size="M",seller_id=99,catalog_id=None)
        self.sales=[dict(self.row,id=i,seller_id=i,price=30+i,sold_at=date.today().isoformat())
                    for i in range(1,9)]
        self.key=market_sales.product_key("Exemple","Pull en laine",None)
        self.report=dict(model="",discount=0,paid=1200,floor=None,max_price=None)

    def estimate(self):
        return pilotage.indicative(self.row,{self.key:self.sales},date.today(),self.report)

    def test_category(self):
        html=r'{\"catalog_id\":\"2553\",\"item_id\":\"112\"},{"item_id":12,"catalog_id":45}'
        self.assertEqual(tracker.page_catalog(html,112),2553)
        self.assertEqual(tracker.page_catalog(html,12),45)
        self.assertIsNone(tracker.page_catalog(html,11))
        self.assertIsNone(tracker.page_catalog(html+',{"item_id":12,"catalog_id":22}',12))

    def test_margin_and_safety(self):
        result=self.estimate()
        self.assertEqual((result["floor"],result["gain"],result["confidence"]),(3200,2000,"Modérée"))
        self.assertIsNone(self.report["max_price"])
        self.assertIsNone(self.report["floor"])

    def test_size_and_sellers(self):
        self.row["size"]="L"
        self.assertEqual(self.estimate()["confidence"],"Faible")
        for sale in self.sales:
            sale["seller_id"]=1
        self.assertIsNone(self.estimate())

    def test_exclusions(self):
        self.sales=self.sales[:5]
        self.sales[0]["condition"]="Neuf"
        self.sales[1]["seller_id"]=99
        self.sales[2]["sold_at"]="2020-01-01"
        self.assertIsNone(self.estimate())

    def test_conflict(self):
        self.row["catalog_id"]=9
        for sale in self.sales:
            sale["catalog_id"]=10
        self.assertIsNone(self.estimate())
