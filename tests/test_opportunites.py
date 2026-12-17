"""Page Opportunités : pas de marques trop bon marché (pas de bénéfice) ni de grandes marques par défaut."""
import threading
import unittest
import urllib.request
from datetime import timedelta
from http.server import ThreadingHTTPServer

from helpers import T, TempEnv, add_tracker, op_data
import pepites as P
import server as S
from test_pepites import Base as PepBase


COULEURS = ("noir", "bleu", "vert", "gris", "brun", "ecru", "kaki", "rouge", "beige", "marine", "camel", "bordeaux")


def fill(con, brand, price, n=40, sold=20, title="veste homme", tracker="Mon filtre", start=1, vary=False):
    """n annonces de la marque, dont `sold` vendues en 1 jour au prix `price`.
    vary : titres différents (couleurs), comme de vraies annonces d'occasion ; sinon titres identiques au numéro près."""
    now = T.now()
    for i in range(start, start + n):
        is_sold = i - start < sold
        label = f"{title} {COULEURS[i % len(COULEURS)]}" if vary else title
        con.execute("""INSERT INTO items (id, tracker, domain, title, brand, price, currency, url, first_seen, status, sold_at, favs)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (i, tracker, "www.vinted.fr", f"{brand} {label} {i}", brand, price, "EUR", "u",
                     T.iso(now - timedelta(days=3)), "sold" if is_sold else "active",
                     T.iso(now - timedelta(days=2)) if is_sold else None, 12))
    # Les articles de cette cohorte ont tous fait l’objet d’un contrôle après 48 h.
    con.execute("UPDATE items SET seller_id=id, last_checked=? WHERE tracker=? AND id>=? AND id<?",
                (T.iso(now), tracker, start, start + n))
    con.commit()


class Tables(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv(opportunite_prix_min=25)
        self.con = T.db()
        fill(self.con, "Ralph Lauren", 80, start=1)
        fill(self.con, "Barbour", 120, start=1000)
        fill(self.con, "Schott", 150, start=2000)
        fill(self.con, "Cheapo", 5, start=3000)            # se vend très bien… à 5 €
        fill(self.con, "Fulsap", 60, start=4000)

    def tearDown(self):
        self.con.close()
        self.env.close()

    def names(self, rows, key="name"):
        return {r[key] for r in rows}

    def test_brand_table_excludes_cheap_and_big_brands(self):
        brands = self.names([r for r in S.opportunity_rows(self.con, 40, T.load_config()) if r["kind"] == "marque"])
        self.assertEqual(brands, {"Fulsap"})
        with_big = self.names([r for r in S.opportunity_rows(self.con, 40, T.load_config(), include_big=True)
                               if r["kind"] == "marque"])
        self.assertEqual(with_big, {"Fulsap", "Ralph Lauren", "Barbour", "Schott"})
        self.assertNotIn("Cheapo", with_big, "trop bon marché, même en affichant les grandes marques")

    def test_product_trends_no_longer_dominated_by_big_brands(self):
        trends = S.product_trend_rows(self.con, T.load_config(), 30)
        self.assertEqual({r["brand"] for r in trends}, {"Fulsap"})
        self.assertTrue(all(r["resale"] >= 25 for r in trends))
        with_big = {r["brand"] for r in S.product_trend_rows(self.con, T.load_config(), 30, include_big=True)}
        self.assertEqual(with_big, {"Fulsap", "Ralph Lauren", "Barbour", "Schott"})

    def test_keywords_ignore_big_brand_listings(self):
        fill(self.con, "Fulsap", 60, n=12, sold=6, title="doudoune", start=10000)
        fill(self.con, "Ralph Lauren", 90, n=12, sold=6, title="doudoune", start=11000)
        words = [r for r in S.opportunity_rows(self.con, 40, T.load_config()) if r["kind"] == "mot"]
        doudoune = next(r for r in words if r["name"] == "doudoune")
        self.assertEqual(doudoune["total"], 12, "seulement Fulsap, sans les annonces Ralph Lauren")

    def test_measured_mainstream_brand_is_excluded_even_if_not_listed(self):
        fill(self.con, "Inconnue Mais Enorme", 70, start=5000)
        P.ensure(self.con)
        self.con.execute("""INSERT INTO pep_brands (key, name, status, first_seen, supply)
                            VALUES ('inconnue mais enorme', 'Inconnue Mais Enorme', 'grand_public', ?, 90000)""",
                         (T.iso(T.now()),))
        self.con.commit()
        brands = self.names([r for r in S.opportunity_rows(self.con, 40, T.load_config()) if r["kind"] == "marque"])
        self.assertNotIn("Inconnue Mais Enorme", brands)

    def test_categories_and_discovery_respect_price_floor(self):
        fill(self.con, "Lowcost", 4, n=30, sold=10, title="t-shirt femme", start=6000)
        cats = {r["name"] for r in S.category_trend_rows(self.con, 12, T.load_config())}
        self.assertNotIn("t-shirt · femme", cats)
        fill(self.con, "Explo Cheap", 6, n=15, sold=0, title="veste", tracker="__exploration__", start=7000, vary=True)
        fill(self.con, "Explo Good", 45, n=15, sold=0, title="veste", tracker="__exploration__", start=8000, vary=True)
        fill(self.con, "Nike", 45, n=15, sold=0, title="veste", tracker="__exploration__", start=9000, vary=True)
        cand = {r["brand"] for r in S.discovery_candidates(self.con, 12, T.load_config())}
        self.assertEqual(cand, {"Explo Good"})

    def test_discovery_skips_fakes_dropshipping_and_balances_categories(self):
        stamp = T.iso(T.now())

        def add(brand, title, n, start, price=lambda i: 45 + i % 7, seller=lambda i: i, cond="Très bon état"):
            for i in range(start, start + n):
                self.con.execute("""INSERT INTO items (id, tracker, domain, title, brand, price, currency, url, first_seen,
                                    status, favs, seller_id, condition) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                 (i, "__exploration__", "www.vinted.fr", title(i), brand, price(i), "EUR", "u", stamp,
                                  "active", 12, seller(i), cond))
        colour = lambda i: COULEURS[i % len(COULEURS)] + " " + COULEURS[(i // 12) % len(COULEURS)]
        add("UGG premium", lambda i: f"bottes ugg {colour(i)}", 20, 20000)                      # imitation
        add("Clonex", lambda i: f"Clonex veste mini taille {i % 4}", 20, 21000)                   # annonces clonées
        add("Dropco", lambda i: f"Dropco pull {colour(i)}", 20, 22000, price=lambda i: 50,
            cond="Neuf avec étiquette")                                                           # même prix, neuf
        add("Solo", lambda i: f"Solo veste {colour(i)}", 20, 23000, seller=lambda i: 1 if i % 2 else i)  # un vendeur
        add("Bonne Veste", lambda i: f"Bonne Veste veste {colour(i)}", 20, 24000)
        for k in range(6):                                                                         # six marques de sacs
            add(f"Sacoche {k}", lambda i, k=k: f"Sacoche {k} sac {colour(i)}", 20, 25000 + 100 * k)
        cand = S.discovery_candidates(self.con, 12, T.load_config())
        brands = {r["brand"] for r in cand}
        self.assertFalse(brands & {"UGG premium", "Clonex", "Dropco", "Solo"}, brands)
        self.assertIn("Bonne Veste", brands)
        self.assertEqual(sum(1 for r in cand if r["type"] == "sac"), 3, "un type ne prend pas plus d'un quart des pistes")
        self.assertEqual(cand[0]["brand"], "Bonne Veste", "les sacs passent après les vêtements")

    def test_threshold_is_configurable(self):
        T.save_config({"opportunite_prix_min": 3})
        brands = self.names([r for r in S.opportunity_rows(self.con, 40, T.load_config()) if r["kind"] == "marque"])
        self.assertIn("Cheapo", brands)

    def get(self, path):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            return urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}{path}", timeout=10).read().decode()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_page_only_new_brands_and_old_links(self):
        for path in ("/opportunities/niches", "/opportunities/pepites", "/opportunities/pepites?grandes=1"):
            html = self.get(path)
            self.assertEqual({b["brand"] for b in op_data(html)}, {"Fulsap"})
            self.assertNotIn('id="opcards"', html)
            self.assertIn('id="nf-similar"', html)

    def test_unchecked_inventory_cannot_confirm(self):
        self.con.execute("UPDATE items SET last_checked=NULL WHERE status='active'")
        self.con.commit()
        niche = S.niche_results(self.con, T.load_config())[0]
        self.assertEqual(niche["stage"], "early")
        self.assertIsNone(niche["buy"])
        self.assertIsNone(niche["rate"])

    def test_one_seller_cannot_create_a_trend(self):
        self.con.execute("UPDATE items SET seller_id=55")
        self.assertEqual(S.niche_results(self.con, T.load_config()), [])

    def test_bad_timing_removed_and_foreign_items_not_sales(self):
        self.con.execute("UPDATE items SET currency='USD' WHERE id BETWEEN 4000 AND 4005")
        self.con.execute("UPDATE items SET sold_at=first_seen WHERE id=4006")
        self.con.execute("UPDATE items SET status='gone' WHERE id>=4007 AND id<4020")
        self.assertEqual(S.niche_results(self.con, T.load_config()), [])

    def test_model_and_audience_across_languages(self):
        import niches as N
        def signature(title, catalog=None):
            return N.signature(dict(brand="SATISFY", title=title, catalog_id=catalog))
        self.assertEqual(signature("T-shirt MothTech noir femme"), signature("Moth Tech blue tee women"))
        self.assertEqual(signature("T-shirt MothTech", 5), ("homme", "t-shirt", "mothtech"))
        self.assertEqual(signature("Doudoune 10 ans"), ("enfant", "doudoune", ""))

    def test_prioritize_independent_market_with_normal_measurements(self):
        import niches as N
        cfg = T.load_config()
        fill(self.con, "Decouverte", 90, n=20, sold=0, title="trench", tracker="__exploration__", start=8100, vary=True)
        P.sync_brands(self.con, cfg)
        N.refresh_pool(self.con, cfg, S.FilterBrands(self.con))
        self.assertEqual(P.next_brand(self.con, cfg)["key"], "decouverte")
        self.assertNotIn("decouverte", {r["brand_key"] for r in S.niche_results(self.con, cfg)})
        self.assertFalse(P.request_analysis(self.con, "schott"))
        self.assertTrue(P.request_analysis(self.con, "fulsap"))
        self.assertEqual(P.next_brand(self.con,cfg)["key"], "fulsap")

    def test_niche_counts_a_listing_once_across_trackers(self):
        fill(self.con, "Fulsap", 60, tracker="Autre filtre", start=4000)
        niche = next(r for r in S.product_trend_rows(self.con, T.load_config()) if r["brand"] == "Fulsap")
        self.assertEqual((niche["sold"], niche["closed"]), (20, 40))

    def test_brands_already_in_my_filters_are_not_proposed(self):
        add_tracker(self.con, "Mes Fulsap", "https://www.vinted.fr/catalog?search_text=fulsap%20veste")
        self.assertEqual(op_data(self.get("/opportunities/pepites")), [])
        trends = S.product_trend_rows(self.con, T.load_config(), 30)
        self.assertEqual(trends, [], "pas de produit d'une marque déjà suivie")

    def test_brand_targeted_by_id_is_excluded(self):
        import filtres as F
        F.remember_labels(self.con, "brand", {"4242": "Fulsap"})
        add_tracker(self.con, "Strict", "https://www.vinted.fr/catalog?brand_ids[]=4242")
        self.assertEqual(op_data(self.get("/opportunities/pepites")), [])

    def test_cards_carry_what_the_ui_needs(self):
        b = op_data(self.get("/opportunities/pepites"))[0]
        for k in ("name","brand","type","sex","examples","buy","rate","days","price","supply","create","vinted"):
            self.assertIn(k, b)
        self.assertEqual(b["stage"], "confirmed")
        self.assertEqual(b["buy"], 27)
        # Les vraies catégories Vinted du type de pièce, dans le bon rayon, plutôt que tout le rayon Hommes.
        import filtres as F
        from urllib.parse import parse_qs, urlsplit
        cats = parse_qs(urlsplit(b["create"]).query)["niche_catalog"][0].split(",")
        tree = dict(F.CATALOGUE)
        self.assertTrue(cats and all(tree[c][0] == "Hommes" and len(tree[c]) > 2 for c in cats), cats)
        self.assertIn("niche_max=27", b["create"])


class PepitesPrice(PepBase):
    def test_cheap_brand_is_not_followed(self):
        self.seen("Cheapo", 5, brand_id=31)
        self.m.add("Cheapo", 2000, [(i, 5, 40) for i in range(1000, 1020)], brand_id=31)
        self.measure_all()
        self.assertEqual(self.brand("cheapo")["status"], "trop_bon_marche")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items").fetchone()[0], 0, "aucune requête de suivi gaspillée")

    def test_ranked_pepite_with_low_reliable_sale_price_is_dropped(self):
        T.save_config({"opportunite_prix_min": 25})
        self.seen("Mixte", 5, brand_id=32)
        # affichées à 30 € (passe le filtre d'entrée) mais vendues à 12 € : rien à gagner
        self.m.add("Mixte", 900, [(i, 30 if i >= 1012 else 12, 20) for i in range(1000, 1030)], brand_id=32)
        self.measure_all()
        self.m.sold |= set(range(1000, 1012))
        self.age(1.1)
        self.verify_all()
        self.age(7)
        ranked, watching, _ = P.ranking(self.con, T.load_config())
        self.assertEqual([m["name"] for m in ranked + watching], [])

    def test_good_price_brand_still_ranked(self):
        self.seen("Fulsap", 5, brand_id=4242)
        self.m.add("Fulsap", 800, [(i, 60, 20) for i in range(1000, 1030)], brand_id=4242)
        self.measure_all()
        self.m.sold |= set(range(1000, 1015))
        self.age(1.1)
        self.verify_all()
        self.age(7)
        self.assertEqual([m["name"] for m in P.ranking(self.con, T.load_config())[0]], ["Fulsap"])

    def test_barbour_schott_ralph_are_grand_public(self):
        big = P.mainstream(T.load_config())
        for b in ("ralph lauren", "polo ralph lauren", "barbour", "schott", "schott nyc"):
            self.assertIn(b, big)


if __name__ == "__main__":
    unittest.main()


class Rotation(unittest.TestCase):
    def test_all_clothing_types_and_styles(self):
        import discovery as Dv
        import pepites as P2
        for qs in ([q for q, _ in Dv.QUERIES], list(P2.BASE_QUERIES)):
            for q in ("pull", "jean", "baskets", "sac", "streetwear", "techwear", "japonais"):
                self.assertIn(q, qs)
            self.assertLessEqual(sum("doudoune" in q for q in qs), 1)

    def test_exploration_resumes_with_least_recent_query(self):
        import discovery as Dv
        env = TempEnv()
        self.addCleanup(env.close)
        if True:
            con = T.db()
            first = Dv.next_query(con)
            con.execute("INSERT INTO discovery_runs(query, started_at, status) VALUES (?,?, 'ok')", (first, "2026-01-01T00:00:00"))
            for q, _ in Dv.QUERIES:
                if q != first:
                    con.execute("INSERT INTO discovery_runs(query, started_at, status) VALUES (?,?, 'ok')", (q, "2026-02-01T00:00:00"))
            con.commit()
            self.assertEqual(Dv.next_query(con), first, "la plus ancienne repasse, même après redémarrage")
