"""Onglet Modèles : n-grammes du titre (sans marque, catégorie, tailles, couleurs, mots vides), ≥ 3 ventes."""
import unittest

import helpers
import modeles as MO

ROOT = helpers.ROOT  # chemin d'import du projet


def row(i, title, brand="Carhartt", price=100, status="sold", cat=1206):
    return {"id": i, "title": title, "brand": brand, "catalog_id": cat, "price": price, "status": status,
            "photos": f'["https://img/{i}.jpg"]', "photo": None, "sold_at": f"2026-12-{10 + i % 9:02d}T10:00:00Z",
            "url": f"https://www.vinted.fr/items/{i}"}


CATS = {"1206": "Hommes › Vêtements › Manteaux et vestes › Vestes"}


class Tokens(unittest.TestCase):
    def test_removes_brand_category_sizes_colors_and_stop_words(self):
        segs = MO.tokens("Veste Carhartt Detroit Jacket noire taille XL neuve avec étiquette W32", "Carhartt", "Vestes")
        self.assertEqual(segs, [["detroit", "jacket"]])

    def test_ngrams_one_to_three_words_without_crossing_removed_words(self):
        g = MO.ngrams([["a1", "b2", "c3", "d4"], ["z9"]])
        self.assertIn("a1 b2 c3", g)
        self.assertNotIn("a1 b2 c3 d4", g)
        self.assertNotIn("d4 z9", g)
        self.assertIn("z9", g)


class Models(unittest.TestCase):
    def test_keeps_models_with_three_sales_and_prefers_specific(self):
        rows = [row(i, f"Veste Carhartt Detroit Jacket {c}", price=80 + i) for i, c in enumerate(["noire", "bleu", "kaki", "beige"])]
        rows += [row(10 + i, "Carhartt Active Jacket", price=60) for i in range(2)]          # 2 ventes : ignoré
        rows += [row(20, "Carhartt Detroit Jacket", status="active")]                         # pas vendue
        rows += [row(30 + i, "Stussy Detroit Jacket", brand="Stussy") for i in range(3)]      # autre marque
        ms = MO.models(rows, CATS)
        names = {(m["brand"], m["name"]) for m in ms}
        self.assertIn(("Carhartt", "detroit jacket"), names)
        self.assertNotIn(("Carhartt", "detroit"), names, "couvert par le modèle plus précis")
        self.assertIn(("Carhartt", "jacket"), names, "6 ventes dont 4 seulement couvertes par detroit jacket : gardé")
        self.assertNotIn(("Carhartt", "active jacket"), names)
        self.assertIn(("Stussy", "detroit jacket"), names, "regroupé par marque")
        dj = next(m for m in ms if m["name"] == "detroit jacket" and m["brand"] == "Carhartt")
        self.assertEqual(dj["sales"], 4)
        self.assertEqual(dj["median"], 81.5)
        self.assertEqual(len(dj["photos"]), 3)
        self.assertEqual(dj["catalog_id"], 1206)

    def test_shorter_model_kept_when_it_has_many_more_sales(self):
        rows = [row(i, "Carhartt Detroit Jacket") for i in range(3)] + [row(10 + i, "Carhartt Detroit vest") for i in range(3)]
        rows += [row(20 + i, "Carhartt Detroit parka") for i in range(3)]
        names = {m["name"] for m in MO.models(rows, CATS)}
        self.assertIn("detroit", names, "9 ventes dont seulement 3 couvertes par chaque variante")
        self.assertIn("detroit jacket", names)

    def test_min_sales_parameter(self):
        rows = [row(i, "Carhartt Michigan coat") for i in range(2)]
        self.assertEqual(MO.models(rows, CATS), [])
        self.assertEqual(MO.models(rows, CATS, min_ventes=2)[0]["name"], "michigan coat")


if __name__ == "__main__":
    unittest.main()
