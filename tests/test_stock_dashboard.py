import datetime as dt
import sqlite3
import unittest

import ui_dashboard as ui


class TestStock(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        ui.C.ensure(self.db)
        for name, age, status, price in [
            ("Veste", 30, "en_ligne", 70), ("Pantalon", 29, "a_publier", 50),
            ("Inconnu", 60, "en_ligne", None), ("Gratuit", 0, "en_ligne", 0),
            ("Terminé", 45, "vendu", 500), ("Futur", -1, "a_publier", 10)
        ]:
            date = (dt.date.today() - dt.timedelta(days=age)).isoformat()
            self.db.execute("""INSERT INTO carnet_items
                (id,name,added_at,status,buy_price,buy_unknown,note,updated_at,sold_at,sale_price)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (name, name, date, status, price, price is None, "Été" if name == "Veste" else "",
                 date, date if status == "vendu" else None, 650 if status == "vendu" else None))

    def test_age(self):
        page = ui.tab_stock(self.db, {"vue": "ancien"})
        self.assertIn("130,00 €", page)
        self.assertIn("70,00 €", page)
        self.assertIn("30 j en stock", page)
        self.assertIn("60 j en stock", page)
        self.assertEqual(page.count("data-edit="), 2)
        self.assertNotIn("Terminé", page)
        self.assertIsNone(ui._stock_age({"status": "en_ligne", "added_at": "?"}, dt.date.today()))

    def test_missing(self):
        page = ui.tab_stock(self.db, {"vue": "inconnu"})
        self.assertEqual(page.count("data-edit="), 1)
        self.assertIn("Inconnu", page)
        self.assertNotIn("Gratuit", page)

    def test_search(self):
        page = ui.tab_stock(self.db, {"q": "ETE vest", "statut": "en_ligne"})
        self.assertEqual(page.count("data-edit="), 1)
        self.assertIn("Veste", page)
        self.assertEqual(page.count('value="ETE vest"'), 3)
        self.assertNotIn("<script>", ui.tab_stock(self.db, {"q": '"><script>'}))

    def test_sold(self):
        page = ui.tab_stock(self.db, {"statut": "vendu", "vue": "ancien"})
        self.assertIn("Terminé", page)
        self.assertNotIn("j en stock", page)
        self.assertNotIn("Capital en stock", page)

    def test_sort(self):
        page = ui.tab_stock(self.db, {"tri": "achat"})
        self.assertLess(page.index(">Veste<"), page.index(">Pantalon<"))
        self.assertLess(page.index(">Gratuit<"), page.index(">Inconnu<"))

    def test_incomplete(self):
        self.db.execute("UPDATE carnet_items SET buy_unknown=1 WHERE status='vendu'")
        page = ui.tab_ventes(self.db, {"vue": "incompletes"})
        self.assertIn("Bénéfice à calculer", page)
        self.assertIn("Terminé", page)
        items = ui.C.items(self.db)
        self.assertIn("à calculer", ui._chart(items))
        actions = ui._priorities(items, ui.C.summary(self.db), "tout")
        self.assertIn("periode=tout&amp;vue=incompletes", actions)
        self.assertIn("650,00 €", actions)

    def test_partial(self):
        self.db.execute("UPDATE carnet_items SET status='vendu', sold_at=added_at, sale_price=35 WHERE name='Inconnu'")
        page = ui.tab_ventes(self.db, {"vue": "incompletes"})
        self.assertIn("Bénéfice partiel", page)
        self.assertNotIn(">Terminé<", page)
        self.assertIn(">Inconnu<", page)
        self.assertIn("685 €", page)

    def test_loss(self):
        self.db.execute("UPDATE carnet_items SET sale_price=450, boost_mode='aucun' WHERE status='vendu'")
        chart = ui._chart(ui.C.items(self.db))
        self.assertIn('class="loss"', chart)
        self.assertIn("-50,00 €", chart)
        self.assertIn("height:10.000%", chart)

    def test_empty(self):
        self.assertIn("Synchroniser Vinted", ui._priorities([], {}, "mois"))
        self.assertIn("Pas encore", ui._chart([]))

    def test_dashboard_pages(self):
        from unittest.mock import patch
        counts = {"en_cours": {"ventes": 0, "achats": 0}}
        with patch.object(ui.O, "stats", return_value=counts, create=True), \
             patch.object(ui.O, "STATE", {"running": False, "message": ""}, create=True), \
             patch.object(ui.O, "sync_info", return_value={"last_ok": None, "message": ""}, create=True), \
             patch.object(ui.C, "today", return_value=dt.date.today().isoformat()):
            for tab in ("stock", "apercu", "ventes", "bilan"):
                page = ui.page_dashboard(self.db, {}, {"tab": tab, "periode": "tout"})
                self.assertIn('id="dbsync"', page)
                if tab == "apercu":
                    self.assertIn("Préparer les annonces", page)
                    self.assertIn("Revoir les prix", page)
