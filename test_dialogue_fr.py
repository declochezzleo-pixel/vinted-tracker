"""Régressions du français parlé sur un carnet synthétique, sans réseau ni achats."""
import os
import unittest
from datetime import date
from unittest.mock import patch

import ia_locale
import test_coach


class DialogueFr(unittest.TestCase):
    def setUp(self):
        test_coach.Dialog.setUp(self)
        self.when = date(2026, 12, 17)
        self.changes = self.db.total_changes
        env = patch.dict(os.environ, {"VT_QWEN_LOCAL": "1"})
        env.start()
        self.addCleanup(env.stop)
        deny = patch("ia_locale.http.client.HTTPConnection", side_effect=AssertionError("réseau inattendu"))
        deny.start()
        self.addCleanup(deny.stop)

    def tearDown(self):
        self.assertEqual(self.changes, self.db.total_changes)

    def ask(self, q):
        result = ia_locale.respond(self.db, {}, {"question": q, "context": self.context}, self.when)
        if not result.get("clarify"):
            self.context = result.get("context", {})
        return result["message"]

    def test_sequence(self):
        for question, wanted in [
            ("j'ai fait combien de ventes ses 3 derniers jours ?", "2 ventes"),
            ("combien de benef ?", "58,00 €"),
            ("et le ca ?", "130,00 €"),
            ("et ca me fait combien par vente ?", "65,00 €"),
            ("et en pourcentage ?", "72,5 %"),
            ("et le bénéfice par vente ?", "58,00 €")]:
            msg = self.ask(question)
            self.assertIn(wanted, msg)
            self.assertIn("15/12/2026", msg)

    def test_per_sale_keeps_the_metric(self):
        self.ask("mon bénéfice sur trois jours")
        self.assertIn("Bénéfice moyen par vente · 58,00 €", self.ask("et par vente ?"))
        self.assertIn("Panier moyen · 65,00 €", self.ask("et le panier moyen ?"))

    def test_spoken(self):
        self.assertIn("2 ventes", self.ask("cb de ventes sur les trois derniers jours ?"))
        self.assertIn("58,00 €", self.ask("et niveau benef ?"))
        self.assertIn("58,00 €", self.ask("il me reste combien dans la poche ?"))
        self.assertIn("80,00 €", self.ask("j’ai vendu pour combien hier ?"))
        self.assertIn("96,00 €", self.ask("c'est quoi mon benef ce mois ?"))
        self.assertIn("3 ventes", self.ask("combien de ventes depuis le 1er décembre ?"))
        self.assertIn("CA 50,00 €", self.ask("j'ai fait combien aujourd'hui ?"))

    def test_timeline(self):
        self.assertIn("2 ventes", self.ask("j'ai fait combien de ventes cette semaine ?"))
        self.assertIn("07/12/2026", self.ask("et la semaine d'avant ?"))
        msg = self.ask("combien de benef sur les deux ?")
        self.assertIn("58,00 €", msg)
        self.assertIn("07/12/2026 au 17/12/2026", msg)
        self.assertIn("3 ventes", self.ask("mes ventes ce mois"))
        self.assertIn("1 vente", self.ask("et le mois dernier ?"))
        self.assertIn("310,00 €", self.ask("combien de CA sur les deux ?"))

    def test_monthly(self):
        msg = self.ask("ca me fait combien de benef par mois avec vinted")
        self.assertIn("12/2026 en cours · 96,00 €", msg)
        self.assertIn("1 coût(s) inconnu(s)", msg)
        self.assertIn("Moyenne sur 1 mois terminé(s) · 68,00 €", msg)
        self.assertIn("11/2026 · 80,00 €", self.ask("et le CA ?"))

    def test_projection(self):
        self.assertIn("230,00 €", self.ask("je suis à combien de ca ce mois ci ?"))
        self.assertIn("419,41 €", self.ask("et si je continue comme ca je finis le mois a combien ?"))
        self.assertIn("0,00 €", self.ask("combien j'ai dépensé en boost ce mois ?"))

    def test_compare_spoken(self):
        self.ask("mes ventes sur les trois derniers jours")
        self.assertIn("2 contre 0 (+2)", self.ask("et comparé aux 3 jours d'avant ?"))
        self.assertIn("même durée", self.ask("comparé aux 7 jours d’avant ?"))
        self.ask("combien de benef ?")
        self.assertIn("non comparable", self.ask("comparé aux trois jours d’avant ?"))

    def test_brand(self):
        self.assertIn("Nike · 58,00 €", self.ask("c'est quoi ma meilleure marque ?"))
        self.assertIn("Nike · 2 ventes", self.ask("et celle qui se vend le plus ?"))
        self.assertIn("58,00 €", self.ask("bénéfice Nike ce mois"))
        self.assertIn("96,00 €", self.ask("et pour toutes les marques ?"))
        self.assertNotIn("230,00 €", self.ask("mon ca avec adidas"))

    def test_sales_and_transfers(self):
        self.assertIn("ventes en attente ou des virements", self.ask("et combien j'ai en attente ?"))
        self.assertIn("0,00 €", self.ask("mes virements en attente"))

    def test_simulation(self):
        msg = self.ask("si j'achete à 90 et que je revends à 150 ca me fait combien de benef ?")
        self.assertIn("60,00 €", msg)
        self.assertIn("hors frais", msg)
        self.assertIn("54,75 €", self.ask("achat 90,50 €, revente 150 €, frais 4,75 €"))
        self.assertIn("maximum · 90,00 €", self.ask("je veux 60€ de bénéfice en revendant 150€, combien je peux mettre max ?"))
        self.assertIn("maximum · 85,00 €", self.ask("je veux 60€ de bénéfice en revendant 150€, frais 5€, combien mettre max ?"))
        self.assertIn("impossible", self.ask("je veux 160€ de bénéfice en revendant 150€, combien mettre max ?"))

    def test_amount_guardrails(self):
        for q in ["achat 90, revente 150, 5% de frais", "achat -20, revente 150",
                  "achat 90, revente 150 dollars", "achat 90 ou 80, revente 150",
                  "achat 90, revente 150, frais inconnus", "achat 90, revente 150, boost"]:
            self.assertIn("Précise les montants", self.ask(q), q)
        self.assertIn("lecture seule", self.ask("achète cette veste à 90, revente 150"))

    def test_model_check(self):
        def answer(intent, scope="standard"):
            return dict(intent=intent, scope=scope, mode="simple")
        plans = [answer("sales"), answer("profit"), answer("revenue"), answer("stock"), answer("profit","classement")]
        with patch("builtins.print") as output, patch("ia_locale.classify", side_effect=plans):
            self.assertTrue(ia_locale.check_language())
            self.assertIn("5/5", output.call_args.args[0])
        with patch("builtins.print"), patch("ia_locale.classify", return_value=answer("sales")):
            self.assertFalse(ia_locale.check_language())
        with patch("builtins.print"), patch("ia_locale.classify", return_value=None):
            self.assertIsNone(ia_locale.check_language())
