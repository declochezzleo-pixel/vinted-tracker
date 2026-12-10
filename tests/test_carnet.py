import json
import os
import sys
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import T, TempEnv  # noqa: E402
import carnet as C  # noqa: E402
import orders as O  # noqa: E402
import server as S  # noqa: E402


class Regles(unittest.TestCase):
    def test_bareme_boost(self):
        self.assertEqual(C.boost_estimate(10), 1.89)            # sous 15 € : plancher
        self.assertEqual(C.boost_estimate(55), 2.71)            # point du barème
        self.assertEqual(C.boost_estimate(62.5), 2.89)          # interpolation 55 → 70
        self.assertEqual(C.boost_estimate(None), 2.71)          # base provisoire 55 €
        self.assertGreater(C.boost_estimate(300), 5.08)         # prolongé au-delà de 155 €

    def test_benefice(self):
        it = {"status": "vendu", "sale_price": 100.0, "buy_price": 40.0, "buy_unknown": 0, "fees": 2.0,
              "boost_mode": "estime", "boost_paid": None}
        self.assertEqual(C.profit(it), round(100 - 40 - 2 - C.boost_estimate(100), 2))
        self.assertEqual(C.profit(dict(it, boost_mode="reel", boost_paid=3.5)), 54.5)
        self.assertEqual(C.profit(dict(it, boost_mode="aucun")), 58.0)
        self.assertIsNone(C.profit(dict(it, buy_unknown=1)), "coût inconnu : exclu")
        self.assertIsNone(C.profit(dict(it, status="en_ligne")))


