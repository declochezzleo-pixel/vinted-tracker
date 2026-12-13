"""Pépites : découverte par les vendeurs, filtres anti-bruit, vérification par marque, score.
Faux Vinted complet : aucune requête réseau."""
import threading
import time
import unittest
import urllib.parse
import urllib.request
from collections import Counter
from datetime import timedelta
from http.server import ThreadingHTTPServer

from helpers import T, TempEnv, op_data
import pepites as P
import server as S


PIECES = ("veste", "pull", "chemise", "pantalon", "manteau", "cardigan", "jean", "parka", "gilet", "blouson", "polo",
          "sweat")
COULEURS = ("noir", "bleu", "vert", "gris", "brun", "ecru", "kaki", "rouge")


def titre(name, i):
    """Titres variés, comme de vraies annonces d'occasion (les titres clonés signalent un dropshipper)."""
    return f"{name} {PIECES[i % len(PIECES)]} {COULEURS[(i // len(PIECES)) % len(COULEURS)]}"


class Market:
    """Vinted simulé : marques officielles (id, offre, annonces), dressings des vendeurs, annonces vendues."""

    def __init__(self):
        self.brands = {}          # nom -> {"id", "supply", "items": [(id, prix, favs)], "seller", "nwt", "catalog"}
        self.wardrobes = {}       # vendeur -> (marques, professionnel)
        self.sold, self.gone = set(), set()
        self.calls = []
        self.fail = []            # codes HTTP forcés pour les prochaines requêtes
        self.pool = []            # annonces des recherches par mots-clés : (id, marque, catalog_id, titre)

    def add_pool(self, brand, n, catalog_id=None, title="veste", start=50000):
        for i in range(n):
            self.pool.append((start + i, brand, catalog_id, f"{title} {brand}"))

    def add(self, name, supply, items, brand_id=None, catalog=None, seller=None, nwt=False, title=None):
        """seller : fonction id d'annonce → id vendeur (par défaut un vendeur différent par annonce).
        title : fonction id d'annonce → titre (par défaut des titres variés)."""
        self.brands[name] = {"id": brand_id, "supply": supply, "items": items, "catalog": catalog,
                             "seller": seller or (lambda i: 7_000_000 + i), "nwt": nwt, "title": title}

    def wardrobe_of(self, seller_id, brands, business=False):
        self.wardrobes[seller_id] = (brands, business)

    def factory(self, domain, cfg):
        market = self

        class Resp:
            def __init__(self, code, js=None, text="", url=""):
                self.status_code, self._js, self.text, self.url, self.headers = code, js or {}, text, url, {}

            def json(self):
                return self._js

        class V:
            base = "https://" + domain

            def __init__(self):
                self.cfg, self.delay, self.inline_retry, self.last_status = cfg, 0, True, 200

            def _fail(self):
                if market.fail:
                    self.last_status = market.fail.pop(0)
                    return Resp(self.last_status)
                self.last_status = 200
                return None

            def brands(self, keyword):
                market.calls.append(("brands", keyword))
                return self._fail() or Resp(200, {"brands": [
                    {"id": b["id"], "title": n, "item_count": b["supply"], "favourite_count": 100,
                     "is_visible_in_listings": True}
                    for n, b in market.brands.items() if b["id"] and keyword.lower() in n.lower()][:10]})

            def wardrobe(self, user_id, page=1, per_page=96):
                market.calls.append(("wardrobe", user_id))
                bad = self._fail()
                if bad:
                    return bad
                if user_id not in market.wardrobes:
                    return Resp(404)
                brands, pro = market.wardrobes[user_id]
                return Resp(200, {"items": [{"id": 9_000_000 + k, "brand": b, "is_business_user": pro,
                                             "user": {"id": user_id, "business": pro}} for k, b in enumerate(brands)]})

            def search(self, params):
                market.calls.append(("search", dict(params)))
                bad = self._fail()
                if bad:
                    return bad
                bid = params.get("attribute_ids[brand]")
                p, per = int(params.get("page", 1)), int(params.get("per_page", 96))
                name = next((n for n, b in market.brands.items() if bid and str(b["id"]) == str(bid)), None)
                if not name:
                    text = (params.get("search_text") or "").lower()
                    cat = params.get("attribute_ids[catalog]")
                    hits = [x for x in market.pool if (cat and str(x[2]) == str(cat))
                            or (not cat and text and text in x[3].lower())]
                    page = hits[(p - 1) * per: p * per]
                    return Resp(200, {"items": [{"id": i, "title": tt, "price": "45", "brand_title": b, "catalog_id": cid,
                                                 "favourite_count": 3, "user": {"id": 100 + i}} for i, b, cid, tt in page],
                                      "pagination": {"total_entries": len(hits)}})
                b = market.brands[name]
                live = sorted((x for x in b["items"] if x[0] not in market.sold | market.gone), key=lambda x: -x[0])
                page = live[(p - 1) * per: p * per]
                items = [{"id": i, "title": (b["title"] or (lambda k: titre(name, k)))(i), "price": str(pr), "favourite_count": f, "brand_title": name,
                          "photo": {"url": f"https://images.test/{i}.jpg"},
                          "catalog_id": b.get("catalog"), "user": {"id": b["seller"](i), "login": f"v{b['seller'](i)}",
                                                                   "business": False},
                          "item_box": {"second_line": "M · " + ("Neuf avec étiquette" if b["nwt"] else "Très bon état")}}
                         for i, pr, f in page]
                return Resp(200, {"items": items, "pagination": {"total_entries": min(960, b["supply"])}})

            def page(self, path):
                i = int(path.rsplit("/", 1)[1])
                market.calls.append(("page", i))
                bad = self._fail()
                if bad:
                    return bad
                if i in market.gone:
                    return Resp(404)
                closed = "true" if i in market.sold else "false"
                return Resp(200, text=f'{{"is_closed":{closed}}}', url=f"https://{domain}{path}")
        return V()


