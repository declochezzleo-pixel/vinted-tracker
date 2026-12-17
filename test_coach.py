import sqlite3
import unittest
from unittest.mock import patch
import carnet
import coach


class Dialogue(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        carnet.ensure(self.db)
        self.db.executemany("""INSERT INTO carnet_items
            (id,name,buy_price,buy_unknown,sale_price,fees,status,added_at,sold_at,boost_mode,updated_at)
            VALUES (?, 'Veste', ?, ?, 100, 5, 'vendu', '2026-10-12', ?, 'aucun', '2026-12-17')""",
            [('1',45,0,'2026-12-16'), ('2',45,0,'2026-11-16'),('3',45,0,'2026-11-15'),('4',None,1,'2026-12-02')])

    def ask(self,text,last=None):
        data = {k:v for k,v in (last or {}).items() if k in ('topic','period','context')}
        with patch.object(carnet,'today',return_value='2026-12-17'):
            return coach.respond(self.db,{},dict(question=text,**data))

    def test_goal_dialogue(self):
        plan=self.ask('comment faire 3000 euros')
        self.assertIn('28 ventes',plan['message'])
        self.assertIn('59 ventes',plan['message'])
        self.assertIn('exclue',plan['message'])
        profit=self.ask('et en bénéfice ?',plan)
        self.assertNotIn('Chiffre d’affaires',profit['message'])
        month=self.ask('sur 30 jours',profit)
        self.assertIn('60 ventes',month['message'])
        self.assertEqual(self.ask('et 2k ?',month)['context']['goal'],200000)

    def test_period_after_goal(self):
        msg=self.ask("Combien j’ai fait hier ?", self.ask("Comment faire 3 000 € ?"))["message"]
        self.assertIn("100,00 €",msg)
        self.assertNotIn("Objectif",msg)

    def test_ambiguous_value(self):
        self.assertNotIn('context',self.ask("Comment faire 2000 ou 3000 € ?"))
        self.assertIsNone(coach.amount("100 dollars"))

    def test_unreliable_model(self):
        with patch.object(coach.model,'generate',return_value="Tu as gagné 2456 €"):
            self.assertNotIn('2456',self.ask("Comment améliorer mes photos ?")['message'])
        with patch.object(coach.model,'route',return_value=''):
            self.assertIn('Bénéfice',self.ask('mon bilan')['message'])

    def test_change_price(self):
        quote=self.ask("j’achète 40 balles, je revends 90, il me reste quoi ?")
        self.assertIn("50,00 €",quote["message"])
        lower=self.ask("et si je le lâche à 75 ?",quote)
        self.assertIn("35,00 €",lower["message"])
        fee=self.ask("et avec 6 de frais ?",lower)
        self.assertIn("29,00 €",fee["message"])
        self.assertEqual(self.ask("comment faire 3000 euros",fee)["topic"],"objectif")

    def test_reverse_price(self):
        self.assertIn("52,00 €",self.ask("Revente 90 €, frais 8 €, bénéfice visé 30 €")["message"])
        self.assertIn("70,50 €",self.ask("Achat 40,50 € et 30 € de bénéfice")["message"])
        partial=self.ask("Achat 40 €")
        self.assertIn("revendre",partial["message"])
        self.assertIn("Perte par pièce · 5,00 €",self.ask("35",partial)["message"])
        self.assertNotIn("context",self.ask("Achat 55 €, revente 120 €, 5% de frais"))

    def test_month(self):
        last=self.ask("Combien de chiffre d’affaires en novembre ?")
        self.assertIn("200,00 €",last["message"])
        self.assertIn("100,00 €",last["message"])
        self.assertIn("01/11/26",self.ask("et ma marge ?",last)["message"])
        self.assertIn("tous leurs coûts",self.ask("compare novembre et décembre")["message"])

    def test_model_only_selects_labels(self):
        import simulation
        with patch.object(coach.model,"generate",return_value="buy,sale"):
            ans=simulation.interpret("35 puis 70",coach.MONEY,None)
            self.assertIn("35,00 €",ans["message"])
        with patch.object(coach.model,"generate",return_value="buy,9999"):
            self.assertIsNone(simulation.interpret("35 puis 70",coach.MONEY,None))

    def test_page(self):
        with patch.object(coach.model,"generate",return_value="Publie ton stock.") as gen:
            response=coach.respond(self.db,{},dict(question="Que faire ici ?",page="/dashboard"))
        self.assertIn("Carnet",gen.call_args.args[1])
        self.assertIn("Données consultées",response["message"])
        self.assertTrue(response["ai"])
        self.assertEqual(coach.workspace.page_name("https://test.invalid"),"/")

    def test_description(self):
        request=self.ask("Aide-moi à écrire une annonce pour une parka vintage")
        self.assertIn("état réel", request["message"])
        reply=self.ask("Taille L, usure sur la manche",request)
        self.assertIn("Parka vintage",reply["message"])
        self.assertIn("usure sur la manche",reply["message"])

    def test_local_advice_refuses_fabricated_income(self):
        with patch.object(coach.model,'generate',return_value="Tu as gagné 8276 €"):
            self.assertNotIn("8276",self.ask("Que faire ici ?")["message"])

    def test_change_subject(self):
        with patch.object(coach.model,'generate',return_value="Montre aussi les coutures.") as gen:
            coach.respond(self.db,{},dict(question="Quelles photos prendre pour une veste en cuir ?",history=["Bilan du mois → 235 €"]))
            self.assertNotIn("235",gen.call_args.args[1])
            coach.respond(self.db,{},dict(question="Et pour une veste, quelles photos ?",history=["Quel fond pour les photos ?"]))
            self.assertIn("Quel fond",gen.call_args.args[1])
