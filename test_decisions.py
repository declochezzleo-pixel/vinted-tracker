import sqlite3
import unittest
from datetime import date, timedelta
from unittest.mock import patch
from types import SimpleNamespace
import centre
import copilot
from purchase import analysis, db, protection


class Decisions(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.addCleanup(self.con.close)
        db.migrate_purchase(self.con)
        self.item = dict(id=14, seller_id=99, price=60, title="Veste Test", brand="Test", size="M",
            catalog_id=44, condition="Bon état", status="active", tracker="Test",
            currency="EUR",url="https://www.vinted.fr/items/14-veste")
        self.sales = [dict(self.item,id=i,seller_id=i,price=price,sold_at=date.today().isoformat())
            for i,price in enumerate([99,100,105,110,115],1)]
        self.stock = analysis.stock_report([])

    def evaluate(self,paid=7000):
        return analysis.evaluate(self.item,self.sales,self.stock,paid)

    def test_gain(self):
        self.assertEqual(self.evaluate()["gain"],3000)
        self.assertFalse(self.evaluate()["reasons"])
        self.assertTrue(self.evaluate(9000)["reasons"])

    def test_stale(self):
        self.sales[0]["sold_at"] = (date.today()-timedelta(days=31)).isoformat()
        self.assertEqual(self.evaluate()["count"],4)

    def test_same_seller(self):
        for row in self.sales:
            row["seller_id"]=1
        self.assertTrue(self.evaluate()["reasons"])

    def test_duplicate(self):
        self.sales[0] = self.sales[1]
        self.assertEqual(self.evaluate()["count"],4)

    def test_title(self):
        self.item["title"]="Veste tachée"
        self.assertTrue(self.evaluate()["reasons"])

    def test_stock(self):
        self.stock = analysis.stock_report([dict(status="en_ligne",brand="TEST",name="A",
            added_at="2020-01-01",buy_price=43)]*3)
        self.assertEqual(self.stock["total"],12900)
        self.assertEqual(len(self.stock["old"]),3)
        self.assertTrue(self.evaluate()["reasons"])

    def test_listing(self):
        self.con.execute("CREATE TABLE items ("+",".join(self.item)+")")
        self.con.execute("INSERT INTO items VALUES ("+",".join("?" for _ in self.item)+")",tuple(self.item.values()))
        fake = {"live":SimpleNamespace(classify=lambda *a:("veste","")),
                "market_sales":SimpleNamespace(comparable=lambda *a,**kw:self.sales)}
        with patch.dict("sys.modules",fake):
            job = dict(self.item,item_id=14,price_eur=60)
            self.assertEqual(analysis.veto(self.con,job,{},7000),"")
            self.assertTrue(analysis.veto(self.con,job,{},9900))
            self.assertTrue(analysis.veto(self.con,job,{"size":"L"},7000))
            self.assertTrue(analysis.veto(self.con,job,{"min_seller_rating":4},7000))

    def test_budget(self):
        with patch("purchase.analysis.shortlist",return_value=([],{},0)) as study:
            copilot.insights(self.con,"Quelles pépites avec 90,50 € ?",{})
            self.assertEqual(study.call_args.args[-1],9050)
            copilot.insights(self.con,"Quelles pépites entre 50 et 90 € ?",{})
            study.assert_called_once()

    def test_centre(self):
        self.assertIn("Achat auto arrêté",centre.page(self.con,{}))
        self.assertIn("Paiement verrouillé",centre.page(self.con,{"purchase_enabled":True}))
        protection.event(self.con,"<script>alert(1)</script>")
        self.assertNotIn("<script>",centre.page(self.con,{}))
        self.assertEqual(copilot.insights(self.con,"Sécurité des achats",{})["path"],"/securite")


class LocalAccess(unittest.TestCase):
    def setUp(self):
        import importlib.util
        from pathlib import Path
        from http.server import BaseHTTPRequestHandler
        from unittest.mock import MagicMock
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        self.con.row_factory = sqlite3.Row
        db.migrate_purchase(self.con)
        class Base(BaseHTTPRequestHandler):
            def send_json(inner, data, code=200):
                return code
            def redirect(inner, path):
                return path
            def send_html(inner, body, code=200):
                inner.sent = body
        proxy = MagicMock(wraps=self.con)
        proxy.__enter__.return_value=self.con
        proxy.close.side_effect=lambda:None
        fake = SimpleNamespace(Handler=Base,PORT=8765,layout=lambda con,k,title,body:"<body>"+body+"</body>",
                               T=SimpleNamespace(db=lambda:proxy,load_config=lambda:{}))
        spec = importlib.util.spec_from_file_location("test_launcher",Path(__file__).with_name("lancer_copilote.py"))
        module = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", {"server":fake}):
            spec.loader.exec_module(module)
        from email.message import Message
        h = object.__new__(module.CopilotHandler)
        h.headers = Message()
        h.headers["Host"] = "localhost:8765"
        h.path = "/securite"
        self.handler = h

    def test_direct_without_login(self):
        self.handler.do_GET()
        page = self.handler.sent
        self.assertIn("PROTECTION DES ACHATS",page)
        self.assertIn('id="panic"',page)
        self.assertNotIn('type="password"',page)

    def test_wrong_host(self):
        self.handler.headers.replace_header("Host","localhost.example.com")
        self.assertEqual(self.handler.do_GET(),403)

    def test_cross_origin(self):
        self.handler.path="/securite/stop"
        self.assertEqual(self.handler.do_POST(),403)
        self.handler.headers["Origin"]="http://localhost:8765.example.org"
        self.assertEqual(self.handler.do_POST(),403)

    def test_stop(self):
        self.handler.path="/securite/stop"
        self.handler.headers["Origin"]="http://localhost:8765"
        self.assertEqual(self.handler.do_POST(),"/securite")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM vt_guard_log").fetchone()[0],1)
