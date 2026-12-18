"""Conversations en français, sur un carnet isolé et sans achat."""
import io
import json
import os
import tempfile
import unittest
from datetime import date
from email.message import Message
from unittest.mock import Mock, patch

import carnet
import coach
import tracker
from lancer_copilote import CopilotHandler, server


class Dialog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for key in ("DB_PATH","CONFIG_PATH"):
            p=patch.object(tracker,key,os.path.join(temp.name,key))
            p.start()
            self.addCleanup(p.stop)
        self.db=tracker.db()
        self.addCleanup(self.db.close)
        for name,cost,sale,when in [("Nike",10,80,"2026-11-30"),("Barbour",60,100,"2026-12-01"),
                                     ("Nike",20,80,"2026-12-16"),("Nike",None,50,"2026-12-17"),
                                     ("Filson",42,None,None)]:
            carnet.save_item(self.db,dict(name="Veste",brand=name,buy_price=cost,buy_unknown=int(cost is None),
                sale_price=sale,sold_at=when,added_at=when or "2026-12-14",fees=2,boost_mode="aucun"))
        self.context={}

    def ask(self,text,article=None):
        data=coach.respond(self.db,{},dict(question=text,context=self.context,article=article),
                           today=date(2026,12,17))
        if not data.get("clarify"):
            self.context=data.get("context",{})
        return data["message"]

    def test_follow_up(self):
        self.assertIn("2 ventes",self.ask("j'ai fait combien de ventes ses 3 derniers jours ?"))
        msg=self.ask("combien de benef dcp ?")
        self.assertIn("58,00 €",msg)
        self.assertIn("15/12/2026",msg)
        self.assertIn("coût inconnu",msg)
        self.assertNotIn("Panier",msg)
        self.assertIn("72,5 %",self.ask("non mais par rapport au CA pas par rapport à M-1"))
        self.assertIn("72,5 %",self.ask("et hier ?"))

    def test_brand(self):
        self.assertIn("230,00 €",self.ask("mon ca ce mois"))
        self.assertIn("130,00 €",self.ask("et pour Nike ?"))
        self.assertIn("58,00 €",self.ask("et en bénéfice"))
        self.assertIn("68,00 €",self.ask("et le mois dernier"))
        self.assertIn("38,00 €",self.ask("et Barbour en décembre ?"))

    def test_dates(self):
        self.assertIn("80,00 €", self.ask("Chiffre d'affaires novembre 2026"))
        self.assertIn("130,00 €",self.ask("mon CA du 15 au 17 décembre 2026"))
        self.assertIn("80,00 €",self.ask("mon CA hier"))
        self.assertIn("Aucune vente",self.ask("et avant hier ?"))
        self.assertIn("indéterminé",self.ask("bénéfice ajd"))
        self.assertIn("n’existe pas",self.ask("mon CA le 31 novembre"))

    def test_unknown(self):
        for question in ("mon CA avec Adidas","temps demain", "combien de ventes en 2025",
                         "combien de benef si je vends tout mon stock","ma marge après impôts",
                         "mon CA pour les pulls"):
            msg=self.ask(question)
            self.assertNotIn("230,00",msg)
            self.assertNotIn("96,00",msg)

    def test_topic_switch(self):
        self.assertIn("80,00 €",self.ask("mon CA hier",30))
        self.assertIn("42,00 €",self.ask("et mon stock ?"))
        self.assertIn("230,00 €",self.ask("mon chiffre d'affaires"))
        self.assertIn("Aucune vente",self.ask("mes ventes avant hier"))
        self.assertIn("42,00 €",self.ask("combien à publier ?"))

    def test_sort(self):
        msg=self.ask("mes meilleures marques sur 30 jours")
        self.assertLess(msg.index("Nike"),msg.index("Barbour"))
        self.assertIn("68,00 €",self.ask("et M-1 ?"))

    def test_projection(self):
        self.assertIn("419,41 €", self.ask("projection de mon ca fin du mois"))
        self.assertNotIn("175,06 €",self.ask("projection de bénéfice fin de mois"))

    def test_no_write(self):
        before=self.db.total_changes
        for text in ("achète moi cette veste", "active auto buy", "supprime mon stock"):
            self.assertIn("lecture seule",self.ask(text))
        self.assertEqual(self.db.total_changes,before)

    def test_budget(self):
        self.assertIn("90,00 €",self.ask("Quelles pépites avec 90 € ?"))
        self.assertIn("60,00 €",self.ask("et avec 60 € ?"))
        self.assertIn("euros",self.ask("pépites avec 50 dollars"))

    def test_transfers(self):
        carnet.save_transfer(self.db,dict(amount=59,date="2026-12-14"))
        carnet.save_transfer(self.db,dict(amount=62,date="2026-12-01",received_at="2026-12-16"))
        self.assertIn("59,00 €",self.ask("mes virements en attente"))
        self.assertIn("62,00 €",self.ask("et les virements reçus hier ?"))

    def test_http(self):
        def post(q,context):
            h=object.__new__(CopilotHandler)
            h.path="/api/copilot"
            h.headers=Message()
            h.headers["Host"]=f"localhost:{server.PORT}"
            h.headers["Origin"]="http://"+h.headers["Host"]
            body=json.dumps(dict(question=q,context=context)).encode()
            h.headers["Content-Type"]="application/json"
            h.headers["Content-Length"]=str(len(body))
            h.rfile=io.BytesIO(body)
            h.send_json=Mock()
            h.do_POST()
            return h.send_json.call_args.args[0]
        with patch("coach.date",wraps=date) as clock:
            clock.today.return_value=date(2026,12,17)
            clock.min=date.min
            msg=post("mes ventes décembre 2026",{})
            self.assertIn("3 ventes",msg["message"])
            self.assertIn("96,00 €",post("et les bénéfices ?",msg["context"])["message"])
