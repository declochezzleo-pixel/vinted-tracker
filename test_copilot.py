import sqlite3
import unittest
from datetime import date

import carnet
import copilot


class CopilotTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        carnet.ensure(self.db)
        self.db.executemany("""
            INSERT INTO carnet_items
            (id,name,brand,buy_price,buy_unknown,sale_price,fees,status,added_at,sold_at,boost_mode,updated_at)
            VALUES (?, 'Veste', ?, ?, ?, ?, 2, ?, '2026-11-01', ?, 'aucun', '2026-12-17')
        """, [
            ("1", "Barbour", 60, 0, 100, "vendu", "2026-12-01"),
            ("2", "Nike", None, 1, 50, "vendu", "2026-12-17"),
            ("3", "Nike", 10, 0, 80, "vendu", "2026-11-30"),
            ("4", "Lacoste", 42, 0, None, "a_publier", None),
        ])

    def ask(self, q, previous=""):
        return copilot.answer(self.db, q, previous, today=date(2026, 12, 17))

    def test_summary(self):
        msg = self.ask("Mon bilan ce mois")["message"]
        for value in ("150,00 €", "38,00 €", "75,00 €", "exclues du bénéfice · 1"):
            self.assertIn(value, msg)

    def test_period(self):
        self.assertIn("68,00 €", self.ask("Et le mois dernier ?", "bilan")["message"])
        self.assertIn("indéterminé", self.ask("Mon bilan aujourd’hui")["message"])

    def test_ranking(self):
        msg = self.ask("Mes meilleures marques sur 30 jours")["message"]
        self.assertLess(msg.index("Nike"), msg.index("Barbour"))
        self.assertNotIn("Nike", self.ask("Et ce mois ?", "marques")["message"])

    def test_actions(self):
        self.assertIn("42,00 €", self.ask("Analyser mon stock")["message"])
        self.assertEqual(self.ask("Voir les pépites")["topic"], "flux")
        self.assertEqual(self.ask("Mes virements en attente")["topic"], "attente")
        self.assertNotIn("path", self.ask("météo demain"))
        self.assertNotIn("path", self.ask("mon bilan en 2025"))


if __name__ == "__main__":
    unittest.main()
