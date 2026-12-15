import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from helpers import T, TempEnv, add_tracker
import server


@patch.object(server, "summaries_enabled", True)
class SummaryTests(unittest.TestCase):
    def setUp(self):
        env = TempEnv()
        self.addCleanup(env.close)
        self.db = T.db()
        self.addCleanup(self.db.close)

    def test_filters_config_and_expiry(self):
        cache = server.Summary(lambda con, cfg: object(), "filter")
        with patch.object(server.time, "monotonic", return_value=100) as clock:
            a = cache.get(self.db, {})
            clock.return_value += 41
            self.assertIs(cache.get(self.db, {}), a)
            b = cache.get(self.db, {}, warm=True)
            self.assertIsNot(b, a)
            add_tracker(self.db, "Veste", "https://www.vinted.fr/catalog")
            c = cache.get(self.db, {})
            self.assertIsNot(c, b)
            d = cache.get(self.db, {"prix": 30})
            self.assertIsNot(d, c)
            clock.return_value += 80
            self.assertIsNot(cache.get(self.db, {"prix": 30}), d)

    def test_concurrent_reads(self):
        cache = server.Summary(lambda con, cfg: object(), "filter")
        def read(i):
            con = T.db()
            try:
                return cache.get(con, {})
            finally:
                con.close()
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(len(set(pool.map(read, range(8)))), 1)
