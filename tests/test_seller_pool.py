"""Présélection hors filtres et passage aux compteurs Vinted."""
from datetime import timedelta
import unittest

from helpers import T, TempEnv
import marche as MK
import seller_pool as SP


class Pool(unittest.TestCase):
    def setUp(self):
        env = TempEnv()
        self.addCleanup(env.close)
        self.db = T.db()
        self.addCleanup(self.db.close)
        MK.ensure(self.db)

    def add(self, item, seller, age=1, sold=False, tracker=MK.EXPLORATION):
        stamp = T.iso(T.now()-timedelta(days=age))
        self.db.execute("""INSERT INTO items(id,tracker,seller_id,domain,first_seen,status,sold_at)
                          VALUES(?,?,?,'www.vinted.fr',?,?,?)""",
                        (item, tracker, seller, stamp, 'sold' if sold else 'active', stamp if sold else None))

    def test_independent_coverage(self):
        self.add(1, 42, sold=True)
        self.add(1, 42, sold=True, tracker="pull RL")
        self.add(2, 43, sold=True, tracker="pull RL")
        self.add(3, 44, age=16, sold=True)
        self.add(4, None)
        self.add(5, 45, sold=True)
        self.add(6, 45, sold=True)
        SP.refresh(self.db)
        data = SP.coverage(self.db)
        self.assertEqual((data['sellers'], data['listings'], data['selling']), (2,3,1))
        self.assertEqual(SP.shortlist(self.db)[0]['sales'], 2)
        self.db.execute("INSERT INTO mk_sample(item_id,st48,first_seen) VALUES(1,'sold',datetime('now'))")
        SP.refresh(self.db)
        self.assertEqual(SP.coverage(self.db)['selling'], 2)

    def test_progress_and_rechecks(self):
        self.add(1, 42, sold=True)
        for i in range(2, 7):
            self.add(i, 43, age=i)
        SP.refresh(self.db)
        self.assertEqual(MK.next_candidate(self.db, {}), (42, "catalogue"))
        self.assertEqual(SP.shortlist(self.db)[1]['sales'], 0)
        cfg = {"vendeurs_suivis_max": 1}
        MK.store_profile(self.db,42,{"given_item_count": 250},T.iso(T.now()-timedelta(days=1)))
        self.assertIsNone(MK.next_candidate(self.db,cfg))
        MK.store_profile(self.db,42,{"given_item_count": 258},T.iso(T.now()))
        self.assertEqual(MK.next_candidate(self.db,cfg), (43, "catalogue"))
        SP.refresh(self.db)
        self.assertEqual([r["seller_id"] for r in SP.shortlist(self.db)], [43])

    def test_shortlist_feeds_actual_profile_queue(self):
        from test_marche import FakeVinted
        from unittest.mock import patch
        self.add(10, 52, sold=True)
        self.add(11, 57, sold=True)
        SP.refresh(self.db)
        v = FakeVinted()
        with patch.object(MK, "_clients", {}), patch.object(MK, "STATE", dict(MK.STATE, wrr={})), \
                patch.object(MK, "next_action", return_value="nouveau"):
            for _ in range(2):
                MK.run_once(self.db, {}, factory=lambda *args: v, force=True)
        self.assertEqual(v.calls, [("user", 52), ("user", 57)])
        self.assertEqual(MK.seller_counts(self.db, {})["profiles"], 2)
        self.assertEqual(SP.shortlist(self.db), [])

    def test_empty(self):
        SP.refresh(self.db)
        self.assertEqual(SP.coverage(self.db)["sellers"], 0)
        self.assertIsNone(SP.candidate(self.db))
