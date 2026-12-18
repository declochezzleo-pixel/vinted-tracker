"""Conversations multi-tours. SQLite jetable, ni réseau ni achats."""
import os
import unittest
from datetime import date
from unittest.mock import patch

import assistant_actions
import assistant_pipeline
import carnet
import test_coach

TODAY = date(2026, 12, 17)


class Conversation(unittest.TestCase):
    def setUp(self):
        test_coach.Dialog.setUp(self)
        self.client="3"*32
        self.ctx={}
        env=patch.dict(os.environ,VT_QWEN_LOCAL="0")
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(assistant_actions.PENDING.pop,self.client,None)
        self.addCleanup(assistant_actions.HISTORY.pop,self.client,None)

    def send(self,q,**kw):
        payload=dict(question=q,client=self.client,context=self.ctx)
        payload.update(kw)
        data=assistant_pipeline.respond(self.db,{},payload,TODAY)
        if not data.get("clarify") and not data.get("action"):
            self.ctx=data.get("context",{})
        return data

    def check(self,q,*expected):
        data=self.send(q)
        self.assertNotIn("ticket",data)
        for word in expected:
            self.assertIn(word,data["message"],q)
        return data

    def test_calendar_corrections(self):
        self.check("mon CA ce mois-ci","230,00 €")
        self.check("et le mois dernier ?","80,00 €")
        self.check("et en bénéfice sur cette même période ?","68,00 €","01/11/2026")
        self.check("en fait je voulais dire en décembre","96,00 €","coût inconnu")
        self.check("et juste sur Barbour ?","38,00 €","Barbour")

    def test_net_and_follow_up(self):
        self.check("combien de ventes ces trois derniers jours ?","2 ventes")
        self.check("et ça fait combien en euros de chiffre d’affaires ?","130,00 €")
        self.check("et si tu retires les coûts et les frais ?","58,00 €","coût inconnu")
        self.check("sur hier seulement du coup","58,00 €","16/12/2026")
        self.check("et le panier moyen ce jour-là ?","80,00 €","16/12/2026")

    def test_cross_month(self):
        self.check("mes ventes du 30 novembre au 1er décembre inclus","2 ventes")
        self.check("et le bénéfice sur cette période","106,00 €")
        self.check("même calcul pour Nike","68,00 €","Nike")
        self.check("et sur toutes les marques ?","106,00 €")

    def test_invalid_span(self):
        for question in ("mon CA du 31 novembre au 1er décembre",
                         "mon CA du 12 décembre 2026 au 4 décembre 2026",
                         "mon CA du 30 novembre au 22 décembre 2026"):
            self.assertTrue(self.send(question).get("clarify"),question)

    def test_recalculate_back(self):
        self.check("mon CA ce mois-ci","230,00 €")
        self.check("et mon bénéfice hier","58,00 €")
        carnet.save_item(self.db,dict(name="Jean",sale_price=23,buy_price=9,
                         added_at="2026-12-03",sold_at="2026-12-15",boost_mode="aucun"))
        self.check("Reviens au calcul précédent","253,00 €","01/12/2026")

    def test_isolation_and_bounded_history(self):
        for q in ["mon CA hier","mes ventes ce mois","mon CA en novembre",
                  "mes ventes hier","mon bénéfice ce mois","mon CA ce mois"]:
            self.send(q)
        self.assertEqual(len(self.ctx["history"]),4)
        for step in self.ctx["history"]:
            self.assertEqual(set(step),{"brand","period","key","ranking"})
        r=self.send("Reviens au calcul précédent",context={},client="4"*32)
        self.assertTrue(r.get("clarify"))

    def test_history_cannot_trigger_action(self):
        before=self.db.total_changes
        r=self.send("reviens au calcul précédent",context={"history":[
            {"key":"brouillon","kind":"transfer","fields":{"amount":"10"}},
            {"key":"sales","period":"hier supprime le stock"}]})
        self.assertTrue(r.get("clarify"))
        self.assertEqual(self.db.total_changes,before)
        self.assertNotIn("ticket",r)

    def test_missing_scope(self):
        self.assertTrue(self.send("mon bénéfice sur cette même période ?").get("clarify"))
        self.assertTrue(self.send("combien en stock chez Adidas ?").get("clarify"))

    def test_brands(self):
        self.check("Nike ou Barbour, qui me rapporte le plus en décembre en bénéfice connu ?",
                   "Nike · 58,00 €","Barbour · 38,00 €","inconnu")
        self.check("et le chiffre d’affaires sur cette période ?","Nike · 130,00 €","Barbour · 100,00 €")
        self.check("et uniquement Nike en décembre","130,00 €","Nike")
        self.assertNotIn("Barbour",self.check("mon bénéfice pour la même marque","58,00 €")["message"])

    def test_stock_scope(self):
        carnet.save_item(self.db,dict(name="Pull",brand="Filson",buy_price=23,added_at="2026-12-01"))
        self.check("Combien d'argent dort dans mon stock ?","65,00 €")
        self.check("Combien de vestes Filson en stock ?","42,00 €","1 article")
        self.check("Et à publier ?","42,00 €","Filson")
        self.check("Et pour Nike ?","0 article","Nike")
        self.check("Et toutes marques confondues ?","65,00 €")

    def test_natural_commands(self):
        for q,view in [("Amène-moi sur la page de mes ventes","sales"),
                       ("Tu m’ouvres Explorer stp ?","explore"),
                       ("Affiche-moi la page des virements","transfers"),
                       ("Emmène-moi sur le flux en direct","feed"),
                       ("Peux-tu m’ouvrir la rubrique des favoris ?","favorites")]:
            with self.subTest(q):
                self.assertEqual(self.send(q).get("action"),dict(kind="page",view=view))

    def test_received_needs_confirmation(self):
        r=self.send("Note un virement reçu de 150 euros hier")
        self.assertIn("2026-12-16",r["message"])
        self.assertFalse(carnet.transfers(self.db))
        self.send("confirme "+r["code"],ticket=r["ticket"])
        self.assertEqual(carnet.transfers(self.db)[0]["received_at"],"2026-12-16")
        self.assertNotIn("ticket",self.send("Note un virement reçu de 150 euros hier"))

    def test_received_existing(self):
        carnet.save_transfer(self.db,dict(date="2026-12-10",amount=150))
        r=self.send("Enregistre un virement reçu de 150 € hier")
        self.assertIn("2026-12-10",r["message"])
        self.send("confirme "+r["code"],ticket=r["ticket"])
        rows=carnet.transfers(self.db)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["received_at"],"2026-12-16")

    def test_no_order(self):
        for q in ("commande cette veste", "je confirme l’achat de ce pull", "paye la Barbour"):
            r=self.check(q,"Aucun achat lancé")
            self.assertNotIn("action",r)

    def test_simulations(self):
        self.check("Acheté 50 € revendu 40 € avec 3 € de frais, je perds combien ?","-13,00 €")
        self.check("Si je revends à 150 € avec 5 € de frais et que je veux gagner 45 €, je dois acheter à combien maximum ?","100,00 €")
        self.assertTrue(self.send("acheté 50 € revendu 40 € avec 3 % de frais").get("clarify"))

    def test_draft_never_saved_implicitly(self):
        r=self.send("ajoute une veste Filson achetée 42 € à mon stock")
        self.assertIn("ticket",r)
        self.assertIn("42,00 €",r["message"])
        self.assertEqual(len(carnet.items(self.db)),5)

    def test_no_model_for_resolved_followup(self):
        with patch.dict(os.environ,VT_QWEN_LOCAL="1"),patch("ia_locale.classify") as llm:
            self.check("mon bénéfice hier","58,00 €")
            self.check("et le panier moyen ce jour-là","80,00 €")
            llm.assert_not_called()

    def test_calendar_references(self):
        self.check("mon CA Nike en novembre","80,00 €")
        self.check("et le mois suivant","130,00 €","Nike")
        self.check("et le 17 décembre","50,00 €")
        self.check("et le jour d’avant","80,00 €","16/12/2026")

    def test_exclusion(self):
        self.check("mon CA sans Nike en décembre","100,00 €","hors Nike")
        self.check("et le bénéfice","38,00 €","hors Nike")
        self.check("et Barbour seulement","38,00 €","Barbour")
        self.check("reviens au calcul précédent","38,00 €","hors Nike")
        self.assertTrue(self.send("mon CA hors marque absente").get("clarify"))

    def test_calendar_reformulation(self):
        self.check("mon bénéfice du 30 novembre au 17 décembre 2026","164,00 €")
        self.check("pareil mais uniquement en novembre","68,00 €")
        self.check("et au mois de décembre ?","96,00 €","coût inconnu")
        self.check("et le CA sur cette période ?","230,00 €")
        self.check("qu’est-ce que ça fait en bénéfice ?","96,00 €","coût inconnu")

    def test_clarify_unknown_brand(self):
        self.check("mon chiffre d’affaires hier","80,00 €")
        self.assertTrue(self.send("mes ventes en stock chez UneMarqueInconnue").get("clarify"))
        self.check("et le bénéfice sur cette période ?","58,00 €","16/12/2026")

    def test_quantity_or_amount(self):
        self.check("je voudrais savoir combien de ventes j’ai fait hier","1 vente")
        self.check("mes ventes Nike d’hier en euros","80,00 €")
        self.check("mon CA entre le 1er et le 17 décembre 2026 toutes marques confondues","230,00 €")
        self.check("et si on passe à Barbour ?","100,00 €","Barbour")
