"""Opportunités façon ResellTrack (Scan, Niche, Flux, Modèles, Top Vendeurs, Traces, Favoris) dans un vrai navigateur.

    python3 tests/browser_scan.py
"""
import os
import random
import sys
import threading
from datetime import timedelta
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
T = helpers.T
import server as SV  # noqa: E402
import scans as S  # noqa: E402
from browser_common import Run  # noqa: E402

MODELS = {"Burberry": ["Kensington", "Chelsea", "Westminster"], "Aquascutum": ["Kingsway", "Corby"],
          "Gloverall": ["Duffle court"], "Zara": ["Trench basique"]}
COLORS = ["beige", "noir", "kaki", "marine"]


def seed(con):
    """Un scan « Trenchs » avec 4 marques, des ventes réparties sur 6 jours et 12 vendeurs."""
    rnd = random.Random(4)
    for vid, name in (("364", "Burberry"), ("5821", "Aquascutum"), ("4", "Zara")):
        con.execute("INSERT OR IGNORE INTO ref_labels (kind, vid, name) VALUES ('brand', ?, ?)", (vid, name))
    c = {"search_text": "", "catalog": ["1834"], "brand": [], "status": ["2"], "price_from": 80.0, "price_to": None,
         "domains": list(S.REGIONS["ouest"][1]), "extra": []}
    name = S.create(con, c)
    con.execute("UPDATE trackers SET created_at=?, active=0 WHERE name=?", (T.iso(T.now() - timedelta(days=6)), name))
    now = T.now()
    i = 1000
    for brand, models in MODELS.items():
        n = {"Burberry": 40, "Aquascutum": 22, "Gloverall": 4, "Zara": 18}[brand]
        rate = {"Burberry": .6, "Aquascutum": .4, "Gloverall": .5, "Zara": .2}[brand]
        for k in range(n):
            i += 1
            sold = rnd.random() < rate
            seen = now - timedelta(days=rnd.uniform(1, 6))
            sold_at = seen + timedelta(hours=rnd.uniform(3, 60)) if sold else None
            if sold_at and sold_at > now:
                sold_at = now - timedelta(minutes=30)
            price = {"Burberry": 180, "Aquascutum": 140, "Gloverall": 110, "Zara": 85}[brand] + rnd.randint(-30, 40)
            model = models[k % len(models)]
            seller = 500 + rnd.randint(0, 11)
            con.execute("""INSERT INTO items (id, tracker, domain, title, brand, size, condition, price, currency, url, photo,
                           photos, first_seen, last_seen, status, sold_at, seller_id, seller_login, catalog_id, favs)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (i, name, rnd.choice(["www.vinted.fr", "www.vinted.de", "www.vinted.it"]),
                         f"Trench {brand} {model} {COLORS[k % 4]} {rnd.choice(['T38', 'taille M', 'L', '40'])}", brand,
                         rnd.choice(["S", "M", "L", "38", "40"]), "Très bon état", float(price), "EUR",
                         f"https://www.vinted.fr/items/{i}", None, "[]", T.iso(seen), T.iso(seen),
                         "sold" if sold else "active", T.iso(sold_at) if sold else None, seller, f"vendeur{seller - 499}", 1834,
                         rnd.randint(0, 30)))
    con.commit()
    return name


def main():
    from playwright.sync_api import sync_playwright
    env = helpers.TempEnv()
    con = T.db()
    S.ensure(con)
    helpers.add_tracker(con, "Mon filtre Aquascutum", "https://www.vinted.fr/catalog?search_text=aquascutum")
    name = seed(con)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), SV.Handler)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    run = Run("scan")
    check = run.check
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = run.new_context(b, viewport={"width": 1440, "height": 1000})
        page = run.page = ctx.new_page()
        page.goto(base + "/opportunities")
        check("/opportunities redirige vers Marques de niche", page.url.endswith("/opportunities/niches"), page.url)
        subs = [x.strip() for x in page.locator("#navopp .nav.sub .t").all_text_contents()]
        check("rubrique Opportunités et ses sous-pages", subs == ["Top Vendeurs", "Catégories", "Favoris"], str(subs))
        page.goto(base + "/opportunities/scan")          # plus au menu, toujours accessible
        check("bouton « + Créer un filtre »", page.locator(".top a.btn.pri", has_text="Créer un filtre").count() == 1)
        check("historique : le scan est listé", page.locator("#hist tbody tr").count() == 1)
        run.snap("scan-liste")

        # nouveau scan depuis le formulaire
        page.locator("#scat summary").click()
        page.fill("#scat-q", "Trenchs")
        page.locator("#scat-levels label", has_text="Hommes").first.locator("input").check()
        page.fill("#spmin", "60")
        chips = page.locator("#schips .cpill").all_inner_texts()
        check("chips des filtres actifs", any("≥ 60 €" in c for c in chips) and any("Europe de l'Ouest" in c for c in chips), str(chips))
        page.locator("#sf button[type=submit]").click()
        page.wait_for_load_state()
        check("scan lancé, page du scan ouverte", "/opportunities/scan/view" in page.url and
              page.locator("h1").inner_text().startswith("Trenchs"), page.url)
        check("statut « Collecte en cours »", "COLLECTE EN COURS" in page.locator(".shead .sub").inner_text().upper())
        n_scans = con.execute("SELECT COUNT(*) FROM trackers WHERE kind='scan'").fetchone()[0]
        check("deux scans en base (kind=scan)", n_scans == 2, n_scans)

        # page du scan existant : Overview
        page.goto(f"{base}/opportunities/scan/view?name={name}")
        check("pastilles des critères", page.locator(".cpill").count() >= 3)
        check("cartes Overview", page.locator(".kpi").count() == 4)
        check("top marque = Burberry", "Burberry" in page.locator(".three .card").first.inner_text())
        run.snap("scan-overview")

        # Niche
        page.click(".otabs a:has-text('Niche')")
        page.wait_for_selector("#ntable tbody tr")
        first = page.locator("#ntable tbody tr").first.inner_text()
        check("niche Burberry en tête, badge « Bonne niche »", "Burberry" in first and "BONNE NICHE" in first.upper(), first)
        sandro = page.locator("#ntable tbody tr", has_text="Gloverall").inner_text()
        check("« Faible » sous 5 produits", "FAIBLE" in sandro.upper(), sandro)
        page.click("#ntable th[data-k=avg_price]")
        prices = page.locator("#ntable tbody tr td:nth-child(3)").all_inner_texts()
        check("tri par prix moyen", prices[0].startswith("1") or prices[0].startswith("2"), str(prices))
        page.click("#nnew")
        names = " ".join(page.locator("#ntable tbody tr td:first-child b").all_inner_texts())
        check("Nouvelles marques uniquement : sans mes filtres ni grand public",
              names == "Gloverall", names)
        page.click("#nnew")
        page.click("summary:has-text('Colonnes')")
        page.locator("[data-col=adds_day]").uncheck()
        check("menu Colonnes masque une colonne", page.locator("#ntable th", has_text="Ajouts/jour").count() == 0)
        page.locator("[data-col=adds_day]").check()
        page.click("summary:has-text('Colonnes')")
        page.click("summary:has-text('Filtres avancés')")
        page.fill("[data-min=n]", "20")
        page.click("#napply")
        rows = page.locator("#ntable tbody tr").count()
        check("filtres avancés (≥ 20 produits)", rows == 2, rows)
        page.click("summary:has-text('Filtres avancés')")
        page.click("#nreset")
        check("réinitialiser referme le menu", page.locator(".afp").is_hidden())
        page.locator("#ntable tbody tr", has_text="Burberry").locator("[data-flux]").click()
        page.wait_for_selector("#drawer .it")
        check("tiroir Flux de ventes", "Flux de ventes – Burberry" in page.locator("#drawer h2").inner_text())
        check("cartes de vente avec drapeau", page.locator("#drawer .it .flag").first.inner_text() != "")
        run.snap("scan-flux")
        page.keyboard.press("Escape")
        check("tiroir fermé par Échap", page.locator("#drawer").is_hidden())
        page.locator("#ntable tbody tr", has_text="Burberry").locator("[data-fav]").click()
        page.wait_for_timeout(300)
        run.snap("scan-niche")
        href = page.locator("#ntable tbody tr", has_text="Burberry").locator("a", has_text="Créer le filtre").get_attribute("href")
        page.goto(base + href)
        check("Créer le filtre : titre depuis le scan", page.locator("h1").inner_text() == "Nouveau filtre · Depuis ton scan")
        check("dossier = nom du scan", page.input_value("#fd").startswith("Trenchs"), page.input_value("#fd"))
        check("marque par identifiant", "Burberry" in page.locator(".tagbox[data-name=brand]").inner_text())
        page.wait_for_selector("#pvnow:not([hidden])")
        check("« Ce filtre en ce moment »", "annonces/jour" in page.locator("#pvnow").inner_text())
        page.wait_for_selector("#objbox:not([hidden])")
        before = page.locator("#objp").inner_text()
        page.locator("#objc").fill("3")
        after = page.locator("#objp").inner_text()
        check("curseur Ton objectif → prix d'achat conseillé", before != after and after.endswith("€"), f"{before} → {after}")
        page.click("#objapply")
        check("objectif appliqué au prix max", page.input_value("#fmax") == after.replace(" €", ""), page.input_value("#fmax"))
        run.snap("filtre-depuis-scan")

        # Modèles
        page.goto(f"{base}/opportunities/scan/view?name={name}&tab=modeles")
        page.wait_for_selector(".mcard")
        titles = page.locator(".mcard h3").all_inner_texts()
        check("modèles détectés", any("kensington" in t.lower() for t in titles), str(titles))
        x1 = page.locator(".mcard .mflow div").first.inner_text()
        page.locator("#mcoef").fill("4")
        x2 = page.locator(".mcard .mflow div").first.inner_text()
        check("curseur Objectif recalcule « Achète sous »", x1 != x2, f"{x1} / {x2}")
        page.click("[data-view=table]")
        check("vue Tableau", page.locator("#mtable tbody tr").count() >= 3)
        page.click("[data-view=cards]")
        run.snap("scan-modeles")

        # Top Vendeurs et page vendeur
        import marche as MK
        MK.ensure(con)
        sids = [r[0] for r in con.execute("SELECT DISTINCT seller_id FROM items WHERE seller_id IS NOT NULL LIMIT 5")]
        for n, sid in enumerate(sids):
            MK.store_profile(con, sid, {"login": f"v{sid}", "given_item_count": 10, "item_count": 6}, T.iso(T.now() - timedelta(days=1)))
            MK.store_profile(con, sid, {"login": f"v{sid}", "given_item_count": 12 + 3 * n, "item_count": 6}, T.iso(T.now()))
        con.commit()
        page.goto(base + "/opportunities/sellers?vue=rythme")
        check("classement des vendeurs", page.locator("table.otable tbody tr").count() == len(sids) >= 5)
        check("mention du compteur de ventes", "compteur de ventes" in page.content())
        run.snap("top-vendeurs")
        page.goto(base + "/opportunities/categories")
        check("page Catégories", "se vendent le mieux" in page.content())
        run.snap("categories")
        page.goto(base + "/opportunities/sellers")
        check("découverte : profils actifs proposés", page.locator("table.otable tbody tr").count() >= 1)
        page.goto(base + "/opportunities/sellers?vue=rythme")
        page.locator("table.otable tbody tr").first.locator("a.btn", has_text="Détails").click()
        page.wait_for_load_state()
        check("page vendeur : cartes avec variation", page.locator(".kpi").count() == 5)
        check("lien Voir sur Vinted", page.locator("a", has_text="Voir sur Vinted").count() == 1)
        run.snap("page-vendeur")
        page.click("button:has-text('Suivre ce vendeur')")
        page.wait_for_load_state()
        page.goto(base + "/opportunities/traces")
        check("trace vendeur + traces de niche", page.locator(".trc").count() == 2)
        run.snap("traces")

        # Favoris
        page.goto(base + "/opportunities/favorites")
        check("niche mise en favori", "Burberry" in page.locator(".favgrid").inner_text())
        page.fill(".newfold input", "Trenchs")
        page.click(".newfold button")
        page.wait_for_load_state()
        page.goto(base + "/opportunities/favorites")
        page.locator(".favc select").first.select_option("Trenchs")
        page.wait_for_load_state()
        check("favori rangé dans un dossier", "Trenchs" in page.locator(".favside").inner_text() and
              page.locator(".favside .fold span").first.inner_text() == "1")
        run.snap("favoris")
        check("aucune erreur JavaScript", not run.js_errors(), str(run.js_errors()))
        b.close()
    con.close()
    env.close()
    sys.exit(run.finish())


if __name__ == "__main__":
    main()
