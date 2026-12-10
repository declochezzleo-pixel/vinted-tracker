"""Catalogue des marques Vinted : lecture des pages /brands et import dans les suggestions."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TempEnv  # noqa: E402

import tracker as T  # noqa: E402
import filtres as F  # noqa: E402
import marques as M  # noqa: E402

PAGE = """<html><body>
<a href="/brands/by_letter/B">B</a>
<a href="/brand/14-adidas"><span>adidas</span><span>4 942 977 articles</span></a>
<a href="/brand/93-abercrombie-fitch"><div><span>Abercrombie &amp; Fitch</span></div></a>
<a href="/brand/4691320-a-bathing-ape-bape">A Bathing Ape (BAPE)</a>
<a href="/brand/14-adidas">adidas</a>
<a href="/catalog?brand_ids[]=1">pas une marque</a>
</body></html>"""


class FakeResp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status


class FakeClient:
    def __init__(self):
        self.paths = []

    def page(self, path):
        self.paths.append(path)
        lettre = path.rsplit("/", 1)[-1]
        if lettre == "Q":
            return FakeResp("", 503)
        return FakeResp(f'<a href="/brand/{900 + ord(lettre)}-x"><span>Marque {lettre}</span></a>' + PAGE)


class MarquesTest(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.con = T.db()
        self.fake = FakeClient()
        self.saved = T.client
        T.client = lambda domain, cfg: self.fake

    def tearDown(self):
        T.client = self.saved
        self.con.close()
        self.env.close()

    def test_parse_page(self):
        self.assertEqual(M.parse_page(PAGE), {"14": "adidas", "93": "Abercrombie & Fitch",
                                              "4691320": "A Bathing Ape (BAPE)"})

    def test_synchronise_toutes_les_lettres_sans_ecraser_les_marques_apprises(self):
        self.con.execute("INSERT INTO ref_labels (kind, vid, name, n) VALUES ('brand','14','Adidas appris',12)")
        res = M.synchroniser(self.con, T.load_config(), log=lambda m: None)
        self.assertEqual(len(self.fake.paths), 26)
        self.assertEqual(res["total"], 3 + 25)          # Q en échec
        self.assertEqual(res["nouvelles"], 2 + 25)
        noms = dict(F.suggestions(self.con, "brand", limit=50000))
        self.assertEqual(noms["14"], "Adidas appris")   # libellé appris conservé
        self.assertEqual(F.suggestions(self.con, "brand", limit=1)[0][0], "14")  # fréquence d'abord
        self.assertIn("Marque Z", noms.values())
        # Moins d'une semaine : pas de nouveau téléchargement
        self.assertEqual(M.synchroniser(self.con, T.load_config(), log=lambda m: None), {"skip": True})
        self.assertEqual(len(self.fake.paths), 26)

    def test_echec_general_ne_marque_pas_a_jour(self):
        T.client = lambda domain, cfg: type("C", (), {"page": lambda s, p: FakeResp("", 403)})()
        M.synchroniser(self.con, T.load_config(), log=lambda m: None)
        self.assertFalse(M.a_jour(T.load_config()))


if __name__ == "__main__":
    unittest.main()