class Base(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv(pepite_offre_max=15000, pepite_verifs_par_tour=50, pepite_verif_heures=24,
                           pepite_rafraichir_heures=12, pepite_ventes_prix=8, pepite_pause_s=0)
        self.con = T.db()
        P.ensure(self.con)
        self.m = Market()
        P._clients.clear()
        P.STATE.update(next_at=0, tick=0, requests=0, errors=0, wrr={})

    def tearDown(self):
        P._clients.clear()
        self.con.close()
        self.env.close()

    def seen(self, brand, n, brand_id=None, start=1):
        """La collecte / l'exploration a vu n annonces de cette marque."""
        for i in range(start, start + n):
            self.con.execute("""INSERT INTO items (id, tracker, domain, title, brand, brand_id, price, currency, url,
                                first_seen, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                             (i, "__exploration__", "www.vinted.fr", f"{brand} {i}", brand, brand_id, 30, "EUR", "u",
                              T.iso(T.now()), "active"))
        self.con.commit()

    def client(self):
        return P.client(T.load_config(), self.m.factory)

    def endorse(self, n=5):
        """Simule assez de vendeurs de goût pour que toutes les candidates soient mesurées."""
        self.con.execute("UPDATE pep_brands SET cooc_n=?, cooc=? WHERE status='candidat'", (n, float(n)))
        self.con.commit()

    def measure_all(self):
        """Identité puis échantillon de toutes les candidates, indépendamment de la rotation."""
        cfg = T.load_config()
        P.sync_brands(self.con, cfg)
        self.endorse()
        for _ in range(200):
            row = P.next_brand(self.con, cfg)
            if row is None:
                break
            P.measure(self.con, cfg, self.client(), row)

    def verify_all(self):
        P.check_items(self.con, T.load_config(), self.client(), 10000)

    def tick(self, n=1):
        return [P.run_once(self.con, T.load_config(), factory=self.m.factory, force=True) for _ in range(n)]

    def age(self, days):
        """Fait vieillir toutes les annonces suivies (et leurs vérifications) de `days` jours."""
        shift = lambda col: f"{col}=strftime('%Y-%m-%dT%H:%M:%SZ', {col}, '-{days} days')"
        opt = lambda col: f"{col}=CASE WHEN {col} IS NULL THEN NULL ELSE strftime('%Y-%m-%dT%H:%M:%SZ', {col}, '-{days} days') END"
        self.con.execute(f"UPDATE pep_items SET {shift('first_seen')}, {opt('checked_at')}, {opt('sold_at')}")
        self.con.execute(f"UPDATE pep_brands SET {shift('sample_at')} WHERE sample_at IS NOT NULL")
        self.con.execute(f"UPDATE pep_brands SET {opt('verified_at')}")
        self.con.commit()

    def brand(self, key):
        return self.con.execute("SELECT * FROM pep_brands WHERE key=?", (key,)).fetchone()

    def requests(self, kind):
        return [c for c in self.m.calls if c[0] == kind]


# ---------------------------------------------------------------- filtres anti-bruit

class NoiseFilters(Base):
    def test_generic_and_short_names(self):
        cfg = T.load_config()
        for name in ("Petite", "Atelier Noir", "Vintage", "Made in Italy", "Fait main", "Unknown", "No Name", "ab", "A&"):
            self.assertIsNotNone(P.filtre_nom(name, cfg), name)
        for name in ("Fulsap", "Our Legacy", "A.P.C.", "Kapital", "Atelierama", "Lemaire"):
            self.assertIsNone(P.filtre_nom(name, cfg), name)
        T.save_config({"marques_liste_blanche": ["Atelier Noir", "CP"]})
        cfg = T.load_config()
        self.assertIsNone(P.filtre_nom("Atelier Noir", cfg))
        self.assertIsNone(P.filtre_nom("cp", cfg))

    def test_generic_brands_are_never_measured(self):
        self.seen("Petite", 5)
        self.seen("Atelier Noir", 5, start=100)
        self.measure_all()
        self.assertEqual(self.brand("petite")["status"], "generique")
        self.assertIn("petite", self.brand("petite")["reason"])
        self.assertEqual(self.brand("atelier noir")["status"], "generique")
        self.assertEqual(self.m.calls, [], "aucune requête pour un nom générique")

    def test_unknown_to_vinted_catalog_is_non_reference_never_sampled(self):
        self.seen("Fulsap", 5)
        self.m.add("Fulsap", 800, [(i, 60, 3) for i in range(1000, 1030)], brand_id=None)   # marque libre
        self.measure_all()
        row = self.brand("fulsap")
        self.assertEqual(row["status"], "non_reference")
        self.assertIn("catalogue", row["reason"])
        self.assertEqual(len(self.requests("brands")), 1)
        self.assertEqual(self.requests("search"), [], "jamais mesurée")

    def test_known_brand_enters_local_catalog_with_exact_supply(self):
        self.seen("Kiyo Studio", 5)
        self.m.add("Kiyo Studio", 4321, [(i, 60, 3) for i in range(1000, 1030)], brand_id=777)
        self.measure_all()
        row = self.brand("kiyo studio")
        self.assertEqual((row["brand_id"], row["supply"], row["supply_exact"], row["status"]), (777, 4321, 1, "observation"))
        self.assertEqual(self.con.execute("SELECT name FROM ref_labels WHERE kind='brand' AND vid='777'").fetchone()[0],
                         "Kiyo Studio")
        self.assertTrue(any(p.get("attribute_ids[brand]") == "777" for _, p in self.requests("search")))

    def test_seller_diversity(self):
        cfg = T.load_config()
        ok = [(s, False) for s in range(20)] * 2
        self.assertEqual(P.diversite(ok, cfg)[:2], (None, 20))
        few = [(s % 10, False) for s in range(60)]
        self.assertIn("10 vendeurs distincts", P.diversite(few, cfg)[0])
        dominant = [(1, False)] * 30 + [(s, False) for s in range(2, 40)]
        why, n, top = P.diversite(dominant, cfg)
        self.assertIn("Un seul vendeur", why)
        self.assertAlmostEqual(top, 30 / 68)
        nwt = [(s % 3, True) for s in range(60)] + [(s, False) for s in range(100, 130)]
        self.assertIn("neuf avec étiquette", P.diversite(nwt, cfg)[0])
        # beaucoup de neuf avec étiquette, mais chez beaucoup de vendeurs : pas un revendeur
        spread = [(s, True) for s in range(60)] + [(s, False) for s in range(100, 130)]
        self.assertIsNone(P.diversite(spread, cfg)[0])

    def test_single_seller_brand_is_a_boutique(self):
        self.seen("Cabine Dodo", 5)
        self.m.add("Cabine Dodo", 400, [(i, 30, 3) for i in range(1000, 1090)], brand_id=55, seller=lambda i: 1)
        self.measure_all()
        row = self.brand("cabine dodo")
        self.assertEqual(row["status"], "boutique")
        self.assertIn("vendeurs distincts seulement", row["reason"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items").fetchone()[0], 0, "pas suivie")

    def test_dropshipper_new_with_tags_is_a_boutique(self):
        self.seen("Dropco", 5)
        self.m.add("Dropco", 900, [(i, 50, 3) for i in range(1000, 1060)], brand_id=56, nwt=True,
                   seller=lambda i: 1 + i % 3)
        self.measure_all()
        self.assertEqual(self.brand("dropco")["status"], "boutique")
        self.assertIn("neuf avec étiquette", self.brand("dropco")["reason"])

    def test_mainstream_by_supply_and_list_never_ranked(self):
        self.seen("Fulsap", 5)
        self.seen("Bigbrand", 5, start=100)
        self.seen("Nike", 5, start=200)
        self.m.add("Fulsap", 800, [(i, 40, 10) for i in range(10000, 10030)], brand_id=4242)
        self.m.add("Bigbrand", 250000, [(i, 40, 10) for i in range(20000, 20030)], brand_id=7)
        self.measure_all()
        self.assertEqual(self.brand("fulsap")["status"], "observation")
        self.assertEqual(self.brand("bigbrand")["status"], "grand_public")
        self.assertEqual(self.brand("nike")["status"], "grand_public")
        self.assertFalse(any(p.get("attribute_ids[brand]") == "7" for _, p in self.requests("search")),
                         "offre exacte du catalogue : pas besoin d'échantillon")

    def test_too_confidential_brands_are_remeasured_later(self):
        self.seen("Microbrand", 5)
        self.m.add("Microbrand", 120, [(i, 50, 30) for i in range(1000, 1030)], brand_id=31)
        self.measure_all()
        self.assertEqual(self.brand("microbrand")["status"], "confidentielle")
        self.measure_all()
        self.assertEqual(len(self.requests("brands")), 1, "pas re-vérifiée tout de suite")
        self.m.brands["Microbrand"]["supply"] = 900
        self.con.execute("UPDATE pep_brands SET supply_at=strftime('%Y-%m-%dT%H:%M:%SZ', supply_at, '-15 days')")
        self.con.commit()
        self.measure_all()
        self.assertEqual(self.brand("microbrand")["status"], "observation")


# ---------------------------------------------------------------- découverte par les vendeurs

class Sellers(Base):
    def setUp(self):
        super().setUp()
        T.save_config({"marques_reference": ["Lemaire", "Our Legacy"]})
        self.m.add("Lemaire", 16000, [(i, 200, 30) for i in range(1, 5)], brand_id=295938, seller=lambda i: 10 + i)
        self.m.add("Our Legacy", 9000, [(i, 150, 20) for i in range(100, 103)], brand_id=218132,
                   seller=lambda i: 20 + i - 100)

    def harvest_and_read(self):
        cfg = T.load_config()
        v = self.client()
        for _ in range(6):        # identité des sources puis leurs annonces
            P.harvest_sellers(self.con, cfg, v)
        while P.read_wardrobe(self.con, cfg, v):
            pass

    def test_cooccurrence_pure(self):
        self.assertEqual(P.seller_score(0, 10), 0)
        self.assertAlmostEqual(P.seller_score(3, 9), 0.25)
        self.assertAlmostEqual(P.seller_score(3, 9, malus=0.5), 0.125)
        self.assertGreater(P.seller_score(10, 20), P.seller_score(1, 1), "un petit dressing est jugé prudemment")
        co = P.cooccurrence([(1, "kiyo"), (2, "kiyo"), (3, "kiyo"), (3, "lemaire"), (4, "kiyo"), (1, "kiyo")],
                            {1: 0.5, 2: 0.25, 3: 0.25, 4: 0}, exclude={"lemaire"})
        self.assertEqual(co, {"kiyo": (1.0, 3)})

    def test_reference_sellers_dressings_and_cooccurrence(self):
        for s in (11, 12, 13):        # vendeurs Lemaire : vendent aussi Kiyo Studio
            self.m.wardrobe_of(s, ["Lemaire", "Lemaire", "Kiyo Studio", "Zara"])
        self.m.wardrobe_of(14, ["Lemaire", "Rarebrand"])
        self.m.wardrobe_of(20, ["Our Legacy", "Kiyo Studio", "Rarebrand"])
        self.m.wardrobe_of(21, ["Our Legacy", "Petite"])
        self.m.wardrobe_of(22, ["Kiyo Studio"], business=True)          # pro : ignoré
        self.harvest_and_read()
        searches = [p for _, p in self.requests("search")]
        self.assertTrue(all(p["order"] == "newest_first" and p["price_from"] == 40 for p in searches))
        self.assertEqual({r[0] for r in self.con.execute("SELECT id FROM sellers")}, {11, 12, 13, 14, 20, 21, 22})
        self.assertEqual(self.con.execute("SELECT business FROM sellers WHERE id=22").fetchone()[0], 1)
        kiyo, rare = self.brand("kiyo studio"), self.brand("rarebrand")
        self.assertEqual(kiyo["cooc_n"], 4)
        self.assertEqual(rare["cooc_n"], 2)
        self.assertEqual(self.brand("petite")["status"], "generique")
        self.assertEqual(self.brand("lemaire")["status"], "reference", "une référence n'est pas une candidate")
        # Seules les candidates vendues par ≥ 3 vendeurs de goût sont mesurées, la plus citée d'abord.
        self.assertEqual(P.next_brand(self.con, T.load_config())["key"], "kiyo studio")
        self.con.execute("UPDATE pep_brands SET status='observation', sample_at=? WHERE key='kiyo studio'",
                         (T.iso(T.now()),))
        self.assertIsNone(P.next_brand(self.con, T.load_config()), "Rarebrand : 2 vendeurs seulement")
        self.assertEqual(set(P.via(self.con, "kiyo studio")), {"Lemaire", "Our Legacy"})

    def test_confirmed_pepite_becomes_a_source_and_rejection_lowers_sellers(self):
        for s in (11, 12, 13):
            self.m.wardrobe_of(s, ["Lemaire", "Kiyo Studio"])
        self.harvest_and_read()
        self.con.execute("UPDATE pep_brands SET confirmed=1 WHERE key='kiyo studio'")
        self.assertIn("kiyo studio", P.sources(self.con, T.load_config()))
        before = self.con.execute("SELECT score_gout FROM sellers WHERE id=11").fetchone()[0]
        self.assertEqual(P.reject(self.con, "Kiyo Studio"), "Kiyo Studio")
        self.assertEqual(self.brand("kiyo studio")["status"], "rejetee")
        after = self.con.execute("SELECT score_gout, malus FROM sellers WHERE id=11").fetchone()
        self.assertLess(after[0], before)
        self.assertEqual(after[1], 0.25)
        self.assertNotIn("kiyo studio", P.sources(self.con, T.load_config()))

    def test_add_reference_updates_config(self):
        self.seen("Kiyo Studio", 3)
        P.sync_brands(self.con, T.load_config())
        self.assertEqual(P.add_reference(self.con, "kiyo studio"), "Kiyo Studio")
        self.assertIn("Kiyo Studio", T.load_config()["marques_reference"])
        self.assertIn("kiyo studio", P.sources(self.con, T.load_config()))

    def test_keyword_discovery_is_priced_and_newest_first(self):
        T.save_config({"pepite_requete_pause_h": 0})
        P.seed_queries(self.con)
        self.con.execute("UPDATE pep_queries SET last_run=? WHERE label!='veste'", (T.iso(T.now() + timedelta(days=1)),))
        self.m.add_pool("Kiyo Studio", 3)
        self.m.add_pool("Petite", 2, start=60000)
        res = P.discover(self.con, T.load_config(), self.client())
        self.assertEqual(res["new"], 2)
        p = self.requests("search")[-1][1]
        self.assertEqual((p["order"], p["price_from"]), ("newest_first", 40))
        self.assertEqual(self.brand("petite")["status"], "generique")


# ---------------------------------------------------------------- vérification par marque

class BrandVerification(Base):
    def test_classify_presence(self):
        here, gone, old = P.classify_presence([500, 400, 300, 200, 100], present={500, 300, 150}, floor=250)
        self.assertEqual((here, gone, old), ([500, 300], [400], [200, 100]))
        self.assertEqual(P.classify_presence([10, 20], present=set(), floor=0)[1], [10, 20], "liste complète")

    def setup_brand(self, n):
        self.seen("Fulsap", 5)
        self.m.add("Fulsap", 800, [(i, 60, 3) for i in range(1000, 1000 + n)], brand_id=4242)
        self.measure_all()

    def test_present_listing_is_confirmed_without_request(self):
        self.setup_brand(30)
        self.m.sold |= {1000, 1001}
        self.age(1.1)
        res = P.verify_brand(self.con, T.load_config(), self.client())
        self.assertEqual((res["pages"], res["present"], res["checked"]), (1, 28, 2))
        self.assertEqual(sorted(i for _, i in self.requests("page")), [1000, 1001], "seules les disparues")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items WHERE status='sold'").fetchone()[0], 2)
        counts = P.counters(self.con)
        self.assertEqual((counts["verif_sans_requete"], counts["economisees"]), (28, 27))
        self.assertIsNone(P.verify_brand(self.con, T.load_config(), self.client()), "pas avant le délai")

    def test_disappeared_older_than_page_two_waits_for_fallback(self):
        self.setup_brand(96)                       # suivies : 1000-1095
        # 150 nouvelles annonces plus récentes : les suivies tombent en page 2 et au-delà
        self.m.brands["Fulsap"]["items"] += [(i, 60, 3) for i in range(5000, 5150)]
        self.m.sold |= {1000, 1094}
        self.age(1.1)
        res = P.verify_brand(self.con, T.load_config(), self.client())
        self.assertEqual(res["pages"], 2)
        opened = [i for _, i in self.requests("page")]
        self.assertEqual(opened, [1094], "1000 est plus ancienne que la dernière annonce de la page 2")
        self.assertEqual(self.con.execute("SELECT status FROM pep_items WHERE id=1000").fetchone()[0], "active")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items WHERE id>=5000").fetchone()[0], 150,
                         "l'échantillon s'agrandit sans requête")
        self.verify_all()                           # méthode de secours : la 1000 est vue vendue
        self.assertEqual(self.con.execute("SELECT status FROM pep_items WHERE id=1000").fetchone()[0], "sold")

    def test_withdrawn_listing_is_not_a_sale(self):
        self.setup_brand(30)
        self.m.gone |= set(range(1000, 1012))
        self.age(1.1)
        P.verify_brand(self.con, T.load_config(), self.client())
        m = P.ranking(self.con, T.load_config())[1][0]
        self.assertEqual((m["sold"], m["resolved"]), (0, 12))


# ---------------------------------------------------------------- score

class Scoring(Base):
    def test_wilson(self):
        self.assertEqual(P.wilson(0, 0), 0)
        self.assertLess(P.wilson(2, 2), P.wilson(30, 40), "2/2 ne vaut pas 30/40")
        self.assertAlmostEqual(P.wilson(30, 40), 0.624, places=3)        # z = 1,645
        self.assertLess(P.wilson(30, 40), 0.75)
        self.assertGreater(P.wilson(100, 100), 0.97)

    def metrics(self, **kw):
        m = {"supply": 1000, "wilson": 0.5, "sold7": 20, "resolved": 40, "days": 2.0, "price": 90.0, "listed": 100.0,
             "cooc": 6.0, "cooc_n": 6}
        m.update(kw)
        return m

    def test_components_are_explained_and_bounded(self):
        d = P.score_details(self.metrics(), T.load_config())
        parts = {c["key"]: c for c in d["components"]}
        self.assertEqual(set(parts), {"demande", "vitesse", "argent", "prix", "prime", "gout", "rarete"})
        self.assertTrue(all(0 <= c["value"] <= 1 for c in d["components"]))
        self.assertIn("Wilson", parts["demande"]["detail"])
        self.assertIn("par semaine", parts["argent"]["detail"])
        self.assertAlmostEqual(parts["prix"]["value"], 50 / 110, places=3)
        self.assertAlmostEqual(parts["prime"]["value"], 0.5, places=3)
        self.assertLessEqual(d["score"], round(d["base"] * 1.1))
        self.assertTrue(0 <= d["score"] <= 100)

    def test_price_bonus_between_40_and_150(self):
        cfg = T.load_config()
        val = lambda p: {c["key"]: c for c in P.score_details(self.metrics(price=p), cfg)["components"]}["prix"]["value"]
        self.assertEqual(val(35), 0)
        self.assertLess(val(60), val(120))
        self.assertEqual(val(200), 1)

    def test_weights_from_config(self):
        T.save_config({"pepite_poids": {"demande": 0, "vitesse": 0, "argent": 0, "prix": 0, "prime": 0, "gout": 1}})
        hi = P.score_details(self.metrics(cooc=30, cooc_n=30), T.load_config())["base"]
        lo = P.score_details(self.metrics(cooc=0, cooc_n=0), T.load_config())["base"]
        self.assertGreater(hi, 99)
        self.assertEqual(lo, 0)

    def test_rarity_never_beats_a_more_demanded_brand(self):
        cfg = T.load_config()
        demanded = dict(self.metrics(supply=14000, wilson=0.52), name="Demandée")
        obscure = dict(self.metrics(supply=320, wilson=0.50), name="Obscure")
        for m in (demanded, obscure):
            m.update(P.score_details(m, cfg))
        self.assertGreater(obscure["score"], demanded["score"], "la rareté seule la mettrait devant")
        self.assertEqual([m["name"] for m in P.order_ranked([obscure, demanded])], ["Demandée", "Obscure"])

    def setup_two_brands(self):
        self.seen("Alpha", 5)
        self.seen("Beta", 5, start=100)
        self.m.add("Alpha", 600, [(i, 60 + i % 10, 25) for i in range(1000, 1030)], brand_id=1)
        self.m.add("Beta", 600, [(i, 60, 2) for i in range(2000, 2030)], brand_id=2)
        self.measure_all()
        self.m.sold |= set(range(1000, 1020)) | {2000, 2001, 2002}

    def test_sales_verified_then_ranked_with_low_confidence(self):
        self.setup_two_brands()
        self.assertEqual(P.ranking(self.con, T.load_config())[0], [], "rien de classé avant vérification")
        self.age(1.1)
        self.verify_all()
        self.age(7)
        ranked, watching, _ = P.ranking(self.con, T.load_config())
        self.assertEqual([m["name"] for m in ranked], ["Alpha"])
        self.assertEqual([m["name"] for m in watching], ["Beta"])
        a, b = ranked[0], watching[0]
        self.assertEqual((a["sold7"], a["resolved"]), (20, 30))
        self.assertTrue(a["low_confidence"], "30 résolues < 40 : confiance faible")
        self.assertEqual({c["key"] for c in a["components"]} >= {"demande", "gout"}, True)
        self.assertFalse(b["price_reliable"])
        self.assertIsNone(b["price"])
        self.assertEqual(self.brand("alpha")["confirmed"], 1, "pépite confirmée : devient source de vendeurs")

    def test_resolved_minimum_is_25(self):
        self.seen("Mini", 5)
        self.m.add("Mini", 400, [(i, 60, 30) for i in range(1000, 1020)], brand_id=3)
        self.measure_all()
        self.m.sold |= set(range(1000, 1020))
        self.age(1.1)
        self.verify_all()
        ranked, watching, _ = P.ranking(self.con, T.load_config())
        self.assertEqual(ranked, [], "20 ventes sur 20 : pas assez pour classer")
        self.assertEqual(watching[0]["needed"], 5)


# ---------------------------------------------------------------- rythme

class Pacing(Base):
    def test_weighted_rotation(self):
        state = {}
        picks = Counter(P.next_action(T.load_config(), state) for _ in range(20))
        self.assertEqual(picks, Counter(verification=7, dressing=6, mesure=5, mots_cles=2))
        T.save_config({"pepite_rotation": {"verification": 0, "dressing": 1, "mesure": 0, "mots_cles": 0}})
        self.assertEqual({P.next_action(T.load_config(), {}) for _ in range(5)}, {"dressing"})

    def test_keywords_never_fill_in_for_other_actions(self):
        self.m.add_pool("Kiyo Studio", 3)
        T.save_config({"marques_reference": []})
        actions = [r.get("action") for r in self.tick(10)]
        self.assertLessEqual(actions.count("decouverte"), 1, str(actions))

    def test_429_pauses_the_engine(self):
        T.save_config({"marques_reference": ["Lemaire"]})
        self.m.add("Lemaire", 16000, [(1, 100, 3)], brand_id=9)
        self.m.fail = [429] * 3
        res = P.run_once(self.con, T.load_config(), factory=self.m.factory, force=True)
        self.assertIn("429", res["error"])
        n = len(self.m.calls)
        self.assertEqual(P.run_once(self.con, T.load_config(), factory=self.m.factory)["reason"], "pause")
        self.assertEqual(len(self.m.calls), n, "aucune requête pendant la pause")
        self.assertGreaterEqual(P.STATE["next_at"], time.time() + 100)

    def test_one_request_per_turn_and_separate_session(self):
        T.save_config({"marques_reference": ["Lemaire"]})
        self.m.add("Lemaire", 16000, [(1, 100, 3)], brand_id=9)
        self.tick(1)
        self.assertEqual(len(self.m.calls), 1)
        self.assertFalse(P._clients["www.vinted.fr"].inline_retry, "pas d'attente cachée dans le moteur")


# ---------------------------------------------------------------- contrefaçons et dropshipping

def annonces(n, title=lambda i: titre("Marque", i), price=lambda i: 40 + i % 9 * 5, nwt=lambda i: False, business=None):
    return [{"title": title(i), "price": price(i), "nwt": nwt(i),
             **({"business": business(i)} if business else {})} for i in range(n)]


class Fraud(Base):
    def test_names_that_imitate_a_known_brand(self):
        cfg = T.load_config()
        for name in ("UGG premium", "Nike Quality", "inspiration zara", "Our Legacy replica", "H&M Premium"):
            self.assertIn("contrefaçon", P.imitation(name, cfg) or "", name)
        for name in ("UGG", "Our Legacy", "MM6 Maison Margiela", "Double RL by Ralph Lauren", "Premiata",
                     "Chanel Timeless Classic 11.12", "Stone Island Shadow Project"):
            self.assertIsNone(P.imitation(name, cfg), name)
        # sans mot de copie : contrefaçon seulement si le nom n'existe pas dans le catalogue officiel
        self.assertIsNone(P.imitation("Barbour Gold Label", cfg, official={"barbour gold label"}))
        self.assertIn("catalogue", P.imitation("Barbour Outlet Store", cfg, official=set()))
        self.assertIsNone(P.imitation("Nike x Off-White", cfg, official=set()), "collaboration")

    def test_cloned_listings(self):
        cfg = T.load_config()
        clones = annonces(30, title=lambda i: f"Bottes de neige UGG Mini taille {36 + i % 6}")
        self.assertIn("annonces clonées", P.suspect(clones, cfg))
        self.assertIsNone(P.suspect(annonces(30), cfg), "titres variés, prix variés : une vraie marque")
        self.assertIsNone(P.suspect(clones[:9], cfg), "trop peu d'annonces pour conclure")

    def test_same_price_new_with_tags_is_dropshipping(self):
        cfg = T.load_config()
        drop = annonces(20, price=lambda i: 50 if i % 4 else 45 + i, nwt=lambda i: i % 2 == 0)
        self.assertIn("même prix (50 €)", P.suspect(drop, cfg))
        used = annonces(20, price=lambda i: 50 if i % 4 else 45 + i)
        self.assertIsNone(P.suspect(used, cfg), "même prix rond en occasion : pas un signe suffisant")

    def test_replica_words_in_titles(self):
        cfg = T.load_config()
        rep = annonces(20, title=lambda i: titre("Marque", i) + (" qualité premium" if i % 3 == 0 else ""))
        self.assertIn("réplique", P.suspect(rep, cfg))
        ok = annonces(20, title=lambda i: titre("Marque", i) + (" coton premium" if i % 3 == 0 else ""))
        self.assertIsNone(P.suspect(ok, cfg), "« premium » seul dans un titre n'est pas suspect")

    def test_professional_sellers(self):
        cfg = T.load_config()
        pro = annonces(20, business=lambda i: i % 2 == 0 or i % 3 == 0)
        self.assertIn("professionnels", P.suspect(pro, cfg))
        self.assertIsNone(P.suspect(annonces(20, business=lambda i: i % 5 == 0), cfg))

    def test_far_below_the_known_brand_price(self):
        cfg = T.load_config()
        cheap = annonces(8, title=lambda i: titre("Ugg Classic", i), price=lambda i: 40 + i, nwt=lambda i: True)
        self.assertIn("cote", P.suspect(cheap, cfg, "Ugg Classic", {"ugg": 120}))
        self.assertIsNone(P.suspect(cheap, cfg, "Ugg Classic", {"ugg": 60}))
        used = annonces(8, title=lambda i: titre("Ugg Classic", i), price=lambda i: 40 + i)
        self.assertIsNone(P.suspect(used, cfg, "Ugg Classic", {"ugg": 120}), "occasion bon marché : normal")

    def test_measure_excludes_cloned_listings_before_tracking(self):
        self.seen("Snowmini", 5)
        self.m.add("Snowmini", 900, [(i, 50, 3) for i in range(1000, 1060)], brand_id=58,
                   title=lambda i: f"Bottes Snowmini taille {36 + i % 5}")
        self.measure_all()
        row = self.brand("snowmini")
        self.assertEqual(row["status"], "contrefacon")
        self.assertIn("annonces clonées", row["reason"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items").fetchone()[0], 0, "pas suivie")

    def test_imitation_is_never_measured(self):
        self.seen("UGG premium", 5)
        P.sync_brands(self.con, T.load_config())
        self.assertEqual(self.brand("ugg premium")["status"], "contrefacon")
        self.measure_all()
        self.assertEqual(self.requests("brands") + self.requests("search"), [])

    def test_existing_brands_are_rechecked_once(self):
        stamp = T.iso(T.now())
        for key, name in (("ugg premium", "UGG premium"), ("clonex", "Clonex"), ("honnete", "Honnete")):
            self.con.execute("INSERT INTO pep_brands (key, name, status, first_seen) VALUES (?,?,'candidat',?)",
                             (key, name, stamp))
        for i in range(20):
            for brand, title in (("Clonex", f"Clonex sac cabas {i % 3}"), ("Honnete", titre("Honnete", i))):
                self.con.execute("""INSERT INTO items (id, tracker, domain, title, brand, first_seen, status, price)
                                    VALUES (?, '__exploration__', 'www.vinted.fr', ?, ?, ?, 'active', ?)""",
                                 (hash((brand, i)) % 10**9, title, brand, stamp, 30 + i))
        self.assertEqual(P.filtre_fraude(self.con, T.load_config()), 2)
        self.assertEqual(self.brand("ugg premium")["status"], "contrefacon")
        self.assertEqual(self.brand("clonex")["status"], "contrefacon")
        self.assertEqual(self.brand("honnete")["status"], "candidat")
        self.assertIn("contrefacon", P.EXCLUES)
        self.assertTrue(self.con.execute("SELECT 1 FROM pep_meta WHERE key='migration_v3'").fetchone())

    def test_secondary_product_types_are_searched_less(self):
        cfg = T.load_config()
        q = {"key": "k", "label": "sac à main", "runs": 2, "brands_new": 10}
        q2 = dict(q, label="veste")
        self.assertAlmostEqual(P.query_value(self.con, q, 10, cfg), 0.35 * P.query_value(self.con, q2, 10, cfg))

    def test_recent_sales_skip_replica_titles(self):
        stamp = T.iso(T.now())
        for i, title in ((1, "Veste Arpenteur laine"), (2, "Sac replica qualité premium")):
            self.con.execute("""INSERT INTO items (id, tracker, domain, title, brand, first_seen, status, sold_at, price)
                                VALUES (?, 'x', 'www.vinted.fr', ?, 'Arpenteur', ?, 'sold', ?, 80)""", (i, title, stamp, stamp))
        self.assertEqual([s["title"] for s in P.recent_sales(self.con)], ["Veste Arpenteur laine"])


# ---------------------------------------------------------------- migration

class Migration(Base):
    def test_existing_brands_go_through_new_filters(self):
        stamp = T.iso(T.now())
        rows = [("petite", "Petite", None, "candidat"), ("satyn", "Satyn", None, "observation"),
                ("ulvang", "Ulvang", None, "observation"), ("cabine dodo", "Cabine Dodo", None, "candidat")]
        self.con.executemany("INSERT INTO pep_brands (key, name, brand_id, status, first_seen) VALUES (?,?,?,?,?)",
                             [r + (stamp,) for r in rows])
        self.con.execute("INSERT INTO ref_labels (kind, vid, name, n) VALUES ('brand', '401812', 'Ulvang', 0)")
        for i in range(20):        # Cabine Dodo : un seul vendeur dans la collecte
            self.con.execute("""INSERT INTO items (id, tracker, domain, brand, seller_id, first_seen, status, price)
                                VALUES (?, 'x', 'www.vinted.fr', 'Cabine Dodo', 1, ?, 'active', 30)""", (5000 + i, stamp))
        T.save_config({"pepite_resolues_min": 10})
        P.migrate(self.con, T.load_config())
        self.assertEqual(self.brand("petite")["status"], "generique")
        self.assertEqual(self.brand("satyn")["status"], "candidat", "identité officielle à vérifier avant mesure")
        self.assertEqual((self.brand("ulvang")["status"], self.brand("ulvang")["brand_id"]), ("observation", 401812))
        self.assertEqual(self.brand("cabine dodo")["status"], "boutique")
        self.assertIn("collecte", self.brand("cabine dodo")["reason"])
        self.assertEqual(T.load_config()["pepite_resolues_min"], 25)


# ---------------------------------------------------------------- page

class Page(Base):
    def serve(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def test_opportunities_page_cards_excluded_tab_and_buttons(self):
        self.seen("Fulsap", 5)
        self.m.add("Fulsap", 800, [(i, 60, 20) for i in range(1000, 1030)], brand_id=4242)
        self.seen("Watchme", 5, start=200)
        self.m.add("Watchme", 500, [(i, 30, 2) for i in range(3000, 3020)], brand_id=77)
        self.seen("Petite", 5, start=300)
        self.measure_all()
        self.m.sold |= set(range(1000, 1012))
        self.age(1.1)
        self.verify_all()
        self.age(7)
        base = self.serve()
        html = urllib.request.urlopen(base + "/opportunities/pepites", timeout=10).read().decode()
        cards = {c["name"]: c for c in op_data(html)}
        self.assertEqual(cards["Fulsap"]["source"], "pepite")
        self.assertIn("brand_ids[]=4242", cards["Fulsap"]["vinted"])
        self.assertTrue(cards["Fulsap"]["components"])
        self.assertTrue(cards["Fulsap"]["low_conf"])
        self.assertEqual(cards["Watchme"]["source"], "observation")
        self.assertEqual(cards["Petite"]["source"], "exclue")
        self.assertIn("générique", cards["Petite"]["reason"])
        self.assertIn('data-f="exclue"', html)
        self.assertIn("Comment l’outil cherche de nouvelles marques", html)
        self.assertIn("requêtes économisées", html)
        # page façon tableau de bord : chiffres clés, photos, ventes récentes
        self.assertIn('class="rt-kpis"', html)
        self.assertTrue(cards["Fulsap"]["photo"].startswith("https://images.test/"))
        self.assertEqual(html.count('class="rt-sale"'), 12, "les 12 ventes détectées")
        head = P.headline(self.con, 1)
        self.assertEqual((head["ventes"], head["prix"]), (12, 60))
        sales = P.recent_sales(self.con)
        self.assertEqual({v["source"] for v in sales}, {"pepite"})
        self.assertTrue(all(v["photo"] and v["days"] is not None for v in sales))
        data = urllib.parse.urlencode({"key": "watchme"}).encode()
        req = urllib.request.Request(base + "/pepites/rejeter", data=data, method="POST")
        urllib.request.urlopen(req, timeout=10).read()
        self.assertEqual(self.brand("watchme")["status"], "rejetee")
        req = urllib.request.Request(base + "/pepites/reference", data=urllib.parse.urlencode({"key": "fulsap"}).encode(),
                                     method="POST")
        urllib.request.urlopen(req, timeout=10).read()
        self.assertIn("Fulsap", T.load_config()["marques_reference"])


class Supervisor(unittest.TestCase):
    def test_every_thread_has_a_restart_counter(self):
        bg = S.Background()
        self.assertEqual(set(bg.restarts), set(bg.targets))
        self.assertIn("pepites", bg.targets)
        bg.threads = {"exploration": threading.Thread(target=lambda: None)}
        bg.threads["exploration"].start()
        bg.threads["exploration"].join()
        bg._spawn = lambda name: None
        bg.stop_event = threading.Event()
        bg.check_every = 0.01
        t = threading.Thread(target=bg._supervise, daemon=True)
        t.start()
        time.sleep(0.1)
        bg.stop_event.set()
        t.join(1)
        self.assertGreaterEqual(bg.restarts["exploration"], 1)
        self.assertFalse(t.is_alive())


class Mainstream(unittest.TestCase):
    def test_cheap_chains_are_mainstream(self):
        big = P.mainstream({"marques_grand_public": ["Maison Test"]})
        for n in ("gémo", "jennyfer", "pimkie", "okaïdi", "sergent major", "orchestra", "maison test", "nike"):
            self.assertIn(n, big)


if __name__ == "__main__":
    unittest.main()
