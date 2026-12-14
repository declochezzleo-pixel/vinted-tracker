import io
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import T, TempEnv  # noqa: E402
import server as S  # noqa: E402
from purchase import link as PL  # noqa: E402
from purchase.crypto import decrypt_json  # noqa: E402
from purchase.db import migrate_purchase, insert, now_iso  # noqa: E402

COOKIES = [
    {"name": "refresh_token_web", "value": "refresh-test-unique-1234", "domain": ".vinted.fr", "path": "/", "secure": True,
     "httpOnly": True, "sameSite": "lax", "expirationDate": 1900000000},
    {"name": "access_token_web", "value": "a1", "domain": ".vinted.fr", "path": "/", "secure": True,
     "httpOnly": True, "sameSite": "no_restriction"},
    {"name": "autre", "value": "x", "domain": ".google.com", "path": "/"},
]


class Liaison(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv()
        self.addCleanup(self.env.close)
        import purchase.crypto as C
        self._kf = C.KEY_FILE
        C.KEY_FILE = os.path.join(self.env.dir if hasattr(self.env, "dir") else os.environ.get("TMPDIR", "/tmp"),
                                  f"key-{os.getpid()}-{id(self)}")
        self.addCleanup(lambda: (os.path.exists(C.KEY_FILE) and os.remove(C.KEY_FILE), setattr(C, "KEY_FILE", self._kf)))
        self._env_key = os.environ.pop("PURCHASE_ENCRYPTION_KEY", None)
        self.addCleanup(lambda: self._env_key and os.environ.__setitem__("PURCHASE_ENCRYPTION_KEY", self._env_key))
        self.con = T.db()
        migrate_purchase(self.con)
        insert(self.con, "purchase_clients", {"id": "c1", "name": "Léo", "api_token": "x" * 32, "daily_limit_eur": 0,
                                              "weekly_limit_eur": 0, "monthly_limit_eur": 0, "per_purchase_limit_eur": 0,
                                              "kill_switch": 0, "created_at": now_iso(), "updated_at": now_iso()})
        self.con.commit()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def post(self, code, cookies, origin="chrome-extension://abcdef"):
        req = urllib.request.Request(self.base + "/api/vinted-link", method="POST",
                                     data=json.dumps({"cookies": cookies, "user_agent": "UA Chrome 131"}).encode(),
                                     headers={"Content-Type": "application/json", "X-Link-Code": code, "Origin": origin})
        try:
            r = urllib.request.urlopen(req, timeout=10)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_extension_links_session_encrypted(self):
        code, js = self.post("x" * 32, COOKIES)
        self.assertEqual(code, 200, js)
        self.assertEqual(js["name"], "Léo")
        row = self.con.execute("SELECT session_state, user_agent FROM purchase_clients WHERE id='c1'").fetchone()
        self.assertNotIn(b"refresh-test-unique-1234", bytes(row[0]) if isinstance(row[0], (bytes, bytearray)) else str(row[0]).encode())
        state = decrypt_json(row[0])
        names = {c["name"]: c for c in state["cookies"]}
        self.assertEqual(set(names), {"refresh_token_web", "access_token_web"}, "seulement vinted.fr")
        self.assertEqual(names["refresh_token_web"]["sameSite"], "Lax")
        self.assertEqual(names["access_token_web"]["sameSite"], "None")
        self.assertEqual(names["access_token_web"]["expires"], -1)
        self.assertEqual(row[1], "UA Chrome 131")

    def test_wrong_code_refused(self):
        code, js = self.post("y" * 32, COOKIES)
        self.assertEqual(code, 401)
        self.assertIn("Code de liaison", js["error"])

    def test_not_logged_in_chrome_refused(self):
        code, js = self.post("x" * 32, [c for c in COOKIES if c["name"] != "refresh_token_web"])
        self.assertEqual(code, 400)
        self.assertIn("pas connecté", js["error"])

    def test_extension_zip_and_settings_page(self):
        z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(self.base + "/extension-vinted.zip", timeout=10).read()))
        names = set(z.namelist())
        self.assertIn("vinted-tracker-liaison/manifest.json", names)
        manifest = json.loads(z.read("vinted-tracker-liaison/manifest.json"))
        self.assertIn("cookies", manifest["permissions"])
        self.assertTrue(all("vinted.fr" in h or "localhost" in h or "127.0.0.1" in h for h in manifest["host_permissions"]))
        html = urllib.request.urlopen(self.base + "/settings", timeout=10).read().decode()
        self.assertIn("Connecter Vinted", html)
        self.assertIn("la liaison se fait toute seule", html)
        self.assertIn("extension-vinted", html)
        self.assertIn("Pas encore relié", html)

    def test_local_key_created_once_and_private(self):
        import purchase.crypto as C
        from purchase.crypto import encrypt_json
        blob = encrypt_json({"a": 1})
        self.assertEqual(oct(os.stat(C.KEY_FILE).st_mode & 0o777), "0o600")
        self.assertEqual(decrypt_json(blob), {"a": 1}, "même clé relue au second usage")

    def test_window_login_detected_and_saved(self):
        import purchase.connect as PC
        saved = {}
        PC.ON_READY, old = (lambda cid, st: saved.update({cid: st})), PC.ON_READY
        self.addCleanup(setattr, PC, "ON_READY", old)
        reads = iter([[], [{"name": "anon_id", "domain": ".vinted.fr"}],
                      [{"name": "refresh_token_web", "domain": ".vinted.fr"}]])
        last = [{"name": "refresh_token_web", "domain": ".vinted.fr"}, {"name": "datadome", "domain": ".vinted.fr"},
                {"name": "autre", "domain": ".google.com"}]
        PC._set("c1", status="waiting", message="")
        import time as _t
        PC.time, real = type("T", (), {"time": staticmethod(_t.time), "sleep": staticmethod(lambda s: None)}), PC.time
        self.addCleanup(setattr, PC, "time", real)
        PC._wait("c1", lambda: next(reads, last), 60)
        self.assertEqual(PC.status("c1")["status"], "linked")
        self.assertEqual(sorted(c["name"] for c in saved["c1"]["cookies"]), ["datadome", "refresh_token_web"])

    def test_no_chrome_clear_message(self):
        import purchase.connect as PC
        old = PC.chrome_path
        PC.chrome_path = lambda: None
        self.addCleanup(setattr, PC, "chrome_path", old)
        self.assertIn("Google Chrome est introuvable", PC.start(self.con, "c9")["message"])

    def get_code(self, headers):
        req = urllib.request.Request(self.base + "/api/vinted-link/code", headers=headers)
        try:
            r = urllib.request.urlopen(req, timeout=10)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_extension_gets_code_web_pages_do_not(self):
        ok, js = self.get_code({"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "cors"})
        self.assertEqual((ok, js["code"]), (200, "x" * 32))
        self.assertEqual(self.get_code({"Origin": "chrome-extension://abc"})[0], 200)
        self.assertEqual(self.get_code({"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site",
                                        "Sec-Fetch-Mode": "cors"})[0], 403)
        self.assertEqual(self.get_code({"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"})[0], 403)

    def test_profile_created_for_extension_when_none(self):
        self.con.execute("DELETE FROM purchase_clients")
        self.con.commit()
        code = PL.default_code(self.con)
        self.assertEqual(PL.client_for_code(self.con, code)["name"], "Mon compte Vinted")
        self.assertEqual(PL.default_code(self.con), code, "un seul profil, même code")

    def test_code_created_when_missing(self):
        self.con.execute("UPDATE purchase_clients SET api_token=NULL")
        self.con.commit()
        code = PL.code_for(self.con, "c1")
        self.assertGreaterEqual(len(code), 16)
        self.assertEqual(PL.client_for_code(self.con, code)["id"], "c1")
        self.assertIsNone(PL.client_for_code(self.con, "court"))


if __name__ == "__main__":
    unittest.main()
