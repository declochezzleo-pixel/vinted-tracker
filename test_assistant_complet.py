"""Régressions sur une base jetable, réseau et modèles remplacés par des doublures."""
import base64
import io
import json
import os
import unittest
from datetime import date
from email.message import Message
from unittest.mock import patch, Mock

import analyste_local
import assistant_actions as actions
import assistant_pipeline as pipeline
import carnet
import filtres
import ia_locale
import test_coach
import tracker
import vision_locale
from lancer_copilote import CopilotHandler, server

TODAY=date(2026,12,17)


class Assistant(unittest.TestCase):
    def setUp(self):
        test_coach.Dialog.setUp(self)
        self.client="a"*32
        self.last={}
        self.env=patch.dict(os.environ,{"VT_QWEN_LOCAL":"0","VT_VISION_READY":"0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.io=patch("http.client.HTTPConnection")
        self.http=self.io.start()
        self.addCleanup(self.io.stop)
        actions.HISTORY.clear()
        actions.PENDING.clear()
        tracker.save_config({"notifications":True,"purchase_enabled":False})
        self.addCleanup(actions.PENDING.clear)
        self.addCleanup(actions.HISTORY.clear)

    def send(self,q,**extra):
        payload=dict(question=q,client=self.client,context=self.last.get("context",{}),ticket=self.last.get("ticket"))
        payload.update(extra)
        result=pipeline.respond(self.db,tracker.load_config(),payload,TODAY)
        if not result.get("keep"):
            self.last=result
        return result

    def commit(self,q):
        offer=self.send(q)
        self.assertIn("ticket",offer,offer["message"])
        result=self.send("confirme "+offer["code"])
        self.assertRegex(result["message"],"vérifié")
        return result

    def test_explicit_and_once(self):
        offer=self.send("ajoute une vente pantalon à 120 €, achat 80 €, frais 4 €")
        self.assertEqual(len(carnet.items(self.db)),5)
        self.assertTrue(self.send("oui")["keep"])
        wrong="1111" if offer["code"]!="1111" else "2222"
        self.assertTrue(self.send("confirme "+wrong)["keep"])
        self.assertEqual(len(carnet.items(self.db)),5)
        good=self.send("je confirme "+" ".join(offer["code"]),context={"fields":{"sale_price":"99999"}})
        self.assertIn("vérifié",good["message"])
        self.assertNotIn("vérifié",self.send("confirme "+offer["code"],ticket=offer["ticket"])["message"])
        self.assertEqual(len(carnet.items(self.db)),6)
        row=next(i for i in carnet.items(self.db) if i["name"]=="Pantalon")
        self.assertEqual(row["sale_price"],120)
        self.assertEqual(row["fees"],4)
        self.commit("annule la dernière modification")
        self.assertEqual(len(carnet.items(self.db)),5)

    def test_correction(self):
        first=self.send("ajoute au stock un polo à 35 €")
        second=self.send("mets le prix d’achat à 30")
        self.assertNotEqual(first["ticket"],second["ticket"])
        self.assertNotIn("vérifié",self.send("confirme "+first["code"],ticket=first["ticket"])["message"])
        self.assertEqual(len(carnet.items(self.db)),5)
        self.send("confirme "+second["code"],ticket=second["ticket"])
        self.assertEqual(next(r for r in carnet.items(self.db) if r["name"]=="Polo")["buy_price"],30)

    def test_sessions_and_expiry(self):
        a=self.send("ajoute un virement de 50 €")
        self.send("confirme "+a["code"],client="b"*32)
        self.assertFalse(carnet.transfers(self.db))
        with patch("assistant_actions.time.monotonic",return_value=10**14):
            self.send("confirme "+a["code"],ticket=a["ticket"])
        self.assertFalse(carnet.transfers(self.db))
        a=self.send("ajoute un virement de 50 €")
        self.send("annuler")
        self.send("confirme "+a["code"],ticket=a["ticket"])
        self.assertFalse(carnet.transfers(self.db))

    def test_transfer(self):
        self.commit("ajoute un virement de 39,90 € hier")
        self.commit("virement de 39,90 € reçu")
        self.assertEqual(carnet.transfers(self.db)[0]["received_at"],TODAY.isoformat())
        self.commit("annule la dernière modification")
        self.assertFalse(carnet.transfers(self.db)[0]["received_at"])
        before=self.send("ajoute un virement de 39,90 € hier")
        self.assertIn("déjà",self.send("confirme "+before["code"])["message"])

    def test_sold(self):
        self.commit("ajoute au stock un parka à 30 €")
        self.commit("marque parka vendu à 60 €")
        self.commit("corrige les frais de parka à 3 euros")
        self.commit("corrige la vente de parka à 85 euros")
        row=next(r for r in carnet.items(self.db) if r["name"]=="Parka")
        self.assertEqual((row["status"],row["sale_price"],row["fees"]),("vendu",85,3))
        self.assertNotIn("ticket",self.send("corrige les frais de veste à 100 euros"))

    def test_stale(self):
        self.commit("ajoute au stock un gilet à 12 €")
        a=self.send("corrige le prix d'achat de gilet à 9 €")
        self.db.execute("UPDATE carnet_items SET buy_price=30 WHERE name='Gilet'")
        self.db.commit()
        self.assertIn("changé",self.send("confirme "+a["code"])["message"])
        self.assertEqual(self.db.execute("SELECT buy_price FROM carnet_items WHERE name='Gilet'").fetchone()[0],30)
        b=self.send("annule la dernière modification")
        self.assertIn("changé",self.send("confirme "+b["code"])["message"])

    def test_filter_batch(self):
        for name in ("cuir","polo"):
            self.commit("crée un filtre "+name+" sous 65 €")
            self.assertFalse(filtres.get(self.db,name)["active"])
        self.commit("mets les filtres cuir et polo à 80 €")
        def caps():
            return [filtres.criteria_from_url(filtres.get(self.db,k)["url"])["price_to"] for k in ("cuir","polo")]
        self.assertEqual(caps(),[80,80])
        self.commit("annule la dernière modification")
        self.assertEqual(caps(),[65,65])
        a=self.send("mets les filtres cuir et polo à 40 €")
        filtres.set_price_max(self.db,"polo",30)
        self.assertIn("changé",self.send("confirme "+a["code"])["message"])
        self.assertEqual(caps(),[65,30])
        self.assertNotIn("ticket",self.send("mets les filtres cuir et inconnu à 25 €"))

    def test_protection(self):
        for q in ["active auto buy","achète moi cette veste","déverrouille les achats","passe commande"]:
            self.assertNotIn("ticket",self.send(q))
        r=self.send("prépare une règle auto buy veste à 80 euros")
        self.assertEqual(r["action"],dict(kind="simulation",fields={"keywords":"veste","cap":"80.0"}))
        self.assertNotIn("ticket",r)
        for t in ("purchase_rules","purchase_jobs","purchase_spend"):
            self.assertEqual(self.db.execute("SELECT count(*) FROM "+t).fetchone()[0],0)
        self.assertFalse(tracker.load_config()["purchase_enabled"])
        self.http.assert_not_called()

    def test_memory(self):
        self.commit("retiens mon budget de 90 € et ma marge minimum de 30 €")
        self.commit("retiens mes marques préférées Nike et Barbour")
        self.commit("retiens mon objectif mensuel de 2000 €")
        self.assertIn("2 000,00 €",self.send("ma stratégie")["message"])
        with tracker.db() as other:
            self.assertEqual(actions.prefs(other)["budget"],90)
        self.commit("oublie mes préférences")
        self.assertEqual(actions.prefs(self.db),{})
        self.commit("annule la dernière modification")
        self.assertEqual(actions.prefs(self.db)["gain"],30)

    def test_search_strategy(self):
        self.commit("retiens mon budget de 90 € et ma marge minimum de 30 €")
        self.commit("retiens mes marques préférées Nike et Barbour")
        sample=dict(price=7000,paid=8000,gain=3700,url="https://www.vinted.fr/items/123",brand="Nike",title="Test",reasons=[])
        data=[sample,dict(sample,brand="X"),dict(sample,paid=9100),dict(sample,gain=100),dict(sample,reasons=["à vérifier"])]
        with patch("pilotage.stream",return_value=data):
            r=self.send("trouve des pièces selon ma stratégie habituelle")
            self.assertEqual(len(r["picks"]),1)

    def test_notifications(self):
        cfg=tracker.load_config()
        self.commit("coupe les notifications")
        self.assertFalse(tracker.load_config()["notifications"])
        self.commit("annule la dernière modification")
        self.assertEqual(tracker.load_config(),cfg)

    def test_briefing(self):
        self.assertIn("sans coût",self.send("mon briefing")["message"])
        self.assertNotIn("ticket",self.send("active les notifications",mode="briefing"))
        self.commit("désactive les conseils")
        self.assertEqual(self.send("mon briefing",mode="briefing")["message"],"")
        self.assertIn("incomplet",self.send("comment atteindre 2000 euros ce mois")["message"])
        self.db.execute("UPDATE carnet_items SET buy_price=20,buy_unknown=0 WHERE buy_unknown=1")
        self.db.commit()
        self.assertIn("90 jours",self.send("comment atteindre 2 000 euros ce mois")["message"])
        self.assertIn("impossible",self.send("pourquoi mon bénéf baisse")["message"])
        carnet.save_item(self.db,dict(name="Test",buy_price=10,sale_price=50,sold_at="2026-11-05",added_at="2026-11-01"))
        self.assertIn("CA",self.send("pourquoi mon bénéf baisse")["message"])
        self.assertIn("50 %",self.send("combien réinvestir à 50 %")["message"])

    def test_alternatives(self):
        for brand,cost,sellers in (("Exemple",60,6),("Autre",25,3)):
            for i in range(6):
                self.db.execute("INSERT INTO items (id,brand,tracker,domain,first_seen,seller_id,price,status,currency) VALUES(?,?,?,?,?,?,?,?,?)",
                                (sellers*100+i,brand,"test","fr","2026-12-01",i%sellers+1,100,"sold","EUR"))
                carnet.save_item(self.db,dict(name="Modèle",brand=brand,added_at="2026-12-01",sold_at="2026-12-04",
                           buy_price=cost,sale_price=100,boost_mode="aucun"))
        self.assertIn("Autre",self.send("marques comme Exemple avec moins de concurrence")["message"])
        self.assertIn("Autre",self.send("ma meilleure marque par jour")["message"])

    def test_lessons(self):
        for i in range(6):
            day="2026-12-10" if i<3 else "2026-11-12"
            carnet.save_item(self.db,dict(name="Exemple",brand="Nord",added_at=day,sold_at=day,
                   buy_price=20,sale_price=15 if i<3 else 40,forecast=10000,boost_mode="reel",boost_paid=1))
        msg=self.send("quelles sont mes erreurs")["message"]
        for label in ("Nord", "21 jours", "estimations", "ventes à perte"):
            self.assertIn(label,msg)
        self.assertIn("après 1,00 € de boost",self.send("quels boosts ont été rentables ?")["message"])

    def test_no_unknown_draft_fields(self):
        result=self.send("mets le prix de vente à 45 €",context={"key":"brouillon","kind":"item",
                "fields":{"name":"Test","id":"interdit","sale_price":"120"}})
        self.assertNotIn("ticket",result)
        self.assertEqual(len(carnet.items(self.db)),5)

    def test_paused_filter_never_linked(self):
        self.commit("crée un filtre test sous 45 €")
        row=filtres.get(self.db,"test")
        for field in ("active","bot_vtools","bot_kops","live"):
            self.assertEqual(row[field],0)
        self.db.execute("UPDATE trackers SET bot_kops=1 WHERE name='test'")
        self.db.commit()
        self.assertNotIn("ticket",self.send("active le filtre test"))
        self.assertNotIn("ticket",self.send("mets le filtre test à 80 €"))

    def test_no_sensitive_fields_to_model(self):
        os.environ["VT_QWEN_LOCAL"]="1"
        with patch("ia_locale.classify",return_value=dict(intent="argent",scope="standard",mode="simple")) as model:
            self.send("il me reste quoi dans la poche ?",context={"secret":"EXAMPLE_SECRET"},ticket="PRIVATE_TICKET")
        self.assertTrue(model.called)
        self.assertNotIn("EXAMPLE_SECRET",str(model.call_args))
        self.assertNotIn("PRIVATE_TICKET",str(model.call_args))

    def test_multi(self):
        r=self.send("mes ventes sur 3 jours puis mon bénéfice sur 3 jours")
        self.assertIn("2 ventes",r["message"])
        self.assertIn("58,00 €",r["message"])
        r=self.send("mes ventes puis ajoute une vente pull à 35 €")
        self.assertNotIn("ticket",r)
        self.assertEqual(len(carnet.items(self.db)),5)

    def test_search_to_filter(self):
        sample=dict(price=7000,paid=8000,gain=3700,url="https://www.vinted.fr/items/123",brand="Nord",title="Veste brune",reasons=[],id="123",tracker="A")
        rows=[sample,dict(sample,title="Veste noire",id="124"),dict(sample,paid=12000,id="125")]
        with patch("pilotage.stream",return_value=rows):
            self.assertEqual(len(self.send("trouve des vestes Nord intéressantes")["picks"]),3)
            self.assertEqual(len(self.send("90 euros maximum frais compris")["picks"]),2)
            self.assertEqual(len(self.send("retire les noires")["picks"]),1)
            self.commit("crée un filtre avec cette recherche")
        row=filtres.get(self.db,"veste nord")
        self.assertFalse(row["live"])
        self.assertEqual(json.loads(row["meta"])["vt_exclude"],"noir")
        cap=filtres.criteria_from_url(row["url"])["price_to"]
        self.assertLess(cap,90)
        self.commit("active le filtre veste Nord")
        self.assertTrue(filtres.get(self.db,"veste nord")["active"])
        self.commit("mets en pause le filtre veste nord")
        self.assertFalse(filtres.get(self.db,"veste nord")["active"])

    def test_locked_filter(self):
        self.commit("crée un filtre wax sous 75 €")
        change=self.send("mets le filtre wax à 120 euros")
        with patch.object(tracker,"load_config",return_value={"purchase_enabled":True}):
            self.assertIn("bloquées",self.send("confirme "+change["code"])["message"])
        self.assertEqual(filtres.criteria_from_url(filtres.get(self.db,"wax")["url"])["price_to"],75)

    def test_cancel_on_new_request(self):
        plan=self.send("ajoute un virement de 50 €")
        self.send("mon CA")
        self.send("confirme "+plan["code"],ticket=plan["ticket"])
        self.assertFalse(carnet.transfers(self.db))

    def test_model_cannot_write(self):
        os.environ["VT_QWEN_LOCAL"]="1"
        with patch("ia_locale.classify",return_value=dict(intent="rotation",scope="standard",mode="simple")):
            r=self.send("qui rentabilise mon argent le plus vite ?")
            self.assertIn("trois ventes",r["message"])
        self.assertNotIn("ticket",r)
        self.assertNotIn("action",r)
        self.assertNotIn("active",ia_locale.FIELDS["intent"])

    def test_expired_history(self):
        self.commit("retiens mon budget de 45 euros")
        with patch("assistant_actions.time.monotonic",return_value=10**14):
            self.assertNotIn("ticket",self.send("annule la dernière modification"))
        self.assertEqual(actions.prefs(self.db)["budget"],45)

    def test_photo(self):
        photo=base64.b64encode(b"\xff\xd8\xfftest\xff\xd9").decode()
        self.send("photo",mode="photo",image="bogus")
        self.send("photo",mode="photo",image=photo)
        self.http.assert_not_called()
        os.environ["VT_VISION_READY"]="1"
        response=self.http.return_value.getresponse.return_value
        response.status=200
        details={"piece":"Blouson","etat":"Usure","doute":"Photo de la doublure"}
        def mock(data):
            response.read.return_value=json.dumps(dict(model=vision_locale.MODEL,done=True,message={"content":json.dumps(data)})).encode()
        mock(details)
        self.assertIn("Blouson",self.send("photo",mode="photo",image=photo)["message"])
        mock(dict(details,action={"kind":"purchase"}))
        self.assertNotIn("action",self.send("photo",mode="photo",image=photo))
        self.assertEqual(self.http.call_args.args,("127.0.0.1",11435))
        self.assertFalse(ia_locale.LOCK.locked())

    def test_http(self):
        def post(data,origin=None,path="/api/copilot"):
            h=object.__new__(CopilotHandler)
            h.path=path
            h.headers=Message()
            h.headers["Host"]=f"localhost:{server.PORT}"
            h.headers["Origin"]=origin or "http://"+h.headers["Host"]
            body=json.dumps(data).encode()
            h.headers["Content-Type"]="application/json"
            h.headers["Content-Length"]=str(len(body))
            h.rfile=io.BytesIO(body)
            h.send_json=Mock()
            h.do_POST()
            return h.send_json.call_args.args
        draft=post(dict(client=self.client,question="ajoute un virement de 15 euros"))[0]
        confirm=dict(question="confirme "+draft["code"],ticket=draft["ticket"],client=self.client)
        self.assertEqual(post(confirm,"https://autre.invalid")[1],403)
        self.assertEqual(len(carnet.transfers(self.db)),0)
        self.assertIn("vérifié",post(confirm)[0]["message"])
        self.assertEqual(len(carnet.transfers(self.db)),1)
        self.assertEqual(post({"image":"x"*810000},path="/api/copilot/photo")[1],400)
        self.assertEqual(post({"question":"photo","mode":"photo"})[1],400)
