"""Découverte de marques de niche et création de filtres dans un vrai navigateur.

    python3 tests/browser_opportunities.py
"""
import os
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402  (ajoute la racine du projet au chemin d'import)
ROOT = helpers.ROOT
T = helpers.T
import server as S  # noqa: E402
import pepites as P  # noqa: E402
from browser_common import Run  # noqa: E402
from test_pepites import Base  # noqa: E402


class Seed(Base):
    """Réutilise le faux marché des tests : 2 pépites classées, 1 en observation, 1 grand public, 1 exclue."""

    def runTest(self):
        pass

    def build(self):
        self.seen("Fulsap", 5, brand_id=4242)
        self.m.add("Fulsap", 800, [(i, 60 + i % 15, 22) for i in range(1000, 1030)], brand_id=4242)
        self.seen("Noirmont", 5, brand_id=51, start=100)
        self.m.add("Noirmont", 2400, [(i, 45, 9) for i in range(2000, 2030)], brand_id=51)
        self.seen("Watchme", 5, brand_id=77, start=200)
        self.m.add("Watchme", 600, [(i, 30, 3) for i in range(3000, 3020)], brand_id=77)
        self.seen("Atelier Noir", 5, start=400)                      # nom générique : exclue, avec sa raison
        self.seen("Gros", 5, brand_id=8, start=300)
        self.m.add("Gros", 400000, [(i, 30, 3) for i in range(4000, 4004)], brand_id=8)
        self.measure_all()
        self.m.sold |= set(range(1000, 1022)) | set(range(2000, 2012))
        self.age(1.1)
        self.verify_all()
        self.age(7)
        self.con.execute("UPDATE pep_items SET title='Veste homme '||id,checked_at=?", (T.iso(T.now()),))
        for seller in (1, 2):
            self.con.execute("INSERT INTO sellers (id,found_at) VALUES (?,?)", (seller,T.iso(T.now())))
            for key in ("fulsap","noirmont"):
                self.con.execute("INSERT INTO seller_brands VALUES (?,?,1)", (seller,key))
        self.con.commit()


def main():
    from playwright.sync_api import sync_playwright
    seed = Seed()
    seed.setUp()
    seed.build()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    run = Run("opportunites")
    check = run.check
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = run.new_context(b, viewport={"width": 1400, "height": 1000})
        page = run.page = ctx.new_page()
        page.goto(base + "/opportunities/pepites")
        check("ancien lien redirigé", page.url.endswith("/opportunities/niches"))
        names = page.locator(".nf-line h3").all_inner_texts()
        check("meilleur taux en premier, marques exclues absentes", names == ["Fulsap", "Noirmont"], str(names))
        first = page.locator(".nf-line").first
        first.locator(".nf-show").click()
        check("ventes vérifiables", first.locator(".nf-examples a").count() == 6)
        first.locator(".nf-save").click()
        page.wait_for_selector('.nf-save[aria-pressed=true]')
        page.click("#nf-pins")
        check("favoris",page.locator(".nf-line").count()==1)
        page.click("#nf-pins")
        page.fill("#nf-text","noir")
        check("recherche",page.locator(".nf-line h3").all_inner_texts()==["Noirmont"])
        page.fill("#nf-text","")
        page.click("#nf-similar")
        check("deux dressings en commun", "2 dressings communs" in page.inner_text("#nf-others"))
        page.click("#nf-market")
        check("analyse publique", page.locator("#nf-public").is_visible())
        page.click("#nf-home")
        run.snap("opportunites")
        first.locator("a.btn.pri").click()
        page.wait_for_load_state()
        tags=page.eval_on_selector_all(".tagbox[data-name=brand] .tag", "t=>t.map(x=>x.dataset.v)")
        check("marque stricte",tags==["Fulsap #4242"],str(tags))
        check("mots-clés et plafond conservés",page.input_value("#fs")=="veste" and bool(page.input_value("#fmax")))
        check("nom de la niche", "Fulsap" in page.input_value("#fn"))
        mctx = run.new_context(b, viewport={"width": 390, "height": 844})
        mobile = mctx.new_page()
        mobile.goto(base + "/opportunities/pepites")
        overflow = mobile.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("mobile : pas de débordement de page", overflow <= 1, f"{overflow}px")
        check("aucune erreur JavaScript", not run.js_errors(), str(run.js_errors()))
        srv.shutdown()
        seed.tearDown()
        run.finish()


if __name__ == "__main__":
    unittest.TestCase.maxDiff = None
    main()
