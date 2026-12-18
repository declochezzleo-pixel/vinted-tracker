"""Tests isolés du protocole Ollama, des calculs et des limites du copilote."""
import json
import os
import unittest
from datetime import date
from unittest.mock import patch

import ia_locale as ia
import test_coach


def plan(intent="profit", scope="standard", mode="simple"):
    return dict(intent=intent, scope=scope, mode=mode)


class Local(unittest.TestCase):
    def setUp(self):
        test_coach.Dialog.setUp(self)
        self.enter(patch.dict(os.environ, {"VT_QWEN_LOCAL": "1"}))
        self.http = self.enter(patch("ia_locale.http.client.HTTPConnection"))
        self.conn = self.http.return_value
        self.res = self.conn.getresponse.return_value
        self.res.status = 200
        self.answer(plan())

    def enter(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def answer(self, data):
        self.res.read.return_value = json.dumps({
            "model": ia.MODEL, "done": True,
            "message": {"content": json.dumps(data)}}).encode()

    def ask(self, question, article=None):
        data = ia.respond(self.db, {"token": "PRIVATE_CONFIG"},
                          dict(question=question, context=self.context, article=article),
                          today=date(2026, 12, 17))
        if not data.get("clarify"):
            self.context = data.get("context", {})
        return data

    def test_follow_up(self):
        self.assertIn("2 ventes", self.ask("combien de ventes ses 3 derniers jours ?")["message"])
        self.http.assert_not_called()
        data = self.ask("il me reste quoi dans la poche du coup ?")
        self.assertEqual(data["engine"], "qwen")
        self.assertIn("58,00 €", data["message"])
        self.assertIn("coût inconnu", data["message"])
        self.assertIn("15/12/2026", data["message"])
        self.assertIn("72,5 %", self.ask("et en pourcentage ?")["message"])

    def test_local_only(self):
        self.context = {"key": "sales", "brand": "nike", "secret": "DO_NOT_SHARE"}
        data = self.ask("ça m’a rapporté combien au final ?")
        self.assertIn("58,00 €", data["message"])
        self.http.assert_called_once_with("127.0.0.1", 11435, timeout=30)
        method, path, body, _ = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/chat"))
        req = json.loads(body)
        self.assertFalse(req["think"])
        self.assertEqual(req["format"], ia.SCHEMA)
        self.assertEqual(req["model"], "qwen3:4b")
        for private in ("Nike", "nike", "Barbour", "PRIVATE_CONFIG", "DO_NOT_SHARE"):
            self.assertNotIn(private, body)
        self.conn.close.assert_called_once()

    def test_no_actions(self):
        before = self.db.total_changes
        for question in ("active auto buy", "achète cette veste", "supprime mon stock"):
            self.assertIn("lecture seule", self.ask(question)["message"])
        self.ask("ça vaut le coup à 75 € ?", "abc")
        self.ask("ma marge après impôts")
        self.http.assert_not_called()
        self.assertEqual(self.db.total_changes, before)

    def test_no_invented_result(self):
        before = self.db.total_changes
        for bogus in (plan("achat"), dict(plan(), amount=9999), {}, None, "DROP TABLE", plan(scope="*")):
            self.answer(bogus)
            data = self.ask("il me reste quoi dans la poche ?")
            self.assertEqual(data["engine"], "fallback")
            self.assertNotIn("9999", data["message"])
        self.assertEqual(self.db.total_changes, before)

    def test_failures(self):
        for status, raw in [(302, b""), (500, b""), (200, b"["), (200, b"x"*33000),
                            (200, b'{"done":false}'), (200, b'{"model":"other","done":true}')]:
            self.res.status, self.res.read.return_value = status, raw
            self.assertIsNone(ia.classify({}))
        self.conn.request.side_effect = TimeoutError
        self.assertEqual(self.ask("il reste quoi dans ma poche ?")["engine"], "fallback")
        self.assertFalse(ia.LOCK.locked())

    def test_busy_or_offline(self):
        with ia.LOCK:
            self.assertEqual(self.ask("il reste quoi dans ma poche ?")["engine"], "fallback")
        with patch.dict(os.environ, {"VT_QWEN_LOCAL": "0"}):
            self.assertEqual(self.ask("il reste quoi dans ma poche ?")["engine"], "classic")
        self.http.assert_not_called()

    def test_brand(self):
        self.assertIn("38,00 €", self.ask("Qu’est-ce qu’il me reste en poche avec Barbour ?")["message"])
        self.answer(plan("profit", "toutes"))
        self.assertIn("96,00 €", self.ask("ça donne quoi toutes marques confondues en poche ?")["message"])

    def test_limits(self):
        for question in ("mon CA avec Adidas", "ça donne quoi sur mes pulls bleus ?",
                         "ma marge en 2025", "ce que je gagne le 31 novembre",
                         "ce que je gagne avec Nike et Barbour"):
            self.assertTrue(self.ask(question).get("clarify"), question)
        self.http.assert_not_called()
        self.answer(plan("profit", "impossible"))
        self.assertTrue(self.ask("et les chinos ?").get("clarify"))

    def test_same_weekdays_and_month_to_date(self):
        self.answer(plan("sales"))
        msg = self.ask("compare mes ventes cette semaine et la semaine dernière")["message"]
        self.assertIn("07/12/2026 – 10/12/2026", msg)
        msg = self.ask("mes ventes ce mois par rapport au mois dernier")["message"]
        self.assertIn("01/11/2026 – 17/11/2026", msg)

    def test_compare(self):
        self.answer(plan("sales", mode="evolution"))
        data = self.ask("je progresse sur les 3 derniers jours ?")
        self.assertIn("2 contre 0 (+2)", data["message"])
        self.assertIn("12/12/2026", data["message"])
        self.answer(plan("suite", mode="evolution"))
        self.assertIn("2 contre 0", self.ask("et je fais mieux qu’avant ?")["message"])
        self.answer(plan("profit", mode="evolution"))
        self.assertIn("coûts d’achat manquent", self.ask("je fais mieux côté gains ?")["message"])

    def test_rank_and_stock(self):
        self.answer(plan("profit", "classement"))
        data = self.ask("Qui me laisse le plus d’oseille dans mon dressing ?")
        self.assertLess(data["message"].index("Nike"), data["message"].index("Barbour"))
        self.answer(plan("stock"))
        self.assertIn("42,00 €", self.ask("il dort combien dans mes placards ?")["message"])

    def test_definitions_and_uncertainty(self):
        self.answer(plan("basket", mode="definition"))
        self.assertIn("divisé", self.ask("ça veut dire quoi le ticket moyen ?")["message"])
        self.answer(plan("argent"))
        self.assertTrue(self.ask("j’en suis où niveau thunes ?")["clarify"])
