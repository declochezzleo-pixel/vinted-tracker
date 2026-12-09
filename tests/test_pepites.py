"""Pépites : marques peu connues à forte demande. Faux Vinted : offre par marque, annonces, pages vendues."""
import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from helpers import T, TempEnv
import pepites as P
import server as S


class Market:
    """Vinted simulé : par marque, offre totale et annonces (id, prix, favoris) ; ensemble des vendues."""

    def __init__(self):
        self.brands = {}          # nom -> {"id": int|None, "supply": int, "items": [(id, prix, favs)]}
        self.sold, self.gone = set(), set()
        self.calls = []
        self.fail = []            # codes HTTP forcés pour les prochaines requêtes

    def add(self, name, supply, items, brand_id=None):
        self.brands[name] = {"id": brand_id, "supply": supply, "items": items}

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

            def search(self, params):
                market.calls.append(("search", dict(params)))
                if market.fail:
                    self.last_status = market.fail.pop(0)
                    return Resp(self.last_status)
                self.last_status = 200
                bid = params.get("attribute_ids[brand]")
                name = next((n for n, b in market.brands.items()
                             if (bid and str(b["id"]) == str(bid)) or (not bid and n.lower() == params.get("search_text", "").lower())), None)
                if not name:
                    return Resp(200, {"items": [], "pagination": {"total_entries": 0}})
                b = market.brands[name]
                live = [x for x in b["items"] if x[0] not in market.sold | market.gone]
                items = [{"id": i, "title": f"{name} veste", "price": str(p), "favourite_count": f,
                          "brand_title": name, "brand_id": b["id"]} for i, p, f in live[:96]]
                if not bid:   # recherche texte : du bruit d'autres marques
                    items.append({"id": 999999, "title": f"style {name}", "price": "5", "brand_title": "Autre"})
                return Resp(200, {"items": items, "pagination": {"total_entries": b["supply"]}})

            def page(self, path):
                i = int(path.rsplit("/", 1)[1])
                market.calls.append(("page", i))
                if market.fail:
                    self.last_status = market.fail.pop(0)
                    return Resp(self.last_status)
                self.last_status = 200
                if i in market.gone:
                    return Resp(404)
                closed = "true" if i in market.sold else "false"
                return Resp(200, text=f'{{"is_closed":{closed}}}', url=f"https://{domain}{path}")
        return V()


