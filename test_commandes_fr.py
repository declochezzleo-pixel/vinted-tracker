"""Vérifie les commandes et les questions sur des ventes isolées."""
from datetime import date
import unittest
from unittest.mock import patch
import os

import carnet
import ia_locale
import test_coach
import ui_dashboard
import ui_filtres


class Conversation(unittest.TestCase):
    def setUp(self):
        test_coach.Dialog.setUp(self)
        for name,cost,price,when in [
            ("Blouson aviateur noir",80,135,"2026-12-10"),
            ("Blouson aviateur fauve",80,130,"2026-12-16"),
            ("Polaire montagnarde",90,150,"2026-11-22"),
            ("Manteau bleu",50,40,"2026-12-11"),
            ("Trench kaki",45,None,None)]:
            carnet.save_item(self.db,dict(name=name,brand="Atelier",buy_price=cost,
                sale_price=price,added_at="2026-11-11",sold_at=when,
                fees=7,boost_mode="reel",boost_paid=3))
        self.start=self.db.total_changes
        for stub in (patch.dict(os.environ, {"VT_QWEN_LOCAL":"1"}),
                     patch("ia_locale.classify",side_effect=AssertionError("appel modèle inattendu"))):
            stub.start()
            self.addCleanup(stub.stop)

    def tearDown(self):
        self.assertEqual(self.start,self.db.total_changes)

    def ask(self,q):
        self.out=ia_locale.respond(self.db,{},dict(question=q,context=self.context),date(2026,12,17))
        if not self.out.get("clarify"):
            self.context=self.out.get("context",{})
        return self.out["message"]

    def test_title_typo(self):
        msg=self.ask("la polaire montagnarde m'a rapporté combien ?")
        self.assertIn("50,00 €",msg)
        self.assertIn("11 jours",msg)
        msg=self.ask("la polaire montagnrde m'as rapporté combien ?")
        self.assertIn("titre proche",msg)
        self.assertIn("50,00 €",msg)
        self.assertIn("médiane",self.ask("ça fait pas énorme ?"))
        self.assertIn("75,00 €",self.ask("et si je l'avais vendue 175 euros ?"))
        self.assertIn("Achat 90,00 €",self.ask("je l'ai payé combien ?"))

    def test_pick(self):
        self.assertIn("De quelle pièce",self.ask("le blouson aviateur m'a rapporté combien ?"))
        self.assertEqual(len(self.out["options"]),2)
        self.assertIn("45,00 €",self.ask("la noire"))
        self.assertIn("33,3 %",self.ask("et en % ?"))
        self.assertIn("29 jours",self.ask("et en combien de temps je l'ai vendu ?"))
        self.assertIn("40,00 €",self.ask("et le fauve ?"))
        self.assertIn("45,00 €",self.ask("N° 2"))

    def test_bad_match(self):
        self.assertIn("pas cette pièce",self.ask("la chapka jaune m'a rapporté combien ?"))
        self.assertIn("identifier",self.ask("et en % ?"))
        self.assertIn("Polaire",self.ask("polaire montagnarde"))
        self.context["selected"]="inexistant"
        self.assertIn("n’est plus",self.ask("et la marge ?"))

    def test_reporting(self):
        msg=self.ask("donne moi les 3 articles qui me rapportent le plus ce mois")
        self.assertIn("135",self.ask("le deuxième"))
        self.assertIn("Meilleurs bénéfices",msg)
        self.assertIn("20,00 € perdus",self.ask("combien j'ai perdu sur les ventes à perte ?"))
        self.assertIn("45,00 € immobilisés",self.ask("j'ai combien de stock qui dort depuis plus de 30 jours ?"))
        self.assertIn("Pas encore vendu",self.ask("le premier"))

    def test_new_price(self):
        self.ask("si j'achète 90 et que je revends à 150 ça fait combien ?")
        self.assertIn("40,00 €",self.ask("et si je le vends 130 ?"))
        self.assertIn("35,00 €",self.ask("avec 5€ de frais ?"))
        self.assertIn("90,00 €",self.ask("je revends 150 €, je veux 60 € de bénéfice"))
        self.assertIn("85,00 €",self.ask("avec 5 € de frais ?"))

    def test_switch(self):
        self.assertIn("130,00 €",self.ask("mon ca nike"))
        self.assertIn("58,00 €",self.ask("non je voulais dire mon bénéfice"))
        self.assertIn("38,00 €",self.ask("non pas nike, barbour"))

    def test_switch_view(self):
        for command,view in [("Ouvre mes ventes","sales"),("Va sur Explorer","explore"),
                ("Ouvre mon stock","stock"),("Montre mes virements","transfers"),
                ("Ouvre les réglages","settings"),("ouvre le flux","feed")]:
            self.ask(command)
            self.assertEqual(self.out["action"],dict(kind="page",view=view))

    def test_spoken_requests(self):
        self.ask("Tu peux me faire un filtre parka sous soixante-dix euros ?")
        self.assertEqual(self.context["fields"],dict(search_text="parka",price_to="70"))
        self.ask("Je veux que tu ouvres mon stock")
        self.assertEqual(self.out["action"]["view"],"stock")
        self.ask("Peux-tu chercher un trench à moins de 65 euros ?")
        self.assertEqual(self.out["action"]["fields"]["budget"],"65")

    def test_find(self):
        self.ask("cherche une veste en cuir sous 90 € avec une marge de 25 €")
        self.assertEqual(self.out["action"],dict(kind="search",fields=dict(query="veste en cuir",budget="90",min_gain="25")))
        self.ask("budget 80")
        self.assertEqual(self.out["action"]["fields"]["budget"],"80")

    def test_filter(self):
        self.ask("crée-moi un filtre veste wax sous quatre-vingt-dix euros")
        self.assertNotIn("action",self.out)
        self.assertIn("80 €",self.ask("budget à 80"))
        self.ask("ouvre le formulaire")
        self.assertEqual(self.out["action"],dict(kind="filter",fields={"price_to":"80","search_text":"veste wax"}))

    def test_sale(self):
        self.ask("ajoute une vente manteau à 150 €, achat 90 €, frais 5 €")
        self.assertNotIn("action",self.out)
        self.ask("non mets la vente à 140")
        self.ask("sans boost")
        self.ask("ouvre le formulaire")
        self.assertEqual(self.out["action"],dict(kind="item",fields={"name":"Manteau","buy_price":"90",
              "fees":"5","sale_price":"140","sold_at":"2026-12-17","boost_mode":"aucun"}))

    def test_speech(self):
        self.ask("J'ai vendu un pull à cent cinquante euros hier")
        self.assertIn("90 €",self.ask("achat quatre-vingt-dix euros"))
        self.ask("avec cinq euros de frais")
        self.ask("marque Nike")
        fields=self.context["fields"]
        self.assertEqual(fields,dict(name="Pull",sale_price="150",sold_at="2026-12-16",buy_price="90",fees="5",brand="Nike"))
        self.assertIn("abandonné",self.ask("annule"))
        self.assertEqual({},self.context)

    def test_inventory(self):
        self.ask("ajoute une parka à mon stock à 90 €")
        self.assertEqual(self.context["fields"],dict(name="Parka",added_at="2026-12-17",buy_price="90"))
        self.ask("ajoute un virement de 50,50 euros hier")
        self.assertEqual(self.context["fields"],dict(amount="50.50",date="2026-12-16"))

    def test_duplicate(self):
        self.assertIn("doublon",self.ask("j'ai vendu un trench kaki à 60 €"))
        self.assertNotIn("action",self.out)

    def test_protected(self):
        for q in ["achète cette veste à 80 €","active auto buy","supprime le stock","désactive la sécurité"]:
            self.assertIn("lecture seule",self.ask(q))
            self.assertNotIn("action",self.out)
        for q in ["cherche un pull sous -50 €","ajoute une vente veste à 50 dollars",
                  "ajoute une vente pull à 35 € ou 50 €"]:
            self.ask(q)
            self.assertNotIn("action",self.out)
            self.assertNotEqual("brouillon",self.context.get("key"))

    def test_real_forms(self):
        html=ui_dashboard.page_dashboard(self.db,{},{"tab":"virements"})
        for key in ('id="additem"', 'id="itemform"', 'name="boost_mode"', 'action="/carnet/transfer"'):
            self.assertIn(key,html)
        html=ui_filtres.page_form(self.db,{})
        for key in ('id="ff"', 'name="editing"', 'name="search_text"', 'name="price_to"'):
            self.assertIn(key,html)
