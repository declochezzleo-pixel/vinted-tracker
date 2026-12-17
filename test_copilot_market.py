"""Questions libres et relances sur des observations synthétiques contrôlées."""
import sqlite3
import unittest
from unittest.mock import patch
from datetime import timedelta
import tracker
import carnet
import coach
import copilot_local
import copilot_research


class Questions(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        carnet.ensure(self.db)
        self.db.execute("""CREATE TABLE mk_sample (
             brand TEXT,kind TEXT, price REAL, seller_id INTEGER, st48 TEXT,first_seen TEXT)""")
        self.add("Écorce","pull",30,12)
        self.add("Lumière","doudoune",60,14)
        self.add("Lune","short",35,29)
        self.add("Biais","manteau",42,22,1)
        self.add("Trop peu","manteau",3,3)
        self.add("Retraits","manteau",40,0,status="gone")

    def add(self,brand,kind,n,k,vendors=12,status="active"):
        stamp=tracker.iso(tracker.now()-timedelta(days=4))
        self.db.executemany("INSERT INTO mk_sample VALUES (?,?,?,?,?,?)",
            [(brand,kind,65,i%vendors+1,"sold" if i<k else status,stamp) for i in range(n)])

    def ask(self,q,prior=None):
        data={k:v for k,v in (prior or {}).items() if k in ("topic","context","period")}
        with patch.object(copilot_local,"generate",side_effect=AssertionError("calcul local attendu")):
            return coach.respond(self.db,{},dict(question=q,**data))

    def test_select_and_follow(self):
        answer=self.ask("meilleur marque pour vendre")
        self.assertEqual(answer["context"]["focus"],"Lune")
        self.assertNotIn("Biais",answer["message"])
        winter=self.ask("quel vêtement se vend le mieux pour l'hiver ?",answer)
        self.assertEqual(winter["context"]["focus"],"pull")
        self.assertIn("12/30",winter["message"])
        for text in ["oui ais meilleur categorie","lauqlele","et donc laquelle ?"]:
            winter=self.ask(text,winter)
            self.assertEqual(winter["context"]["focus"],"pull")
            self.assertNotIn("short",winter["message"])
        alt=self.ask("Une autre piste",winter)
        self.assertEqual(alt["context"]["focus"],"doudoune")
        self.assertIn("Wilson",self.ask("Pourquoi ce choix ?",alt)["message"])

    def test_only_requested(self):
        self.assertNotIn("Lune",self.ask("Écorce ou Lumière ?")["message"])
        self.assertNotIn("short",self.ask("compare les pulls et les doudounes")["message"])
        self.assertNotIn("Lune",self.ask("meilleur marque de niche")["message"])
        self.assertIn("Aucune niche",self.ask("meilleur marque de niche")["message"])
        self.assertNotEqual(self.ask("Mes meilleures marques sur 30 jours")["topic"],"marche")

    def test_new_data(self):
        self.db.execute("DELETE FROM mk_sample")
        self.assertIn("insuffisant",self.ask("meilleure catégorie")["message"])
        self.add("Autre","manteau",100,34)
        self.assertIn("34/100",self.ask("meilleure catégorie")["message"])

    def test_plan(self):
        with patch.object(copilot_local,"generate",return_value='{"source":"delete","complement":"stock"}'):
            self.assertFalse(copilot_local.plan("supprime les filtres"))
        with patch.object(copilot_local,"generate",return_value='{"source":"attente","complement":"stock","operation":"mesurer"}'):
            result=coach.respond(self.db,{},dict(question="Où en sont les virements et le dressing ?"))
            self.assertIn("Stock actuel",result["message"])
            self.assertIn("Virements",result["message"])
        with patch.object(copilot_local,"generate",return_value='{"source":"conseil","operation":"preciser"}'):
            self.assertEqual(coach.respond(self.db,{},dict(question="Alors ça donne quoi ?"))["topic"],"precision")

    def test_title_inference_is_separate_and_read_only(self):
        day=carnet.today()
        self.db.execute("CREATE TABLE ref_labels (name TEXT,kind TEXT,n INTEGER)")
        self.db.executemany("INSERT INTO ref_labels VALUES (?,'brand',10)",[("Schott",),("Lacoste",)])
        self.db.executemany("""INSERT INTO carnet_items
            (id,name,buy_price,buy_unknown,sale_price,fees,status,added_at,sold_at,boost_mode,updated_at)
            VALUES (?,?,20,0,70,0,'vendu',?,?,'aucun',?)""",
            [(str(j),t,day,day,day) for j,t in enumerate(("Schott noir","Schott Lacoste","Style Schott","Veste cuir"))])
        result=self.ask("Mes meilleures marques ce mois")["message"]
        self.assertIn("probable",result)
        self.assertIn("Schott · 50,00 €",result)
        self.assertIn("3 vente(s) exclue",result)
        self.assertEqual(self.db.execute("SELECT COUNT(brand) FROM carnet_items").fetchone()[0],0)
