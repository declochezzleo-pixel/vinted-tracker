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

    def test_banner(self):
        import atelier
        page = '<header class="workspace-head"><span class="location">Filtres</span></header><main>%s</main>'
        html = atelier.banner(page % '<div class="top"><div><h1>Filtres</h1></div></div><div class="top">x</div>')
        self.assertEqual(html.count("vt-mast"),1)
        self.assertIn('<div class="top vt-mast"><svg class="vt-ribbon"',html)
        html = atelier.banner(page % "<section>vide</section>")
        self.assertIn('<div class="top vt-mast">',html)
        self.assertIn("<h1>Filtres</h1>",html)
        self.assertEqual(atelier.banner(page % atelier.mast("A","b","/","c")).count("vt-ribbon"),1)

    def test_niche_categories(self):
        import niches as N, filtres as F
        tree = dict(F.CATALOGUE)
        leaf = lambda kind, sex: [tree[c][-1] for c in N.kind_catalogs(kind, sex)]
        self.assertEqual(leaf("mocassins","homme"),["Mocassins et chaussures bateau"])
        self.assertEqual(leaf("jean","femme"),["Jeans"])
        self.assertEqual(leaf("derbies","homme"),["Chaussures"])
        n = dict(name="X · veste en cuir", brand="X", brand_id=7, sex="homme", type="veste en cuir", detail="", buy=None,
                 catalogs=list(N.kind_catalogs("veste en cuir","homme")))
        create, vinted = N.links(n)
        self.assertIn("niche_query=cuir&",create)
        self.assertEqual(vinted.count("catalog%5B%5D="),len(n["catalogs"]))
        n.update(type="derbies", catalogs=list(N.kind_catalogs("derbies","homme")))
        self.assertIn("niche_query=derbies&",N.links(n)[0])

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

    def test_exact_cap(self):
        for price in (1250,1700,2750,13000,15999,150000):
            for shipping in (0,3.55,9.99):
                for pct in (25,33.33,55,100):
                    cfg={"niche_livraison_eur":shipping,"alerte_marge_min_pct":pct}
                    total,offer=P.ceilings(price,cfg)
                    if offer:
                        self.assertLessEqual(P.cost(dict(price=offer/100,currency="EUR"),cfg),total)
                        self.assertGreaterEqual(price-total,1500)
                        self.assertGreaterEqual((price-total)*10000,total*round(pct*100))
                    self.assertGreater(P.cost(dict(price=(offer+1)/100,currency="EUR"),cfg),total)
                    if total:
                        self.assertTrue(price-total-1<1500 or (price-total-1)*10000<(total+1)*round(pct*100))

    def test_specific_comparables(self):
        from datetime import date
        import estimation_revente as E
        item=dict(id=999,title="Veste Barbour Beaufort",brand="Barbour",size="M",catalog_id=1,
                  condition="Bon état",seller_id=99,status="active",currency="EUR")
        sales=[dict(item,id=i,price=130,seller_id=i,sold_at=date.today().isoformat()) for i in range(1,11)]
        for sale,change in zip(sales,[dict(size="XS"),dict(title="Barbour Bedale"),dict(seller_id=99),
                                      dict(title="Veste Barbour Beaufort trouée"),dict(condition="Neuf"),
                                      dict(currency="GBP")]):
            sale.update(change)
        model,selected=E.precision(item,sales+sales,date.today())
        self.assertEqual(model,"beaufort")
        self.assertEqual(len(selected),4)
        report,_=P.adjusted(item,sales,P.stock_report([]),6500,False,date.today(),{},{},{})
        report.update(price=6000)
        P.decision(report,{})
        self.assertIsNone(report["max_price"])
        self.assertEqual(report["action"],"À vérifier")

    def test_model_calibration(self):
        from datetime import date
        import estimation_revente as E
        today=date.today()
        rows=[dict(status="vendu",brand="Barbour",sold_at=today.isoformat(),name="Barbour Beaufort",
                   forecast=10000,sale_price=p) for p in (80,80,80,90,120)]
        rows.extend(dict(rows[0],name="Barbour Bedale",sale_price=100) for _ in range(8))
        data=E.calibration(rows,today)
        self.assertEqual(data["barbour","beaufort"]["error"],2000)
        self.assertAlmostEqual(data["barbour","beaufort"]["bias"],-.20)
        self.assertEqual(data["barbour",""]["bias"],0)

    def test_seasonal_and_time(self):
        from datetime import timedelta
        import estimation_revente as E
        import filtres
        cat=int(next(k for k,path in filtres.CATALOGUE if len(path)>2 and path[0]=="Hommes" and 'vestes' in path[-1].lower()))
        now=tracker.now()
        item=dict(id=999,title="Veste Barbour Beaufort",brand="Barbour",size="M",catalog_id=cat,
                  condition="Bon état",seller_id=999)
        cache={}
        self.assertIsNone(E.seasonal(self.con,item,now.date(),"beaufort",cache))
        sales=[]
        for i in range(24):
            sold=now-timedelta(days=365+90*(i//8-1))
            stamp=tracker.iso(sold)
            sales.append(dict(id=i+1,sold_at=stamp))
            self.con.execute("""INSERT INTO items(id,tracker,domain,brand,title,size,condition,catalog_id,
                price,currency,first_seen,sold_at,status,seller_id)
                VALUES(?,'test','vinted.fr','Barbour','Veste Barbour Beaufort','M','Bon état',?,
                ?,'EUR',?,?,'sold',?)""",(i+1,cat,120 if i//8==1 else 100,
                tracker.iso(sold-timedelta(days=i+1)),stamp,i+1))
        self.assertEqual(E.seasonal(self.con,item,now.date(),"beaufort",{}),dict(delta=20,n=24))
        self.assertIsNone(E.elapsed(self.con,sales[:4]))
        self.assertEqual(E.elapsed(self.con,sales[:9]),dict(n=9,low=3,high=7,middle=5))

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
        listing=P.stream(self.con,{})[0]
        self.assertEqual(listing["model"],"beaufort")
        self.assertEqual(listing["max_total"],10640)
        self.assertEqual(listing["confidence"],"Modérée")
        self.assertIn("dépasse",atelier.query(self.con,{},"Et à 120 € ?",10)["message"])
        self.assertIn("Plafond",atelier.query(self.con,{},"Quel prix maximum ?",10)["message"])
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

    def test_forms_keep_origin(self):
        # « no-referrer » fait envoyer « Origin: null » aux formulaires, refusés ensuite.
        h = self.handler("/")
        sent = {}
        h.send_header = lambda k,v: sent.__setitem__(k,v)
        with patch.object(server.Handler,"end_headers"):
            h.end_headers()
        self.assertEqual(sent["Referrer-Policy"],"same-origin")
        h = self.handler("/filters/save")
        h.headers["Origin"] = "null"
        h.do_POST()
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
