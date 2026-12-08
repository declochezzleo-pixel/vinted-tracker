"""Scénario de bout en bout des notifications du navigateur (nécessite Playwright + Chromium).

    python3 -m pip install playwright && python3 -m playwright install chromium
    python3 tests/browser_notifications.py

Vérifie : une notification par annonce, aucune en double (même annonce sur deux filtres), clic = URL
Vinted exacte, bouton couper/réactiver, et signal envoyé au serveur pour éviter le doublon macOS.
"""
import os
import sys
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import T, L, TempEnv, add_tracker, item  # noqa: E402
import server as S  # noqa: E402

STUB = """
window.__notes = []; window.__opened = [];
class FakeNotification {
  constructor(title, opts) { this.title = title; this.opts = opts || {}; window.__notes.push(this); }
  close() {}
  static requestPermission() { return Promise.resolve('granted'); }
}
FakeNotification.permission = 'granted';
window.Notification = FakeNotification;
window.open = (url) => { window.__opened.push(url); return {}; };
"""


def publish(con, tracker, i):
    d = T.parse_item(item(i), "https://www.vinted.fr")
    T.insert_item(con, tracker, "www.vinted.fr", d, T.iso(T.now()))
    # même règle que le flux direct : une seule publication par identifiant
    if not con.execute("SELECT 1 FROM items WHERE id=? AND live_seen=1", (i,)).fetchone():
        T.mark_live(con, i, tracker)
    con.commit()


def main():
    from playwright.sync_api import sync_playwright
    env = TempEnv(notif_mac="toutes")
    con = T.db()
    add_tracker(con, "A", "https://www.vinted.fr/catalog?search_text=a")
    add_tracker(con, "B", "https://www.vinted.fr/catalog?search_text=b")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    checks = []

    def check(name, ok, detail=""):
        checks.append(ok)
        print(("OK   " if ok else "ÉCHEC"), name, detail)

    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script(STUB)
        page.goto(base + "/feed")
        page.wait_for_timeout(1500)
        check("signal navigateur reçu par le serveur", bool(L.STATE.get("browser_notif_at")))

        publish(con, "A", 501)
        publish(con, "B", 501)          # même annonce trouvée par un 2e filtre
        publish(con, "A", 502)
        page.wait_for_timeout(2500)
        notes = page.evaluate("window.__notes.map(n => ({t: n.title, tag: n.opts.tag}))")
        check("une notification par annonce, sans doublon", [n["tag"] for n in notes] == ["vinted-501", "vinted-502"],
              str(notes))
        page.evaluate("window.__notes[0].onclick({preventDefault(){}})")
        opened = page.evaluate("window.__opened")
        check("clic = URL exacte de l'annonce", opened == ["https://www.vinted.fr/items/501-article"], str(opened))

        page.click("#notifToggle")
        page.wait_for_timeout(500)
        check("bouton : coupées côté serveur", T.load_config()["notifications"] is False)
        check("libellé du bouton", "coupées" in page.inner_text("#notifToggle"))
        publish(con, "A", 503)
        page.wait_for_timeout(2000)
        check("coupées : aucune notification", page.evaluate("window.__notes.length") == 2)
        check("coupées : l'annonce reste dans le flux", "Article 503" in page.inner_text("#feed"))

        page.click("#notifToggle")
        page.wait_for_timeout(500)
        publish(con, "A", 504)
        page.wait_for_timeout(2000)
        tags = page.evaluate("window.__notes.map(n => n.opts.tag)")
        check("réactivées : notifications reprises", tags[-1] == "vinted-504", str(tags))
        page.reload()
        page.wait_for_timeout(1500)
        check("après rechargement : pas de rejeu des anciennes annonces", page.evaluate("window.__notes.length") == 0)
        check("aucune erreur JavaScript", not errors, str(errors))
        b.close()
    srv.shutdown()
    con.close()
    env.close()
    print(f"\n{sum(checks)}/{len(checks)} vérifications réussies")
    sys.exit(0 if all(checks) else 1)


if __name__ == "__main__":
    main()