class Base(unittest.TestCase):
    def setUp(self):
        self.env = TempEnv(pepite_offre_max=15000, pepite_vues_min=3, pepite_verifs_par_tour=50,
                           pepite_verif_heures=24, pepite_rafraichir_heures=12, pepite_resolues_min=10,
                           pepite_ventes_prix=8, pepite_pause_s=0)
        self.con = T.db()
        self.m = Market()
        P._clients.clear()
        P.STATE.update(next_at=0, tick=0, requests=0, errors=0)

    def tearDown(self):
        P._clients.clear()
        self.con.close()
        self.env.close()

    def seen(self, brand, n, brand_id=None, start=1):
        """La collecte / l'exploration a vu n annonces de cette marque."""
        add = self.con.execute
        for i in range(start, start + n):
            add("""INSERT INTO items (id, tracker, domain, title, brand, brand_id, price, currency, url, first_seen, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (i, "__exploration__", "www.vinted.fr", f"{brand} {i}", brand, brand_id,
                                                       30, "EUR", "u", T.iso(T.now()), "active"))
        self.con.commit()

    def tick(self, n=1):
        out = []
        for _ in range(n):
            out.append(P.run_once(self.con, T.load_config(), factory=self.m.factory, force=True))
        return out

    def age(self, days):
        """Fait vieillir toutes les annonces suivies (et leurs vérifications) de `days` jours."""
        shift = lambda col: f"{col}=strftime('%Y-%m-%dT%H:%M:%SZ', {col}, '-{days} days')"
        opt = lambda col: f"{col}=CASE WHEN {col} IS NULL THEN NULL ELSE strftime('%Y-%m-%dT%H:%M:%SZ', {col}, '-{days} days') END"
        self.con.execute(f"UPDATE pep_items SET {shift('first_seen')}, {opt('checked_at')}, {opt('sold_at')}")
        self.con.execute(f"UPDATE pep_brands SET {shift('sample_at')} WHERE sample_at IS NOT NULL")
        self.con.commit()

    def brand(self, key):
        return self.con.execute("SELECT * FROM pep_brands WHERE key=?", (key,)).fetchone()


class Discovery(Base):
    def test_brands_come_from_collected_listings_without_requests(self):
        self.seen("Fulsap", 5, brand_id=4242)
        self.seen("Nike", 50, start=100)
        self.seen("Rare", 2, start=500)
        P.sync_brands(self.con, T.load_config())
        self.assertEqual(self.brand("fulsap")["status"], "candidat")
        self.assertEqual(self.brand("fulsap")["brand_id"], 4242)
        self.assertEqual(self.brand("nike")["status"], "grand_public")     # liste des marques grand public
        self.assertEqual(self.m.calls, [])
        self.assertIsNone(P.next_brand(self.con, T.load_config())["key"] == "rare" or None)

    def test_mainstream_by_supply_and_list_never_ranked(self):
        self.seen("Fulsap", 5, brand_id=4242)
        self.seen("Bigbrand", 5, brand_id=7, start=100)
        self.m.add("Fulsap", 800, [(i, 40, 10) for i in range(10000, 10030)], brand_id=4242)
        self.m.add("Bigbrand", 250000, [(i, 40, 10) for i in range(20000, 20030)], brand_id=7)
        self.tick(4)
        self.assertEqual(self.brand("fulsap")["status"], "observation")
        self.assertEqual(self.brand("fulsap")["supply"], 800)
        self.assertEqual(self.brand("bigbrand")["status"], "grand_public")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items WHERE brand_key='bigbrand'").fetchone()[0], 0,
                         "aucune annonce suivie pour une marque grand public")
        # la recherche utilise l'identifiant de marque (filtre strict)
        self.assertTrue(any(p.get("attribute_ids[brand]") == "4242" for k, p in self.m.calls if k == "search"))

    def test_too_confidential_brands_are_set_aside_then_remeasured(self):
        self.seen("Microbrand", 5, brand_id=31)
        self.m.add("Microbrand", 120, [(i, 50, 30) for i in range(1000, 1010)], brand_id=31)
        self.tick(1)
        self.assertEqual(self.brand("microbrand")["status"], "confidentielle")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items").fetchone()[0], 0, "pas suivie")
        self.tick(1)
        self.assertEqual(len([c for c in self.m.calls if c[0] == "search"]), 1, "pas re-mesurée tout de suite")
        # 15 jours plus tard, la marque a grandi : elle entre en observation
        self.m.brands["Microbrand"]["supply"] = 900
        self.con.execute("UPDATE pep_brands SET supply_at=strftime('%Y-%m-%dT%H:%M:%SZ', supply_at, '-15 days')")
        self.con.commit()
        self.tick(2)
        self.assertEqual(self.brand("microbrand")["status"], "observation")

    def test_text_search_fallback_keeps_only_that_brand(self):
        self.seen("Sans Id", 5)
        self.m.add("Sans Id", 320, [(i, 25, 3) for i in range(30000, 30012)])
        self.tick(1)
        row = self.brand("sans id")
        self.assertEqual((row["status"], row["supply_exact"]), ("observation", 0))
        ids = [r[0] for r in self.con.execute("SELECT id FROM pep_items")]
        self.assertNotIn(999999, ids)
        self.assertEqual(len(ids), 12)


class Demand(Base):
    def setup_two_brands(self):
        # A : 30 annonces, 20 vendues en < 7 j, beaucoup de favoris, offre 600
        # B : 30 annonces, 3 vendues, peu de favoris, offre 600
        self.seen("Alpha", 5, brand_id=1)
        self.seen("Beta", 5, brand_id=2, start=100)
        self.m.add("Alpha", 600, [(i, 60 + i % 10, 25) for i in range(1000, 1030)], brand_id=1)
        self.m.add("Beta", 600, [(i, 60, 2) for i in range(2000, 2030)], brand_id=2)
        self.tick(2)                                          # mesure + échantillon des deux marques
        self.m.sold |= set(range(1000, 1020)) | {2000, 2001, 2002}

    def test_sales_are_verified_on_item_pages_then_ranked(self):
        self.setup_two_brands()
        self.assertEqual(P.ranking(self.con, T.load_config())[0], [], "rien de classé avant vérification")
        self.age(1.1)                                          # 26 h plus tard : vérifications dues
        self.tick(2)
        sold = self.con.execute("SELECT COUNT(*) FROM pep_items WHERE status='sold'").fetchone()[0]
        self.assertEqual(sold, 23)
        self.age(7)                                            # les invendues dépassent 7 jours : résolues
        ranked, watching, counts = P.ranking(self.con, T.load_config())
        self.assertEqual([m["name"] for m in ranked], ["Alpha", "Beta"])
        a, b = ranked
        self.assertEqual((a["sold7"], a["resolved"]), (20, 30))
        self.assertGreater(a["score"], b["score"])
        self.assertTrue(a["price_reliable"])
        self.assertFalse(b["price_reliable"], "3 ventes : prix non fiable")
        self.assertIsNone(b["price"])
        self.assertLessEqual(a["price_low"], a["price"])
        self.assertGreaterEqual(a["price_high"], a["price"])

    def test_rarer_brand_wins_at_equal_demand(self):
        self.seen("Rare", 5, brand_id=1)
        self.seen("Moins", 5, brand_id=2, start=100)
        self.m.add("Rare", 350, [(i, 50, 10) for i in range(1000, 1020)], brand_id=1)
        self.m.add("Moins", 12000, [(i, 50, 10) for i in range(2000, 2020)], brand_id=2)
        self.tick(2)
        self.m.sold |= set(range(1000, 1012)) | set(range(2000, 2012))
        self.age(1.1)
        self.tick(2)
        self.age(7)
        ranked = P.ranking(self.con, T.load_config())[0]
        self.assertEqual([m["name"] for m in ranked], ["Rare", "Moins"])

    def test_small_samples_stay_in_observation(self):
        self.seen("Mini", 5, brand_id=3)
        self.m.add("Mini", 400, [(i, 50, 30) for i in range(1000, 1004)], brand_id=3)
        self.tick(1)
        self.m.sold |= {1000, 1001, 1002, 1003}
        self.age(1.1)
        self.tick(2)
        ranked, watching, _ = P.ranking(self.con, T.load_config())
        self.assertEqual(ranked, [], "4 ventes sur 4 : pas assez pour classer")
        self.assertEqual(watching[0]["needed"], 6)

    def test_withdrawn_listing_is_not_a_sale(self):
        self.seen("Alpha", 5, brand_id=1)
        self.m.add("Alpha", 300, [(i, 50, 5) for i in range(1000, 1012)], brand_id=1)
        self.tick(1)
        self.m.gone |= set(range(1000, 1012))
        self.age(1.1)
        self.tick(2)
        m = P.ranking(self.con, T.load_config())[0][0]
        self.assertEqual((m["sold"], m["resolved"]), (0, 12))
        self.assertLess(m["rate"], 0.1)

    def test_new_listings_are_added_when_sample_refreshes(self):
        self.seen("Alpha", 5, brand_id=1)
        self.m.add("Alpha", 300, [(i, 50, 5) for i in range(1000, 1005)], brand_id=1)
        self.tick(1)
        self.m.brands["Alpha"]["items"].insert(0, (1100, 55, 9))
        self.tick(1)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items").fetchone()[0], 5, "pas avant 12 h")
        self.age(0.6)
        self.tick(2)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pep_items").fetchone()[0], 6)


class Pacing(Base):
    def test_429_pauses_the_engine(self):
        self.seen("Alpha", 5, brand_id=1)
        self.m.add("Alpha", 300, [(i, 50, 5) for i in range(1000, 1005)], brand_id=1)
        self.m.fail = [429]
        res = P.run_once(self.con, T.load_config(), factory=self.m.factory, force=True)
        self.assertIn("429", res["error"])
        n = len(self.m.calls)
        self.assertEqual(P.run_once(self.con, T.load_config(), factory=self.m.factory)["reason"], "pause")
        self.assertEqual(len(self.m.calls), n, "aucune requête pendant la pause")
        self.assertGreaterEqual(P.STATE["next_at"], __import__("time").time() + 100)

    def test_one_action_per_turn(self):
        for i, name in enumerate(("A1", "A2", "A3")):
            self.seen(name, 5, brand_id=i + 1, start=100 * (i + 1))
            self.m.add(name, 100, [(10000 * (i + 1) + k, 50, 5) for k in range(5)], brand_id=i + 1)
        self.tick(1)
        self.assertEqual(len([c for c in self.m.calls if c[0] == "search"]), 1)

    def test_separate_session_from_live_feed(self):
        self.seen("Alpha", 5, brand_id=1)
        self.m.add("Alpha", 300, [(1000, 50, 5)], brand_id=1)
        self.tick(1)
        self.assertFalse(P._clients["www.vinted.fr"].inline_retry, "pas d'attente cachée dans le moteur")


class Page(Base):
    def test_opportunities_page_and_filter_creation(self):
        self.seen("Fulsap", 5, brand_id=4242)
        self.m.add("Fulsap", 800, [(i, 60, 20) for i in range(1000, 1030)], brand_id=4242)
        self.seen("Watchme", 5, brand_id=77, start=200)
        self.m.add("Watchme", 500, [(i, 30, 2) for i in range(3000, 3003)], brand_id=77)
        self.tick(2)
        self.m.sold |= set(range(1000, 1012))
        self.age(1.1)
        self.tick(2)
        self.age(7)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            html = urllib.request.urlopen(base + "/opportunities", timeout=10).read().decode()
            form = urllib.request.urlopen(base + "/filters/new?discover=Fulsap&brand_id=4242", timeout=10).read().decode()
            h = json.loads(urllib.request.urlopen(base + "/api/health", timeout=10).read())
        finally:
            srv.shutdown()
            srv.server_close()
        sec = html.split("Pépites · marques peu connues", 1)[1].split("Signaux de tendance", 1)[0]
        self.assertIn("<b>Fulsap</b>", sec)
        self.assertIn("/filters/new?discover=Fulsap&amp;brand_id=4242", sec)
        self.assertIn("brand_ids[]=4242", sec)
        self.assertIn("entre 300 et 15\u202f000 annonces", sec)    # seuils affichés, format français
        self.assertNotIn("20.0", sec)
        self.assertIn("En observation (1)", sec)
        self.assertIn("Watchme", sec)
        self.assertNotIn("chat max", sec, "pas de prix d'achat max dans les pépites")
        self.assertNotIn("occasions", sec)
        self.assertIn("Fulsap #4242", form)            # filtre strict par identifiant de marque
        self.assertIn("pepites", json.dumps(h.get("threads") or {"pepites": 1}))

    def test_unreliable_price_is_said_not_invented(self):
        self.seen("Peu", 5, brand_id=9)
        self.m.add("Peu", 400, [(i, 90, 5) for i in range(1000, 1012)], brand_id=9)
        self.tick(1)
        self.m.sold |= {1000, 1001, 1002}
        self.age(1.1)
        self.tick(2)
        self.age(7)
        m = P.ranking(self.con, T.load_config())[0][0]
        self.assertFalse(m["price_reliable"])
        srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            html = urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/opportunities", timeout=10).read().decode()
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertIn("prix non fiable", html)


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
        # un tour de supervision avec un fil « exploration » mort ne doit pas lever KeyError
        bg.check_every = 0.01
        t = threading.Thread(target=bg._supervise, daemon=True)
        t.start()
        import time
        time.sleep(0.1)
        bg.stop_event.set()
        t.join(1)
        self.assertGreaterEqual(bg.restarts["exploration"], 1)
        self.assertFalse(t.is_alive())


if __name__ == "__main__":
    unittest.main()
