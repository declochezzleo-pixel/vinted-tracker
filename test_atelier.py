"""Régressions locales, aucune session Vinted et aucun paiement."""
import io
import os
import tempfile
import unittest
from email.message import Message
from unittest.mock import patch, Mock
import carnet
import pilotage as P
import tracker
import ui_scan
from purchase import worker
from lancer_copilote import CopilotHandler, server


class Atelier(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key in ("DB_PATH","CONFIG_PATH"):
            p = patch.object(tracker,key,os.path.join(tmp.name,key))
            p.start()
            self.addCleanup(p.stop)
        self.con = tracker.db()
        self.addCleanup(self.con.close)

    def test_cost(self):
        cfg = {"niche_livraison_eur":3.55}
        item = dict(price=60,currency="EUR")
        self.assertEqual(P.cost(item,cfg),6725)
        self.assertEqual(P.cost(dict(item,total=64),cfg),6755)
        self.assertIsNone(P.cost(dict(item,currency="GBP"),cfg))

    def test_margin_targets(self):
        for discount,target in [(0,40),(.2,15)]:
            report = dict(floor=10000,reasons=[])
            P.apply_margin(report,7000,discount,{"alerte_marge_min_eur":target})
            self.assertIn("Marge sous ton objectif",report["reasons"])

    def test_trend(self):
        import atelier
        self.assertIsNone(atelier.movement(4,1)[2])
        self.assertIsNone(atelier.movement(26,0)[2])
        self.assertEqual(atelier.movement(12,6)[2],100)
        self.assertEqual(atelier.movement(3,6)[2],-50)
        self.assertEqual(atelier.movement(6,6)[1],"Stable")

    def test_week_boundaries(self):
        import atelier
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        rows = [dict(sold_at=(now-timedelta(days=i)).isoformat()) for i in range(-1,15)]
        delta, html = atelier.spark(rows,now)
        self.assertEqual(delta,0)
        self.assertIn("7 vs 7",html)

    def test_market_navigation(self):
        with patch.object(server.Handler,"send_html") as send:
            self.handler("/opportunities/marques?q=%3Cimg%3E").do_GET()
            page=send.call_args.args[0]
            self.assertIn("Aucun résultat", page)
            self.assertIn('value="&lt;img&gt;"', page)
            self.assertIn('aria-current="page" href="/opportunities/marques"',page)
            self.assertEqual(page.count('id="lock-now"'),1)

    def test_age(self):
        self.assertEqual([P.age_label(x) for x in (14,15,30,45,60)],
            ["","À surveiller","À examiner","Action conseillée","Prioritaire"])

    def test_forecast(self):
        d = dict(name="Test",brand="Acme",buy_price="30",forecast="10000",boost_mode="aucun")
        for i in range(5):
            ident = carnet.save_item(self.con,d)
            carnet.save_item(self.con,dict(d,forecast="5000",sale_price="80"),ident)
        rows = carnet.items(self.con)
        self.assertEqual({i["forecast"] for i in rows},{10000})
        self.assertEqual(P.history(rows[:4])["acme"][2],0)
        self.assertAlmostEqual(P.history(rows)["acme"][2],.2)

    def test_stream(self):
        import filtres
        cat = next(k for k,path in filtres.CATALOGUE if len(path)>2 and path[0]=="Hommes" and 'vestes' in path[-1].lower())
        stamp=tracker.iso(tracker.now())
        for i in range(1,11):
            self.con.execute("""INSERT INTO items (id,tracker,domain,title,brand,size,condition,price,currency,url,
                seller_id,first_seen,status,sold_at,catalog_id,live_at,live_seen,live_seq)
                VALUES (?, 'test', 'vinted.fr', 'Veste Barbour Beaufort', 'Barbour','M','Bon état',?,
                'EUR',?,?,?, ?,?,?,?,?,?)""",
                (i,60 if i==10 else 130+i, f"https://www.vinted.fr/items/{i}-veste",i,stamp,
                 "active" if i==10 else "sold",None if i==10 else stamp,int(cat),stamp,int(i==10),i))
        self.con.commit()
        self.assertEqual(len(P.opportunities(self.con,{},9000)[0]),1)
        self.assertFalse(P.opportunities(self.con,{},5000)[0])
        self.assertFalse(P.opportunities(self.con,{"alerte_marge_min_eur":120})[0])
        import atelier
        view=atelier.brands(self.con,{},{"q":"barbour","tri":"hausse"})
        self.assertIn("9 vs 0",view)
        self.assertIn("Peu de recul",view)
        self.assertIn("/filters/new?discover=Barbour",view)
        self.assertEqual(ui_scan.favorite_trends(self.con)["marque","barbour"],[9,0])

    def handler(self,path):
        h = object.__new__(CopilotHandler)
        h.path = path
        h.headers = Message()
        h.headers["Host"] = f"localhost:{server.PORT}"
        h.send_json = Mock()
        h.redirect = Mock()
        return h

    def test_no_login(self):
        with patch.object(server.Handler,"send_html") as send:
            self.handler("/").do_GET()
            page = send.call_args.args[0]
            self.assertIn('id="lock-now"',page)
            self.assertIn('/atelier.js',page)
            self.assertNotIn('type="password"',page)

    def test_origin(self):
        h = self.handler("/atelier/preferences")
        h.headers["Origin"] = "https://example.invalid"
        with patch.object(tracker,"save_config") as save:
            h.do_POST()
            save.assert_not_called()
            self.assertEqual(h.send_json.call_args.args[1],403)

    def test_invalid_budget(self):
        h = self.handler("/atelier/preferences")
        h.headers["Origin"] = "http://"+h.headers["Host"]
        body = b"niche_livraison_eur=nan&frais_protection_pct=5&frais_protection_fixe=1&alerte_marge_min_eur=15&alerte_marge_min_pct=25"
        h.headers["Content-Length"] = str(len(body))
        h.rfile = io.BytesIO(body)
        with patch.object(tracker,"save_config") as save:
            h.do_POST()
            save.assert_not_called()
            self.assertEqual(h.redirect.call_args.args[-1],"err")

    def test_no_checkout(self):
        job = dict(client_id="c",rule_id="r",id="j",item_id=123,item_url="https://www.vinted.fr/items/123-test",
                   price_eur=20,currency="EUR",payment_started_at=None,payment_confirmed_at=None)
        client = dict(id="c",consent_accepted_at="ok",kill_switch=0)
        for mode,expected in [("dry_run","dry_run_ok"),("manual","awaiting_manual_confirmation")]:
            rule = dict(id="r",mode=mode,client_id="c",active=1,max_price_eur=60,purchased_quantity=0,max_quantity=1)
            with (patch.object(worker,"fetch_one",side_effect=[client,rule,dict(price=20,currency="EUR")]),
                  patch.object(tracker,"load_config",return_value=dict(purchase_enabled=True)),
                  patch.object(worker,"check_limits",return_value=(True,"")),
                  patch.object(worker.safety.analysis,"veto",return_value=""),
                  patch.object(worker,"_set_job") as state, patch.object(worker,"_audit"),
                  patch.object(worker,"notify"), patch.object(worker,"_proxy_allow",side_effect=AssertionError),
                  patch.object(worker,"sync_playwright",create=True,side_effect=AssertionError)):
                worker.process_job(self.con,None,job)
                self.assertEqual(state.call_args.kwargs["status"],expected)


if __name__ == "__main__":
    unittest.main()