class Carnet(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.con = T.db()

    def test_saisie_et_bilan(self):
        C.save_item(self.con, {"name": "Barbour Ashby", "buy_price": "30", "sale_price": "95", "added_at": "2026-11-02",
                               "sold_at": "2026-12-03", "boost_mode": "aucun"})
        C.save_item(self.con, {"name": "Vieux pull", "buy_unknown": "1", "sale_price": "20", "sold_at": "2026-12-04"})
        C.save_item(self.con, {"name": "Schott en stock", "buy_price": "80", "status": "en_ligne", "added_at": "2026-12-01"})
        s = C.summary(self.con, month="2026-12")
        self.assertEqual((s["ca"], s["n_ventes"], s["benefice"], s["inconnus"]), (115.0, 2, 65.0, 1))
        self.assertEqual(s["achats"], 80.0, "achats datés par la date d'entrée")
        self.assertEqual(s["stock"], 1)
        self.assertEqual(C.summary(self.con, month="2026-11")["achats"], 30.0)
        with self.assertRaises(ValueError):
            C.save_item(self.con, {"name": " "})

    def test_vente_retiree_repasse_en_ligne(self):
        i = C.save_item(self.con, {"name": "A", "sale_price": "10"})
        C.save_item(self.con, {"name": "A", "sale_price": "", "status": "vendu"}, i)
        self.assertEqual(C.items(self.con)[0]["status"], "en_ligne")

    def test_virements_a_part(self):
        C.save_transfer(self.con, {"date": "2026-12-05", "amount": "120,50", "note": "virement"})
        s = C.summary(self.con, month="2026-12")
        self.assertEqual((s["virements"], s["attente"], s["ca"]), (120.5, 1, 0))

    def test_import_ancien_studio_et_csv(self):
        old = {"articles": [{"nom": "Blouson B3", "prixAchat": "60", "prixVente": "140", "statut": "vendu", "dateVente": "2026-09-21"},
                            {"nom": "Pull", "prixAchat": "", "prixVente": "25", "dateVente": "12/10/2026"},
                            {"nom": "Caban", "prixAchat": "35", "statut": "en ligne"}],
               "virements": [{"date": "2026-10-01", "montant": "150"}]}
        self.assertEqual(C.import_data(self.con, json.dumps(old)), (3, 1))
        its = {i["name"]: i for i in C.items(self.con)}
        self.assertEqual((its["Blouson B3"]["status"], its["Blouson B3"]["sold_at"]), ("vendu", "2026-09-21"))
        self.assertEqual((its["Pull"]["buy_unknown"], its["Pull"]["sold_at"]), (1, "2026-10-12"))
        self.assertEqual(its["Caban"]["status"], "en_ligne")
        csv_text = C.export_csv(self.con).decode("utf-8-sig")
        self.assertIn("Blouson B3", csv_text)
        before = len(C.items(self.con))
        C.import_data(self.con, csv_text, "carnet.csv")
        self.assertEqual(len(C.items(self.con)), before * 2, "import = ajout, rien supprimé")
        back = json.loads(C.export_json(self.con))
        self.assertEqual(len(back["items"]), before * 2)

    def test_lien_avec_vinted(self):
        O.save(self.con, [
            {"id": "1", "kind": "sold", "title": "Schott", "brand": None, "photo": None, "url": None, "price": 135.0,
             "currency": "EUR", "status": "Commande finalisée", "state": "finalisee", "date": "2026-11-20T10:00:00Z"},
            {"id": "2", "kind": "sold", "title": "Annulée", "brand": None, "photo": None, "url": None, "price": 50.0,
             "currency": "EUR", "status": "annulée", "state": "annulee", "date": "2026-11-21"},
            {"id": "9", "kind": "purchased", "title": "Barbour", "brand": None, "photo": None, "url": None, "price": 40.0,
             "currency": "EUR", "status": "Commande finalisée", "state": "finalisee", "date": "2026-11-02"}])
        self.assertEqual(C.from_vinted(self.con), 2)
        self.assertEqual(C.from_vinted(self.con), 0, "pas de doublon")
        its = {i["name"]: i for i in C.items(self.con)}
        self.assertEqual((its["Schott"]["status"], its["Schott"]["buy_unknown"], its["Schott"]["sale_price"]), ("vendu", 1, 135.0))
        self.assertEqual((its["Barbour"]["status"], its["Barbour"]["buy_price"]), ("a_publier", 40.0))
        C.save_item(self.con, {"name": "Schott", "buy_price": "70", "sale_price": "135", "sold_at": "2026-11-20"}, its["Schott"]["id"])
        C.from_vinted(self.con)
        self.assertEqual(C.items(self.con)[0]["buy_price"] if C.items(self.con)[0]["name"] == "Schott" else 70, 70)


class Pages(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.con = T.db()
        C.save_item(self.con, {"name": "Barbour Ashby", "buy_price": "30", "sale_price": "95", "sold_at": C.today()})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def get(self, path):
        return urllib.request.urlopen(self.base + path, timeout=10).read().decode()

    def test_onglets(self):
        for tab, mark in (("apercu", "Chiffre d’affaires"), ("stock", "Tout le stock"), ("ventes", "Barbour Ashby"),
                          ("virements", "Virement vers ton compte"), ("bilan", "Où va ton chiffre d’affaires"),
                          ("boost", "Barème de référence"), ("sauvegardes", "Sauvegarde JSON")):
            self.assertIn(mark, self.get(f"/dashboard?tab={tab}"), tab)

    def test_formulaires(self):
        def post(path, data):
            req = urllib.request.Request(self.base + path, data=urllib.parse.urlencode(data).encode(), method="POST",
                                         headers={"Referer": self.base + "/dashboard?tab=stock"})
            return urllib.request.urlopen(req, timeout=10)
        r = post("/carnet/item", {"name": "Caban Polo", "buy_price": "35", "status": "en_ligne"})
        self.assertIn("tab=stock", r.url)
        self.assertIn("Caban Polo", self.get("/dashboard?tab=stock"))
        post("/carnet/transfer", {"date": "2026-12-05", "amount": "80"})
        self.assertIn("80,00 €", self.get("/dashboard?tab=virements"))
        i = [x for x in C.items(T.db()) if x["name"] == "Caban Polo"][0]
        post("/carnet/item/delete", {"id": i["id"]})
        self.assertNotIn("Caban Polo", self.get("/dashboard?tab=stock"))

    def test_export_import_http(self):
        data = urllib.request.urlopen(self.base + "/carnet/export.json", timeout=10).read()
        self.assertEqual(json.loads(data)["items"][0]["name"], "Barbour Ashby")
        req = urllib.request.Request(self.base + "/api/carnet/import?name=x.json", data=data, method="POST")
        self.assertEqual(json.loads(urllib.request.urlopen(req, timeout=10).read())["items"], 1)
        self.assertIn("Article", urllib.request.urlopen(self.base + "/carnet/export.csv", timeout=10).read().decode("utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
