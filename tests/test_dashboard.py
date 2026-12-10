import os
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import T, TempEnv  # noqa: E402
import orders as O  # noqa: E402
import server as S  # noqa: E402

# Réponse plausible de api.vinted.fr/escrow-orders/... (format non vérifié contre le vrai Vinted)
SOLD = {"orders": [
    {"transaction_id": 1, "title": "Blouson Schott cuir", "price": {"amount": "135.0", "currency_code": "EUR"},
     "status": "Commande finalisée", "date": "2026-11-20T10:00:00Z", "photo": {"url": "https://img/1.jpg"},
     "brand_title": "Schott NYC"},
    {"transaction_id": 2, "title": "Caban Polo", "price": {"amount": "130.0", "currency_code": "EUR"},
     "status": "Commande expédiée et en cours d'acheminement !", "date": "2026-12-05T10:00:00Z"},
    {"transaction_id": 3, "title": "Veste annulée", "price": "50", "status": "Commande annulée", "date": "2026-12-01"}],
    "pagination": {"current_page": 1}}
BOUGHT = {"data": {"orders": [
    {"id": 9, "item": {"title": "Barbour Ashby", "price": {"amount": "40"}, "photo": {"url": "https://img/9.jpg"}},
     "status": "Commande finalisée", "created_at": "2026-11-02T09:00:00Z"}]}}


class Parse(unittest.TestCase):
    def test_flexible_reading(self):
        s = O.parse(SOLD, "sold")
        self.assertEqual([o["id"] for o in s], ["1", "2", "3"])
        self.assertEqual([o["state"] for o in s], ["finalisee", "en_cours", "annulee"])
        self.assertEqual((s[0]["price"], s[0]["brand"], s[0]["photo"]), (135.0, "Schott NYC", "https://img/1.jpg"))
        b = O.parse(BOUGHT, "purchased")
        self.assertEqual((b[0]["id"], b[0]["title"], b[0]["price"]), ("9", "Barbour Ashby", 40.0))

    def test_unrelated_json_ignored(self):
        self.assertEqual(O.parse({"count": 3, "user": {"id": 1}}, "sold"), [])


class Dashboard(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.con = T.db()
        O.save(self.con, O.parse(SOLD, "sold") + O.parse(BOUGHT, "purchased"))

    def test_figures(self):
        s = O.stats(self.con)
        self.assertEqual((s["ca"], s["achats"], s["marge"]), (135.0, 40.0, 95.0))
        self.assertEqual((s["n_ventes"], s["n_achats"], s["panier"]), (1, 1, 135.0))
        self.assertEqual(s["en_cours"], {"ventes": 1, "achats": 0})
        self.assertEqual(s["annulees"], 1)
        self.assertEqual(dict(s["mois"])["2026-11"], {"ventes": 135.0, "achats": 40.0})
        self.assertEqual(s["marques"][0][0], "Schott NYC")

    def test_resync_updates_not_duplicates(self):
        again = O.parse(SOLD, "sold")
        again[1]["status"], again[1]["state"] = "Commande finalisée", "finalisee"
        O.save(self.con, again)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM vt_orders").fetchone()[0], 4)
        self.assertEqual(O.stats(self.con)["ca"], 265.0)

    def test_page(self):
        import carnet
        carnet.from_vinted(self.con)                     # ce que fait la synchronisation
        srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            html = urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/dashboard?periode=tout", timeout=10).read().decode()
        finally:
            srv.shutdown()
            srv.server_close()
        for m in ("Carnet de revente", "Chiffre d’affaires", "265 €", "Bénéfice", "Caban Polo", "Synchroniser Vinted",
                  "1</b><span>vente(s) en cours", 'href="/dashboard"', "sans prix d’achat"):
            self.assertIn(m, html, m)


class Sync(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        self.con = T.db()
        self._p = O._human_pause
        O._human_pause = lambda *a: None
        self.addCleanup(setattr, O, "_human_pause", self._p)

    def opener(self, pages):
        visited = []

        class Resp:
            def __init__(self, url, js):
                self.url, self._js = url, js

            def json(self):
                return self._js

        class Mouse:
            def wheel(self, x, y):
                visited.append("scroll")

        class Page:
            mouse = Mouse()

            def goto(self, url, wait_until=None):
                visited.append(url)
                for js in pages.get(url, []):
                    cb(Resp("https://api.vinted.fr/escrow-orders/api/v2/current-user/escrow-orders", js))

        cb = None

        def open_(on_response):
            nonlocal cb
            cb = on_response
            return Page(), lambda: None
        return open_, visited

    def test_human_paced_sync_reads_what_page_loads(self):
        op, visited = self.opener({O.URL.format(kind="sold"): [SOLD], O.URL.format(kind="purchased"): [BOUGHT]})
        self.assertTrue(O.run_sync(self.con, opener=op))
        self.assertIn("3 vente(s) et 1 achat(s)", O.STATE["message"])
        self.assertEqual([v for v in visited if v != "scroll"],
                         [O.URL.format(kind="sold"), O.URL.format(kind="purchased")], "seulement les pages Mes commandes")
        self.assertLessEqual(visited.count("scroll"), 2 * 15)
        self.assertFalse(O.due(self.con))

    def test_empty_sync_keeps_diagnostic(self):
        op, _ = self.opener({})
        self.assertFalse(O.run_sync(self.con, opener=op))
        self.assertIn("Aucune commande lue", O.sync_info(self.con)["message"])


if __name__ == "__main__":
    unittest.main()
