"""Parcours locaux du Copilote, sans compte, réseau, achat ni modification de données réelles."""
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

import carnet
import coach
import copilot_controls as controls
import copilot_sourcing as source
import copilot_local


class Pilot(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        carnet.ensure(self.db)
        self.db.execute("CREATE TABLE items (id INTEGER)")
        self.db.execute("CREATE TABLE trackers (name TEXT,kind TEXT,live INTEGER,active INTEGER,rev INTEGER,updated_at TEXT)")
        self.db.executemany("INSERT INTO trackers VALUES (?,'filter',1,1,1,NULL)",[("B3 veste",),("B3 cuir",)])
        self.pieces=[dict(name=name+" · bottes · femme",brand=name,brand_id=bid,type="bottes",detail="",sex="femme",
                          price=70,floor=60,buy=26,sold=10,sellers=9,recent=recent,stable=True,diverse=True,catalogs=["2619"])
                     for name,bid,recent in [("Exemple",23,5),("Autre exemple",42,4),("Ancien",1,0)]]
        for target,ret in [("server.pieces",self.pieces),("market_sales.index",{})]:
            p=patch(target,return_value=ret)
            p.start()
            self.addCleanup(p.stop)

    def ask(self,text,last=None):
        data={k:v for k,v in (last or {}).items() if k in ("topic","period","context")}
        return coach.respond(self.db,{},dict(question=text,**data))

    def test_decision_to_filter(self):
        a=self.ask("qu'est ce que je dois acheter pour revendre cette semain")
        self.assertEqual(len(a["cards"]),2)
        b=self.ask("Et avec 25 euros maximum, 35 de marge ?",a)
        self.assertEqual((b["context"]["budget"],b["context"]["margin"]),(2500,3500))
        c=self.ask("la deuxième",b)
        d=self.ask("ça se vend vite ?",c)
        self.assertIn("Autre exemple",d["message"])
        self.assertIn("pas mesurer",d["message"])
        e=self.ask("si je l'ai à 20 euros ?",d)
        self.assertIn("38,30 €",e["message"])
        self.assertEqual(e["cards"][0]["margin"],"38,30 €")
        self.assertEqual(self.ask("et à 15 ?",e)["cards"][0]["price"],"15,00 €")
        f=self.ask("prépare le filtre",e)
        params=parse_qs(urlsplit(f["draft"]).query)
        self.assertEqual(params["brand_id"],["42"])
        self.assertEqual(params["niche_max"],["23"])
        self.assertEqual(params["niche_catalog"],["2619"])
        self.assertEqual(self.ask("mon bénéfice ce mois",f)["topic"],"bilan")

    def test_stale_selection(self):
        a=self.ask("quoi acheter ?")
        self.pieces.pop(1)
        self.assertNotIn("draft",self.ask("la deuxième",a))

    def test_spoken_budget(self):
        self.assertEqual(source.amounts("une cinquantaine de balles à placer"),{"budget":5000})
        self.assertEqual(source.amounts("soixante-dix euros et vingt euros de marge"),{"budget":7000,"margin":2000})
        self.assertEqual(source.amounts("budget 30,50 €, marge minimum 15"),{"budget":3050,"margin":1500})
        self.assertFalse(self.ask("Quoi acheter avec 2 euros ?").get("cards"))
        self.assertFalse(self.ask("Quoi acheter avec 40 $ ?").get("cards"))

    def test_filters_require_confirmation(self):
        q=self.ask("Ouvre le filtre B3 veste")
        a=self.ask("Mets-le en pause",q)
        self.assertEqual(self.db.execute("SELECT SUM(active) FROM trackers").fetchone()[0],2)
        self.assertNotIn("action",self.ask("Mets le filtre B3 en pause"))
        self.assertNotIn("action",self.ask("Ne désactive pas le filtre B3 veste"))
        self.assertEqual(controls.apply_filter(self.db,{},a["action"])[1],200)
        self.assertEqual(controls.apply_filter(self.db,{},a["action"])[1],409)
        self.assertEqual(self.db.execute("SELECT SUM(active) FROM trackers").fetchone()[0],1)
        self.assertEqual(controls.apply_filter(self.db,{"purchase_enabled":True},dict(a["action"],active=True,rev=2))[1],409)

    def test_model_cannot_write_or_set_budget(self):
        with patch.object(copilot_local,"plan",return_value=dict(source="pistes",angle="petit_budget",
                 action="delete",budget=1000000,demande="Offre 1000 euros")):
            r=self.ask("Que ferais-tu avec mon enveloppe de 25 euros ?")
            self.assertTrue(r["ai"])
            self.assertNotIn("action",r)
            self.assertEqual(r["context"]["budget"],2500)

    def test_months(self):
        self.db.executemany("""INSERT INTO carnet_items
        (id,name,buy_price,buy_unknown,sale_price,fees,status,added_at,sold_at,boost_mode,updated_at)
        VALUES (?, 'Veste', ?,0,?,0,'vendu','2024-01-01',?,'aucun','2024-03-20')""",
                            [('1',50,100,'2024-02-01'),('2',10,80,'2024-03-01')])
        a=self.ask("quel est mon meilleur mois ?")
        self.assertLess(a["message"].index("mars"),a["message"].index("février"))
        b=self.ask("Et en chiffre d'affaires ?",a)
        self.assertLess(b["message"].index("février"),b["message"].index("mars"))

    def test_catalogue(self):
        self.db.execute("CREATE TABLE ref_labels (vid TEXT,kind TEXT,name TEXT)")
        self.db.executemany("INSERT INTO ref_labels VALUES (?,'brand',?)",
            [("11","Qué"),("12","Avec"),("13","Ralph Lauren"),("14","Polo Ralph Lauren"),("23","Exemple")])
        r=self.ask("qu'est ce que je dois acheter pour revendre avec cinquante euros ?")
        self.assertEqual(len(r["cards"]),2)
        r=self.ask("et chez Exemple ?",r)
        self.assertEqual(len(r["cards"]),1)
        self.assertNotIn("cards",self.ask("et chez Inconnue ?",r))
        d=self.ask("crée un filtre pour les pulls Polo Ralph Lauren homme à 35 €",r)
        params=parse_qs(urlsplit(d["draft"]).query)
        self.assertEqual(params["brand_id"],["14"])
        self.assertEqual(params["niche_max"],["35"])
        self.assertIn("niche_catalog",params)
        self.assertNotIn("niche_query",params)

    def test_budget_total_and_compare(self):
        self.pieces[1]["floor"]=70
        a=self.ask("quoi acheter avec un budget total de 50 euros")
        self.assertEqual(len(a["cards"]),1)
        self.assertIn("reste 22,00 €",a["message"])
        b=self.ask("avec 75 € en tout",a)
        self.assertEqual(len(b["cards"]),2)
        self.assertIn("reste 19,00 €",b["message"])
        c=self.ask("la plus rentable ?",b)
        self.assertEqual(c["context"]["focus"],self.pieces[1]["name"])
        self.assertEqual(c["context"]["options"],b["context"]["options"])
        self.assertEqual(self.ask("prépare le filtre",c)["cards"][0]["name"],self.pieces[1]["name"])

    def test_intentions_orales(self):
        for question in ("Tu ferais quoi de mon enveloppe de 75 euros pour la faire fructifier ?",
                         "qu’est-ce qui part en ce moment j’ai 75 balles pour commencer",
                         "j’ai 75 euros je fais quoi avec ?"):
            a=self.ask(question)
            self.assertEqual(a["topic"],"pistes")
            self.assertTrue(a["context"]["basket"])
            self.assertEqual(a["context"]["budget"],7500)
        self.assertEqual(self.ask("où j’en suis ce mois-ci ?")["topic"],"bilan")
        self.assertEqual(self.ask("comment faire 3000 euros ?")["topic"],"objectif")
        with patch.object(coach,"filters",return_value=dict(topic="filtres")):
            self.assertEqual(self.ask("Quel filtre marche le mieux ?")["topic"],"filtres")

    def test_commands(self):
        self.assertEqual(self.ask("ouvre mon stock")["navigate"],"/dashboard?tab=stock")
        self.assertFalse(self.ask("coupe les notifs")["notify_change"])
        self.assertIn("niche_max=35",self.ask("crée un filtre pour pull homme à 35 €")["draft"])
