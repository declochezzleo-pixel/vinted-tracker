"""Copilote : compréhension, outils, propositions, confirmation, annulation et routes. Le modèle local est simulé."""
from datetime import timedelta
from http.server import ThreadingHTTPServer
import http.client
import json
import threading
import unittest
from unittest.mock import patch

from helpers import TempEnv, T
import carnet
import copilot_actions as A
import copilot_agent as G
import copilot_donnees as D
import copilot_memoire as M
import copilot_moteur as moteur
import copilot_outils as O
import copilot_service as S
import filtres as F


def decision(*actions, encore=False):
    return dict(content=json.dumps(dict(intention="test", actions=[dict(outil=n, parametres=p) for n, p in actions], encore=encore)), tool_calls=[], mesures={})


def reponse(texte):
    return dict(content=texte, tool_calls=[], mesures={})


class Base(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv(purchase_enabled=False)
        self.addCleanup(self.env.close)
        D.vider()
        self.con, self.m = T.db(), M.ouvrir()
        self.addCleanup(self.con.close)
        self.addCleanup(self.m.close)
        carnet.ensure(self.con)
        self.cid = M.creer(self.m)
        for vid, nom, n in (("46805", "Barbour", 900), ("3799", "Schott", 300), ("999", "Barbara Bui", 20)):
            self.con.execute("INSERT INTO ref_labels (kind,vid,name,n) VALUES ('brand',?,?,?)", (vid, nom, n))
        self.con.commit()

    def cadre(self, **k):
        return O.Cadre(self.con, T.load_config(), self.m, self.cid, **k)

    def article(self, nom="Veste Barbour", achat=40, vente=None, jours=5, vendu=1, **k):
        auj = D.aujourd_hui()
        return carnet.save_item(self.con, dict(dict(name=nom, buy_price=achat, status="vendu" if vente else "a_publier", sale_price=vente, boost_mode="aucun",
                                added_at=(auj - timedelta(days=jours)).isoformat(), sold_at=(auj - timedelta(days=vendu)).isoformat() if vente else None), **k))

    def filtre(self, nom="Barbour homme", prix=60, actif=True):
        c = F.criteria_from_url("https://www.vinted.fr/catalog")
        c.update(brand=["46805"], catalog=["2052"], price_to=prix)
        F.save(self.con, dict(name=nom, folder="", criteria=c, active=actif, live=True, bot_vtools=False, bot_kops=False, meta={}))

    def dire(self, question, *sorties, **k):
        with patch.object(moteur, "discuter", side_effect=list(sorties)) as d:
            r = G.demander(self.con, T.load_config(), self.m, self.cid, question, **k)
        self.appels = d.call_args_list
        return r

    def en_attente(self):
        return M.en_attente(self.m, self.cid)


class Filtres(Base):
    def test_rien_avant_confirmation_puis_annulation(self):
        self.dire("crée un filtre barbour homme à 45", decision(("creer_filtre", dict(marques="barbour", type="veste", public="homme", prix_max=45))), reponse("J’ai créé le filtre. Il vise 45 €."))
        self.assertEqual(self.con.execute("SELECT count(*) FROM trackers").fetchone()[0], 0)
        self.assertNotIn("J’ai créé", M.messages(self.m, self.cid)[-1]["contenu"])
        a = self.en_attente()[0]
        r = A.confirmer(self.con, T.load_config(), self.m, a["id"])
        self.assertTrue(r["ok"])
        c = F.criteria_from_url(self.con.execute("SELECT url FROM trackers").fetchone()[0])
        self.assertEqual((c["brand"], c["price_to"]), (["46805"], 45))
        self.assertTrue(A.confirmer(self.con, T.load_config(), self.m, a["id"])["ok"])
        self.assertEqual(self.con.execute("SELECT count(*) FROM trackers").fetchone()[0], 1)
        self.assertTrue(A.defaire(self.con, T.load_config(), self.m, a["id"])["ok"])
        self.assertEqual(self.con.execute("SELECT count(*) FROM trackers").fetchone()[0], 0)

    def test_correction_remplace_la_proposition(self):
        x = self.cadre()
        O.executer(x, "creer_filtre", dict(marques="Barbour", type="veste", prix_max=60))
        O.executer(x, "modifier_filtre", dict(prix_max=45, public="homme"))
        attente = self.en_attente()
        self.assertEqual(len(attente), 1)
        c = attente[0]["charge"]["data"]["criteria"]
        self.assertEqual((c["price_to"], c["brand"]), (45, ["46805"]))
        self.assertTrue(all(F.CATALOG[k][0] == "Hommes" if hasattr(F, "CATALOG") else True for k in c["catalog"]))

    def test_pause_d_une_proposition(self):
        O.executer(self.cadre(), "creer_filtre", dict(marques="Barbour", type="veste", prix_max=45, nom="Cirés"))
        self.dire("et finalement en pause", decision(("gerer_filtres", dict(action="pause", filtres="Cirés"))), reponse("Voici."))
        a, = self.en_attente()
        self.assertFalse(a["charge"]["data"]["active"])

    def test_filtre_dessus_reprend_la_marque(self):
        M.ajouter(self.m, self.cid, "user", "la 2e ?")
        M.ajouter(self.m, self.cid, "assistant", "**Schott** se vend bien.", dict(blocs=[O.cartes([dict(titre=t, sous="pull · homme", mesures=[], actions=[]) for t in ("Barbour", "Schott")])]))
        a = G.ancrer(self.cadre(), "fais un filtre dessus", "creer_filtre", dict(type="pull", nom="Pulls"))
        self.assertEqual((a["marques"], a["type"]), ("Schott", "pull"))

    def test_modification_perimee_refusee(self):
        self.filtre()
        O.executer(self.cadre(), "modifier_filtre", dict(filtre="barbour homme", prix_max=50))
        F.set_price_max(self.con, "Barbour homme", 70)
        r = A.confirmer(self.con, T.load_config(), self.m, self.en_attente()[0]["id"])
        self.assertFalse(r["ok"])
        self.assertEqual(F.criteria_from_url(F.get(self.con, "Barbour homme")["url"])["price_to"], 70)

    def test_modifier_puis_annuler_rend_l_etat_exact(self):
        self.filtre()
        avant = F.get(self.con, "Barbour homme")["url"]
        O.executer(self.cadre(), "modifier_filtre", dict(filtre="Barbour homme", nouveau_nom="Cirés", prix_max=50))
        aid = self.en_attente()[0]["id"]
        self.assertTrue(A.confirmer(self.con, T.load_config(), self.m, aid)["ok"])
        self.assertIsNotNone(F.get(self.con, "Cirés"))
        self.assertTrue(A.defaire(self.con, T.load_config(), self.m, aid)["ok"])
        self.assertEqual(F.get(self.con, "Barbour homme")["url"], avant)

    def test_achat_auto_bloque_l_activation(self):
        self.filtre(actif=False)
        T.save_config(dict(purchase_enabled=True))
        r = O.executer(self.cadre(), "gerer_filtres", dict(action="activer", filtres="Barbour homme"))
        self.assertTrue(r["erreur"])
        O.executer(self.cadre(), "creer_filtre", dict(marques="Schott", prix_max=50))
        self.assertFalse(self.en_attente()[0]["charge"]["data"]["active"])

    def test_suppression_jamais_par_oui(self):
        self.filtre()
        self.dire("supprime barbour homme", decision(("gerer_filtres", dict(action="supprimer", filtres="Barbour homme"))), reponse("Confirme."))
        self.dire("oui")
        self.assertIsNotNone(F.get(self.con, "Barbour homme"))

    def test_nom_ambigu_demande_lequel(self):
        self.filtre("Barbour homme")
        self.filtre("Barbour femme")
        r = O.executer(self.cadre(), "gerer_filtres", dict(action="pause", filtres="barbour"))
        self.assertIn("Plusieurs", r["texte"])


class Carnet(Base):
    def test_achat_puis_vente_avant_confirmation(self):
        x = self.cadre()
        O.executer(x, "ajouter_article", dict(nom="veste Barbour", prix_achat=38, livraison=5, date_achat="hier"))
        O.executer(x, "vendre_article", dict(article="Barbour", prix_vente=110))
        attente = self.en_attente()
        self.assertEqual(len(attente), 1)
        A.confirmer(self.con, T.load_config(), self.m, attente[0]["id"])
        i = carnet.items(self.con)[0]
        self.assertEqual((i["buy_price"], i["sale_price"], i["status"], carnet.profit(i)), (43, 110, "vendu", 67))

    def test_vente_refusee_si_article_change(self):
        iid = self.article()
        O.executer(self.cadre(), "vendre_article", dict(article="barbour", prix_vente=90))
        self.con.execute("UPDATE carnet_items SET updated_at='autre' WHERE id=?", (iid,))
        self.con.commit()
        self.assertFalse(A.confirmer(self.con, T.load_config(), self.m, self.en_attente()[0]["id"])["ok"])

    def test_vente_et_retour_arriere(self):
        self.article()
        avant = dict(self.con.execute("SELECT * FROM carnet_items").fetchone())
        self.dire("la barbour est partie à 90", decision(("vendre_article", dict(article="barbour", prix_vente=90))), reponse("Je te propose d’enregistrer cette vente."))
        r = self.dire("oui")
        self.assertIn("90 €", r["texte"])
        self.assertEqual(carnet.items(self.con)[0]["status"], "vendu")
        self.assertTrue(A.defaire(self.con, T.load_config(), self.m, r["blocs"][0]["id"])["ok"])
        self.assertEqual(dict(self.con.execute("SELECT * FROM carnet_items").fetchone()), avant)

    def test_articles_ambigus(self):
        self.article("Veste Barbour verte")
        self.article("Veste Barbour bleue")
        r = O.executer(self.cadre(), "vendre_article", dict(article="barbour", prix_vente=90))
        self.assertTrue(r["erreur"])
        self.assertIn("Plusieurs", r["texte"])

    def test_mise_en_ligne_d_un_article_connu(self):
        self.article("Lunettes Cartier", achat=121)
        self.dire("les lunettes cartier sont en ligne", decision(("ajouter_article", dict(nom="Lunettes Cartier", statut="en_ligne"))), reponse("Voici."))
        A.confirmer(self.con, T.load_config(), self.m, self.en_attente()[0]["id"])
        i, = carnet.items(self.con)
        self.assertEqual((i["status"], i["buy_price"]), ("en_ligne", 121))

    def test_corriger_un_achat_non_confirme(self):
        O.executer(self.cadre(), "ajouter_article", dict(nom="Pull Ralph Lauren", prix_achat=12))
        O.executer(self.cadre(), "modifier_article", dict(article="Pull Ralph Lauren", prix_achat=14))
        a, = self.en_attente()
        A.confirmer(self.con, T.load_config(), self.m, a["id"])
        self.assertEqual([i["buy_price"] for i in carnet.items(self.con)], [14])

    def test_la_vendre_vise_l_article_juste_ajoute(self):
        self.article("Veste Barbour", achat=99)
        O.executer(self.cadre(), "ajouter_article", dict(nom="Veste Barbour", prix_achat=38, livraison=5))
        A.confirmer(self.con, T.load_config(), self.m, self.en_attente()[0]["id"])
        self.dire("vendue 110", decision(("vendre_article", dict(article="Veste Barbour", prix_vente=110))), reponse("Voici."))
        A.confirmer(self.con, T.load_config(), self.m, self.en_attente()[0]["id"])
        self.assertEqual([i["buy_price"] for i in carnet.items(self.con) if i["status"] == "vendu"], [43])

    def test_nom_suivi_du_prix(self):
        self.article("Veste Barbour verte", achat=99)
        i = self.article("Veste Barbour bleue", achat=43)
        self.assertEqual(A.article(self.con, "Veste Barbour (acheté 43 € le 2026-12-26)", "stock")["id"], i)

    def test_choix_par_bouton(self):
        self.article("Veste Barbour", achat=99)
        i = self.article("Veste Barbour", achat=50)
        r = O.executer(self.cadre(), "vendre_article", dict(article="barbour", prix_vente=110))
        envois = [l["envoi"] for l in r["blocs"][0]["liens"]]
        self.assertEqual(len(envois), 2)
        choisi = next(e for e in envois if i in e)
        self.dire(choisi, decision(("vendre_article", dict(article="Veste Barbour", prix_vente=110))), reponse("Voici."))
        self.assertEqual(self.en_attente()[0]["charge"]["id"], i)

    def test_date_future_et_montant_invalide(self):
        for args in (dict(nom="Pull", prix_achat=10, date_achat="2099-01-01"), dict(nom="Pull", prix_achat="abc"), dict(nom="Pull")):
            self.assertTrue(O.executer(self.cadre(), "ajouter_article", args)["erreur"])

    def test_virement_recu(self):
        carnet.save_transfer(self.con, dict(amount=85, date=D.aujourd_hui().isoformat(), received_at=None, note=None))
        O.executer(self.cadre(), "noter_virement", dict(action="recu", montant=85))
        A.confirmer(self.con, T.load_config(), self.m, self.en_attente()[0]["id"])
        self.assertTrue(carnet.transfers(self.con)[0]["received_at"])

    def test_ecart_de_benefice_additionne(self):
        for k in range(3):
            self.article(achat=20, vente=60, jours=50, vendu=40)
        self.article(achat=20, vente=90, jours=3, vendu=1)
        auj = D.aujourd_hui()
        a, b = auj - timedelta(days=9), auj
        blocs = []
        lignes = O._ecart(None, D.resultats(self.con, a, b), D.resultats(self.con, auj - timedelta(days=45), auj - timedelta(days=35)), "x", "y", blocs)
        self.assertIn("-50 €", lignes[0])
        self.assertIn("-80 €", lignes[1])
        self.assertIn("+30 €", lignes[1])


class Comprehension(Base):
    def test_critere_invente_retire(self):
        a = G.ancrer(self.cadre(), "trouve une marque pour l'hiver", "explorer_marche", dict(type="pull", public="homme", prix_achat_max=50))
        self.assertEqual(a, dict(saison="hiver"))

    def test_critere_ecrit_retabli(self):
        a = G.ancrer(self.cadre(), "plutôt 45 max et que homme", "modifier_filtre", dict(prix_max=45))
        self.assertEqual(a, dict(prix_max=45, public="homme"))

    def test_nom_du_filtre_n_est_pas_un_critere(self):
        a = G.ancrer(self.cadre(), "mets barbour homme a 50", "modifier_filtre", dict(filtre="Barbour homme", prix_max=50, public="homme"))
        self.assertEqual(a, dict(filtre="Barbour homme", prix_max=50))

    def test_virement_ajoute(self):
        a = G.ancrer(self.cadre(), "ajoute un virement de 120 euros d'aujourd'hui", "noter_virement", dict(action="recu", montant=120))
        self.assertEqual(a["action"], "ajouter")

    def test_plafond_du_filtre_ne_biaise_pas_le_conseil(self):
        reco = dict(ok=True, action="lower", price=11, resale=dict(n=9, median=30))
        c = F.criteria_from_url("https://www.vinted.fr/catalog?brand_ids[]=1&price_to=80")
        self.assertFalse(D._plafond(self.con, T.load_config(), c, reco)["ok"])

    def test_memoire_seulement_sur_demande(self):
        self.assertEqual(G._toleres(self.cadre(), "crée un filtre", [dict(outil="memoire", parametres=dict(action="retenir", texte="x"))]), [])
        self.assertEqual(len(G._toleres(self.cadre(), "retiens que je fais du homme", [dict(outil="memoire", parametres=dict(action="retenir", texte="x"))])), 1)

    def test_chiffre_invente_retire(self):
        self.article(vente=100)
        r = self.dire("mon bilan", decision(("bilan", {})), reponse("Ton bénéfice est de 60 €, sur une vente confirmée ce mois-ci, ce qui reste un départ correct. Le marché rapporte 4 321 € en moyenne."))
        self.assertIn("60 €", r["texte"])
        self.assertNotIn("4 321", r["texte"])

    def test_fausse_promesse_sans_proposition(self):
        self.assertIn("Rien n’a été modifié", G.corriger_promesse("J’ai ajouté l’article. Continue ainsi.", []))

    def test_conseil_passe_partout_coupe(self):
        t = "Tu gagnes plus. Les vestes portent le mois. Je te propose de vérifier tes filtres pour voir."
        self.assertEqual(G.sans_banalite(t, []), "Tu gagnes plus. Les vestes portent le mois.")
        self.assertEqual(G.sans_banalite(t, [dict(nom="voir_filtres")]), t)

    def test_choix_d_outil_corrige(self):
        self.filtre()
        r = lambda q, o, **a: G._rediriger(self.cadre(), q, o, a)
        self.assertEqual(r("mets barbour homme a 50", "creer_filtre", marques="Barbour", prix_max=50, nom="B"), ("modifier_filtre", dict(prix_max=50, filtre="Barbour homme")))
        self.assertEqual(r("crée un filtre barbour homme a 50", "creer_filtre", prix_max=50)[0], "creer_filtre")
        self.assertEqual(r("ok et si jen avais 1000", "priorites"), ("repartir_budget", dict(budget=1000)))
        self.assertEqual(r("je fais quoi aujourd'hui", "priorites"), ("priorites", {}))
        self.assertEqual(r("remets la livraison estimée a 4 euros", "reglages", cle="niche_livraison_eur", valeur="},{")[1]["valeur"], "4")
        self.assertEqual(r("active l'achat automatique", "reglages", cle="scans_actifs", valeur="vrai"), ("reglages", {}))

    def test_prix_max_oral_retabli(self):
        a = G.ancrer(self.cadre(), "ok met en surveillance les vestes a 30 max en M", "creer_filtre", dict(type="veste"))
        self.assertEqual(a["prix_max"], 30)

    def test_reperes_de_prix_du_stock(self):
        for k in range(3):
            self.article("Veste Schott", achat=20, vente=60 + k * 10)
        self.article("Veste Trussardi", achat=30)
        t = O.executer(self.cadre(), "chercher_article", dict(texte="Trussardi"))["texte"]
        self.assertIn("Fourchette conseillée : 60 € pour partir vite, 70 €", t)
        self.assertIn("+30 €", t)

    def test_periode_dite(self):
        for q, attendu in (("depuis le debut pas que ce moi ci", "tout"), ("sur le total", "tout"), ("et en tout ?", "tout"), ("nan depuis toujours stp", "tout"),
                           ("et le moi dernier", "mois_dernier"), ("non cette année", "cette_annee"), ("sur les 90 derniers jours", "90j"), ("et en novembre", "novembre"),
                           ("juste la semaine derniere", "semaine_derniere"), ("depuis le debut du mois", "ce_mois"), ("ce moi ci", "ce_mois"), ("et sur 3 mois ?", "90j")):
            self.assertEqual(G._pure_relance(q), attendu, q)
        for q in ("et les barbour ?", "et par rapport au mois dernier ?", "un filtre pour tout", "surtout les vestes", "combien moi je gagne", "et la marge ?",
                  "je vends quoi depuis novembre", "mon stock total"):
            self.assertIsNone(G._pure_relance(q), q)
        self.assertEqual(G.periode_dite("combien au total en novembre")[0], "novembre")

    def test_relance_de_periode_garde_la_question(self):
        """Cas réel : « panier moyen ? » puis « sur le total » donnait les priorités du jour."""
        self.article(vente=100)
        self.article("Pull ancien", vente=50, jours=200, vendu=150)
        self.dire("panier moyen ?", decision(("bilan", dict(periode="ce_mois", comparer_a="mois_dernier"))), reponse("Panier moyen : 100 €."))
        r = self.dire("sur le total", reponse("Depuis le début, ton panier moyen est de 75 €."))
        self.assertEqual([(o["nom"], o["args"]) for o in r["outils"]], [("bilan", dict(periode="tout"))])
        self.assertIn("panier moyen ?", self.appels[0][0][0][-1]["content"])
        self.assertIn("75 €", r["texte"])
        # Une réponse ratée entre les deux ne fait pas perdre le fil.
        G.enregistrer(self.m, self.cid, "sur le total", dict(texte="Tes priorités.", blocs=[], outils=[dict(nom="priorites", args={}, texte="x", erreur=False)]))
        r = self.dire("depuis le debut pas que ce moi ci", reponse("Panier moyen : 75 €."))
        self.assertEqual(r["outils"][0]["args"], dict(periode="tout"))

    def test_relance_sans_resultat_date(self):
        G.enregistrer(self.m, self.cid, "trouve une marque", dict(texte="Schott.", blocs=[], outils=[dict(nom="explorer_marche", args={}, texte="x", erreur=False)]))
        self.assertIsNone(G._relance_periode(self.cadre(), "ce mois ci"))

    def test_periode_oubliee_retablie(self):
        a = G.ancrer(self.cadre(), "mon benef depuis le debut pas que ce moi ci", "bilan", dict(periode="ce_mois"))
        self.assertEqual(a["periode"], "tout")
        a = G.ancrer(self.cadre(), "pourquoi je gagne moins que le mois dernier", "bilan", dict(periode="ce_mois", comparer_a="mois_dernier"))
        self.assertEqual(a["periode"], "ce_mois")

    def test_un_filtre_pour_chaque_piste(self):
        cartes = [dict(titre=n, sous="jean · homme", actions=[dict(libelle="Créer un filtre", envoi=f"Crée un filtre {n} jean homme à {p} € maximum")]) for n, p in (("Iron Heart", 70), ("Momotaro", 37))]
        G.enregistrer(self.m, self.cid, "marques peu connues", dict(texte="Voici.", blocs=[dict(type="cartes", titre="", cartes=cartes)], outils=[]))
        actions = G._filtres_pour_tout(self.cadre(), "créé un filtre pour tout")[1]
        self.assertEqual([(a["marques"], a["prix_max"], a["public"]) for _, a in actions], [("Iron Heart", 70, "homme"), ("Momotaro", 37, "homme")])
        self.assertIsNone(G._filtres_pour_tout(self.cadre(), "crée un filtre pour toutes les vestes barbour"))
        r = self.dire("fais un filtre pour chacune")
        self.assertIn("2 filtres sont prêts", r["texte"])
        self.assertEqual(sum(b["type"] == "action" for b in r["blocs"]), 2)

    def test_sauvegarde_collee_orientee_vers_l_import(self):
        r = self.dire('met à jour { "version": 1, "articles": [ { "name": "Sweat')
        self.assertIn("import du Carnet", r["texte"])
        self.assertEqual(r["outils"], [])

    def test_sens_de_l_evolution(self):
        self.assertIn("EN BAISSE de 52,5", O._sens(66, 139))
        self.assertIn("EN HAUSSE", O._sens(139, 66))
        self.assertEqual(O._sens(100, 98), "stable")
        self.assertIn("trop peu", O._sens(3, 1))

    def test_non_abandonne_oui_multiple_refuse(self):
        self.dire("crée", decision(("creer_filtre", dict(marques="Barbour", prix_max=45)), ("creer_filtre", dict(marques="Schott", prix_max=45))), reponse("Voici."))
        self.assertIn("Plusieurs", self.dire("oui")["texte"])

    def test_marques_tolerantes(self):
        self.assertEqual(A.trouver_marque(self.con, "barbours")[1:], ("Barbour", True))
        self.assertIsNone(A.trouver_marque(self.con, "zzqqx"))

    def test_types_oraux(self):
        for dit, attendu in (("blousons cuir", "veste en cuir"), ("bottines", "bottes"), ("shearling", "veste en peau lainée"), ("doudounes", "doudoune")):
            self.assertEqual(A.type_piece(dit), attendu)

    def test_grammaire_couvre_les_outils(self):
        choix = O.schema_decision()["properties"]["actions"]["items"]["anyOf"]
        self.assertEqual({c["properties"]["outil"]["const"] for c in choix}, set(O.OUTILS))

    def test_lectures_sur_base_vide(self):
        for nom in ("bilan", "classer_ventes", "voir_stock", "virements", "explorer_marche", "explorer_categories", "tendances", "priorites", "voir_flux", "voir_filtres", "etat_tracker", "favoris_et_scans", "reglages"):
            r = O.executer(self.cadre(), nom, {})
            self.assertTrue(r["texte"], nom)
            self.assertFalse(r.get("erreur"), nom + r["texte"])

    def test_memoire_de_conversation(self):
        self.dire("bonjour", decision(), reponse("Salut !"))
        self.dire("et toi ?", decision(), reponse("Bien."))
        envoyes = self.appels[0].args[0]
        self.assertIn("bonjour", [v["content"] for v in envoyes])


class Reglages(Base):
    def test_change_et_annule(self):
        O.executer(self.cadre(), "reglages", dict(cle="niche_livraison_eur", valeur="4"))
        aid = self.en_attente()[0]["id"]
        A.confirmer(self.con, T.load_config(), self.m, aid)
        self.assertEqual(T.load_config()["niche_livraison_eur"], 4)
        A.defaire(self.con, T.load_config(), self.m, aid)
        self.assertNotEqual(T.load_config().get("niche_livraison_eur"), 4)

    def test_cles_sensibles_inaccessibles(self):
        for cle in ("purchase_enabled", "bot_token"):
            with self.assertRaises(A.Refus):
                A.preparer_reglage(self.con, T.load_config(), self.m, self.cid, cle, "oui")


class Routes(Base):
    def setUp(self):
        super().setUp()
        import lancer_copilote as L
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), L.CopilotHandler)
        self.port = self.srv.server_address[1]
        self.ancien, L.server.PORT = L.server.PORT, self.port
        self.addCleanup(lambda: setattr(L.server, "PORT", self.ancien))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def http(self, methode, chemin, corps=None, origine=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json", "Origin": origine or f"http://127.0.0.1:{self.port}"}
        c.request(methode, chemin, json.dumps(corps) if corps is not None else None, h)
        r = c.getresponse()
        texte = r.read().decode()
        c.close()
        return r.status, texte

    def test_flux_de_reponse(self):
        with patch.object(moteur, "binaire", return_value="x"), patch.object(moteur, "en_marche", return_value=False), \
                patch.object(moteur, "discuter", side_effect=[decision(("simuler", dict(prix_achat=35, prix_vente=90))), reponse("Tu gagnes 52,55 €.")]):
            code, texte = self.http("POST", "/api/copilote/message", dict(question="j'achète 35 et revends 90 ?"))
        lignes = [json.loads(v) for v in texte.splitlines()]
        self.assertEqual((code, lignes[0]["t"], lignes[-1]["t"]), (200, "debut", "fin"))
        self.assertIn("52,55 €", lignes[-1]["v"])
        code, texte = self.http("GET", "/api/copilote/conversation?id=" + lignes[0]["v"])
        self.assertEqual(len(json.loads(texte)["messages"]), 2)

    def test_sans_moteur_reponse_de_secours(self):
        with patch.object(moteur, "binaire", return_value=None), patch("coach.respond", return_value=dict(message="Calcul simple")):
            _, texte = self.http("POST", "/api/copilote/message", dict(question="bilan"))
        fin = json.loads(texte.splitlines()[-1])
        self.assertEqual((fin["t"], fin["v"]), ("fin", "Calcul simple"))
        self.assertIn("Installer_IA", fin["blocs"][-1]["texte"])

    def test_origine_et_corps(self):
        self.assertEqual(self.http("POST", "/api/copilote/action", dict(id="a", operation="confirmer"), "http://mechant.example")[0], 403)
        self.assertEqual(self.http("POST", "/api/copilote/message", dict(question=""))[0], 400)
        self.assertEqual(self.http("POST", "/api/copilote/message", dict(question="x" * 2000))[0], 400)
        self.assertEqual(self.http("GET", "/api/copilote/conversation?id=../x")[0], 404)

    def test_action_memoire_et_page(self):
        O.executer(self.cadre(), "ajouter_article", dict(nom="Pull", prix_achat=10))
        aid = self.en_attente()[0]["id"]
        self.assertTrue(json.loads(self.http("POST", "/api/copilote/action", dict(id=aid, operation="confirmer"))[1])["ok"])
        self.assertEqual(len(carnet.items(self.con)), 1)
        self.assertEqual(len(json.loads(self.http("POST", "/api/copilote/memoire", dict(operation="ajouter", texte="Que du homme"))[1])["souvenirs"]), 1)
        code, page = self.http("GET", "/copilote")
        self.assertEqual(code, 200)
        self.assertIn('id="copilote-page"', page)
        self.assertIn("/copilote.js", page)

    def test_suites_apres_reponse(self):
        self.assertEqual(S.suites(dict(outils=[], blocs=[])), [])


if __name__ == "__main__":
    unittest.main()
