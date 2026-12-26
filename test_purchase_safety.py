import sqlite3
import tempfile
from pathlib import Path
from purchase import protection
import unittest
from unittest.mock import patch, MagicMock

from purchase import db, queue, safety, reconcile, worker


class PurchaseSafetyTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        self.con.row_factory = sqlite3.Row
        db.migrate_purchase(self.con)
        stamp = db.now_iso()
        db.insert(self.con, "purchase_clients", dict(id="c", name="Test", daily_limit_eur=100,
            per_purchase_limit_eur=80, consent_accepted_at=stamp, created_at=stamp, updated_at=stamp))
        db.insert(self.con, "purchase_rules", dict(id="r", client_id="c", name="Test",
            mode="auto", max_price_eur=75, created_at=stamp, updated_at=stamp))
        self.client = db.fetch_one(self.con, "SELECT * FROM purchase_clients")
        self.rule = db.fetch_one(self.con, "SELECT * FROM purchase_rules")
        for i in (101, 102):
            queue.enqueue_purchase(self.con, client_id="c", rule=self.rule,
                item=dict(id=i, price=60, url=f"https://www.vinted.fr/items/{i}-test"))
        self.con.commit()
        self.job = queue.claim_next_job(self.con, "test")
        self.cfg = {"purchase_enabled": True}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        key = Path(tmp.name) / "key"
        key.write_bytes(b"x" * 32)
        key.chmod(0o600)
        p = patch.object(protection, "KEY", key)
        p.start()
        self.addCleanup(p.stop)
        p = patch("purchase.analysis.veto", return_value="")
        p.start()
        self.addCleanup(p.stop)
        now = int(protection.time.time())
        with patch.object(protection.time, "time", return_value=now-1):
            code = protection.otp(protection.seed(key.read_bytes()), now-1)
            self.assertTrue(protection.authorize(self.con, self.client, self.rule, code, 10000, 300))

    def reserve(self, total=70):
        return safety.reserve(self.con, self.job, self.client, self.rule, total, lambda: self.cfg)

    def test_stop_after_reservation(self):
        self.assertTrue(self.reserve())
        protection.stop(self.con)
        self.assertFalse(safety.still_authorized(self.con,self.job,self.client,self.rule,lambda:self.cfg))

    def test_secret_permissions(self):
        protection.KEY.chmod(0o644)
        self.assertFalse(self.reserve())

    def test_expiry(self):
        with patch.object(protection.time, "time", return_value=protection.state(self.con)["expires"]):
            self.assertFalse(self.reserve())

    def test_replay(self):
        ts = protection.state(self.con)["issued"]
        with patch.object(protection.time, "time", return_value=ts):
            code = protection.otp(protection.seed(protection.read_key()),ts)
            self.assertFalse(protection.authorize(self.con,self.client,self.rule,code,10000,300))

    def test_rate_limit(self):
        ts = protection.state(self.con)["issued"]+31
        with patch.object(protection.time, "time", return_value=ts):
            for _ in range(5):
                self.assertFalse(protection.authorize(self.con,self.client,self.rule,"bad",10000,300))
            code = protection.otp(protection.seed(protection.read_key()),ts)
            self.assertFalse(protection.authorize(self.con,self.client,self.rule,code,10000,300))

    def test_hourly_limit(self):
        ts = protection.state(self.con)["issued"]+31
        with patch.object(protection.time, "time", return_value=ts):
            code = protection.otp(protection.seed(protection.read_key()),ts)
            self.assertTrue(protection.authorize(self.con,self.client,self.rule,code,6500,300))
            job = dict(self.job, created_at=protection.datetime.fromtimestamp(ts,protection.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
            self.assertTrue(protection.allowed(self.con,job,self.client,self.rule,6500))
            self.assertFalse(protection.allowed(self.con,job,self.client,self.rule,6501))
            self.assertFalse(protection.allowed(self.con,self.job,self.client,self.rule,6000))

    def test_lock_does_not_extend_itself(self):
        for i in range(4):
            job = queue.enqueue_purchase(self.con,client_id="c",rule=self.rule,
                item=dict(id=200+i,price=60,url=f"https://www.vinted.fr/items/{200+i}"))
            worker._set_job(self.con,job["id"],status="action_requise",error_code="guard_locked")
        self.assertTrue(self.reserve())

    def test_three_incidents(self):
        for i in range(3):
            job = queue.enqueue_purchase(self.con,client_id="c",rule=self.rule,
                item=dict(id=120+i,price=60,url=f"https://www.vinted.fr/items/{120+i}"))
            worker._set_job(self.con,job["id"],status="failed")
        self.assertFalse(self.reserve())

    def test_mandate_tampering(self):
        with self.con:
            self.con.execute("UPDATE vt_guard SET ceiling=999999")
        self.assertFalse(self.reserve())

    def test_domain_and_id(self):
        for url in ("http://vinted.fr/items/101", "https://vinted.fr.example.org/items/101",
                    "https://vinted.fr@other.example/items/101", "https://vinted.fr/items/1012"):
            self.assertFalse(safety.trusted(url, 101))

    def test_amounts(self):
        for value in (0, -1, 59, 75.01, 70.001, "NaN", "Infinity", None):
            self.assertFalse(self.reserve(value))
        self.assertTrue(self.reserve(75))

    def test_disabled(self):
        for cfg in ({}, {"purchase_enabled": False}, {"purchase_enabled": True, "purchase_global_kill_switch": True}):
            self.cfg = cfg
            self.assertFalse(self.reserve())

    def test_revoked(self):
        self.con.execute("UPDATE purchase_clients SET kill_switch=1")
        self.con.commit()
        self.assertFalse(self.reserve())

    def test_race(self):
        stale = self.job.copy()
        self.assertTrue(self.reserve())
        self.job = stale
        self.assertFalse(self.reserve())

    def test_unresolved(self):
        self.assertTrue(self.reserve())
        worker._set_job(self.con, self.job["id"], status="action_requise")
        self.assertIsNone(queue.claim_next_job(self.con, "other"))
        reconcile.resolve(self.con, self.job["id"], "70.00")
        with self.assertRaises(ValueError):
            reconcile.resolve(self.con, self.job["id"], "70.00")
        self.assertEqual(self.con.execute("SELECT SUM(amount_eur) FROM purchase_spend").fetchone()[0], 70)
        self.assertEqual(self.con.execute("SELECT purchased_quantity FROM purchase_rules").fetchone()[0], 1)

    def test_no_debit(self):
        self.assertTrue(self.reserve())
        worker._set_job(self.con, self.job["id"], status="action_requise")
        reconcile.resolve(self.con, self.job["id"], None)
        self.assertNotEqual(queue.claim_next_job(self.con, "other")["id"], self.job["id"])

    def test_policy_changed(self):
        self.con.execute("UPDATE purchase_rules SET active=0")
        self.con.commit()
        self.assertFalse(self.reserve())

    def test_daily_bound(self):
        db.insert(self.con, "purchase_spend", dict(id="old", job_id="old", client_id="c",
            rule_id="r", amount_eur=31, spent_at=db.now_iso(), created_at=db.now_iso()))
        self.con.commit()
        self.assertFalse(self.reserve(70))
        self.assertTrue(self.reserve(69))

    def test_mandatory_limit(self):
        self.con.execute("UPDATE purchase_clients SET per_purchase_limit_eur=0")
        self.con.commit()
        self.client["per_purchase_limit_eur"] = 0
        self.assertFalse(self.reserve())

    def test_checkout_rejects_ambiguity(self):
        page = MagicMock(url="https://www.vinted.fr/checkout")
        page.locator.return_value.count.return_value = 2
        self.assertIsNone(worker._checkout(page, 101))
        page.get_by_role.assert_not_called()

    def test_timeout_after_click(self):
        browser = MagicMock()
        page = browser.return_value.__enter__.return_value.chromium.launch.return_value.new_context.return_value.new_page.return_value
        page.url = self.job["item_url"]
        click = page.get_by_role.return_value.click
        click.side_effect = TimeoutError("network timeout")
        with patch.multiple(worker, create=True, HAS_PLAYWRIGHT=True, sync_playwright=browser,
                _load_storage_state=lambda c: {"cookies":[]}, _proxy_allow=lambda c: True,
                _sleep_human=lambda: None, _is_captcha=lambda p: False, _is_login_page=lambda p: False,
                _is_available=lambda p: True, _extract_price_eur=lambda p: 60,
                _click_buy=lambda p: True, _checkout=lambda p, i: ("Payer 70,00 €", 70)), \
                patch("tracker.load_config", create=True, return_value=self.cfg):
            worker.process_job(self.con, lambda msg: None, self.job)
        click.assert_called_once()
        job = db.fetch_one(self.con, "SELECT * FROM purchase_jobs WHERE id=?", (self.job["id"],))
        self.assertEqual(job["error_code"], "payment_uncertain")
        self.assertEqual(job["status"], "action_requise")
        self.assertIsNone(job["payment_confirmed_at"])
        self.assertIsNone(queue.claim_next_job(self.con, "other"))
