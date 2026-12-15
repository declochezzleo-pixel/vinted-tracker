"""Routes de la partie Opportunités (Marques de niche, Top Vendeurs, Catégories, Favoris ; Scan et Traces restent
accessibles par leur adresse mais ne sont plus au menu).

Appelées par server.Handler : `get` et `post` renvoient True quand elles ont traité la requête.
`SV` = le module serveur en cours (passé par server.py, pour éviter un second import de server).
"""
import json
from datetime import timedelta
from urllib.parse import urlencode

import tracker as T
import filtres as F
import pepites as P
import scans as S
import modeles as MO
import vendeurs as V
import marche as MK
import seller_pool
import ui_marche as UM
import ui_pieces as UP
import ui_scan as UX

OLD_PATHS = {"/opportunites": "/opportunities/niches", "/scan": "/opportunities/niches"}


def known_brand(SV, con, cfg):
    """Marques « déjà connues » : dans tes filtres ou grand public (logique « Nouvelles marques » des pépites)."""
    mine = SV.FilterBrands(con)
    big = SV.big_brands(con, cfg)
    return lambda name: P.norm(name) in big or name in mine


def _scan_data(con, cfg, row, reposts):
    rows = S.scan_rows(con, row["name"], reposts)
    return rows, S.status(con, cfg, row, rows)


def history(con, cfg):
    out = []
    for row in S.list_scans(con):
        rows, st = _scan_data(con, cfg, row, False)
        ov = S.overview(con, cfg, row, rows)
        thumbs = []
        for r in sorted((r for r in rows if r["status"] == "sold"), key=lambda r: r["sold_at"] or "", reverse=True):
            if r["photo"]:
                thumbs.append(r["photo"])
            if len(thumbs) == 3:
                break
        ov["thumbs"] = thumbs
        out.append((row, st, ov))
    return out


def period_text(row):
    start = T.parse_iso(row["created_at"]).astimezone().strftime("%d/%m/%Y")
    return f"depuis le {start}"


def get(h, con, cfg, path, q, SV):
    lay = SV.layout
    if path in OLD_PATHS:
        h.redirect(OLD_PATHS[path])
        return True
    if path == "/opportunities/pepites" or (path == "/opportunities" and (q.get("grandes") or q.get("msg"))):
        h.redirect("/opportunities/niches")
        return True
    if path == "/opportunities":
        h.redirect("/opportunities/niches")
        return True
    if path == "/opportunities/niches":
        return _send(h, SV.page_niches(con, cfg), q)
    if path == "/opportunities/niches/data":
        h.send_json(SV.niche_data(con, cfg))
        return True
    if path == "/opportunities/scan":
        body = UX.page_scan_list(con, cfg, SV.scan_history.get(con, cfg), S.fav_keys(con, "scan"))
        return _send(h, lay(con, "__opp_scan", "Scan", body), q)
    if path in ("/opportunities/scan/view", "/opportunities/scan/edit"):
        row = S.get(con, q.get("name", ""))
        if not row or row["kind"] != "scan":
            h.redirect("/opportunities/scan", "Scan introuvable.", "err")
            return True
        m = S.meta(row)
        if path.endswith("/edit"):
            body = UX.head("Modifier le scan", esc_title(m)) + UX.scan_form(con, cfg, m.get("criteria"), m.get("title", ""),
                                                                              m.get("mode", "niche"), editing=row["name"])
            return _send(h, lay(con, "__opp_scan", "Modifier le scan", body), q)
        reposts = q.get("reposts") == "1"
        tab = q.get("tab") or "overview"
        if tab not in ("overview", "niche", "modeles"):
            tab = "overview"
        rows, st = _scan_data(con, cfg, row, reposts)
        ov = S.overview(con, cfg, row, rows)
        niches_ = S.niches(con, cfg, row, rows)
        known = known_brand(SV, con, cfg)
        for n in niches_:
            n["known"] = known(n["brand"])
        models_ = MO.models(rows, F.labels(con, "catalog")) if tab == "modeles" else []
        favs = S.fav_keys(con, "niche") | S.fav_keys(con, "modele")
        body = UX.page_scan(con, cfg, row, tab, reposts, st, ov, niches_, models_, row["name"] in S.fav_keys(con, "scan"),
                            favs, period_text(row))
        if m.get("mode") == "vendeur":
            body += vendor_block(con, rows)
        return _send(h, lay(con, "__opp_scan", m.get("title", "Scan"), body), q)
    if path == "/opportunities/scan/export":
        row = S.get(con, q.get("name", ""))
        if not row:
            h.redirect("/opportunities/scan", "Scan introuvable.", "err")
            return True
        h.send_download(S.export_scan(con, row["name"], q.get("reposts") == "1"), "text/csv; charset=utf-8",
                        f"scan_{safe(S.meta(row).get('title'))}.csv")
        return True
    if path == "/opportunities/scan/export-models":
        row = S.get(con, q.get("name", ""))
        if not row:
            h.redirect("/opportunities/scan", "Scan introuvable.", "err")
            return True
        try:
            coef = min(4.0, max(1.5, float(q.get("coef") or S.cfg_get(cfg, "objectif_coef"))))
        except ValueError:
            coef = 2.0
        cats = F.labels(con, "catalog")
        out = []
        for mo in MO.models(S.scan_rows(con, row["name"]), cats):
            x = S.buy_price(mo["median"], coef, cfg)
            out.append([mo["name"], mo["brand"], cats.get(str(mo["catalog_id"]), "") if mo["catalog_id"] else "",
                        mo["sales"], x, mo["median"], S.margin(mo["median"], x, cfg)])
        h.send_download(S.csv_bytes(["Modèle", "Marque", "Catégorie", "Ventes", f"Achète sous (x{coef:g}, €)",
                                     "Se revend (médiane, €)", "Marge estimée (€)"], out),
                        "text/csv; charset=utf-8", f"modeles_{safe(S.meta(row).get('title'))}.csv")
        return True
    if path == "/api/opportunities/flux":
        row = S.get(con, q.get("scan", ""))
        if not row:
            h.send_json({"cards": []}, 404)
            return True
        rows = S.scan_rows(con, row["name"], q.get("reposts") == "1")
        ids = {int(x) for x in (q.get("ids") or "").split(",") if x.strip().isdigit()} or None
        cat = q.get("catalog")
        sel = S.flux_rows(rows, q.get("brand") or None, int(cat) if cat and cat.isdigit() else None, ids)
        h.send_json({"cards": S.cards(sel)})
        return True
    if path in ("/opportunities/sellers", "/opportunities/sellers/export"):
        export = path.endswith("/export")
        measured = q.get("vue") == "rythme" or "kind" in q or (export and not q)
        limit = 5000 if export else 100
        brand = q.get("brand", "").strip()
        if q.get("vue") == "pieces" and not export:
            sid = _int(q.get("vendeur"), 0)
            seller = sid if 0 < sid < 2**63 else None
            days = _int(q.get("jours"), 30)
            days = days if days in (7,14,30) else 30
            rows = SV.pieces(con, cfg, seller=seller, brand=brand, days=days)
            body = UP.page(rows, cfg, seller, brand, days, q.get("prix") == "1")
        elif q.get("vue") == "catalogue" and not export:
            body = UM.pool_page(seller_pool.shortlist(con), MK.seller_counts(con, cfg))
        elif not measured and q.get("vue", "selection") == "selection":
            rows, total = MK.seller_ranking(con, cfg, brand=brand, pro=q.get("pro", ""),
                                            gamme_key=q.get("gamme", ""), discover=True, limit=limit)
            if export:
                h.send_download(S.csv_bytes(["Rang", "Vendeur", "Compteur de ventes", "En vente", "Marques", "Profil"],
                    [[r["rank"], r["login"], r["given"], r["listed"], ", ".join(r["brands"]),
                      f"https://www.vinted.fr/member/{r['id']}"] for r in rows]),
                    "text/csv; charset=utf-8", "decouverte_vendeurs.csv")
                return True
            body = UM.discovery_sellers(rows, total, q, MK.seller_counts(con, cfg))
        elif measured:
            rows, total = MK.seller_ranking(con, cfg, q.get("kind", ""), brand, q.get("gamme", ""),
                                            q.get("pro", ""), q.get("sort", "rythme"), limit=limit)
            if export:
                h.send_download(S.csv_bytes(["Rang", "Vendeur", "Pro", "Ventes par jour", "Ventes au total", "En vente",
                                             "Prix médian (€)", "CA estimé par mois (€)", "Pièces", "Marques", "Profil"],
                                            [[r["rank"], r["login"], "oui" if r["pro"] else "non", round(r["rate"], 2), r["given"],
                                              r["listed"], r["price"], round(r["ca"]) if r["ca"] else "", ", ".join(r["kinds"]),
                                              ", ".join(r["brands"]), f"https://www.vinted.fr/member/{r['id']}"] for r in rows]),
                                "text/csv; charset=utf-8", "top_vendeurs.csv")
                return True
            body = UM.page_sellers(con, cfg, rows, total, q, MK.seller_counts(con, cfg))
        else:
            q = {"sort": "ventes", **q, "vue": "ventes"}
            q["period"] = q.get("period") if q.get("period") in V.PERIODS else "14"
            q["min"] = max(1, _int(q.get("min"), 2))
            rows, total = V.ranking(con, q["period"], [q.get("cat")], [brand],
                                    [q["country"]] if q.get("country") else [], q.get("gamme", ""),
                                    q.get("pro", ""), q["min"], q["sort"], limit=limit)
            if export:
                h.send_download(S.csv_bytes(["Rang", "Vendeur", "Ventes observées", "CA estimé (€)", "Prix moyen (€)", "Profil"],
                                            [[r["rank"], r["login"], r["sales"], r["ca"], r["avg"],
                                              f"https://www.vinted.fr/member/{r['id']}"] for r in rows]),
                                "text/csv; charset=utf-8", "ventes_observees.csv")
                return True
            traced = {S.meta(r).get("seller_id") for r in S.list_traces(con)}
            body = UX.page_sellers(con, cfg, rows, total, q, F.labels(con, "catalog").items(),
                                   [name for _, name in F.suggestions(con, "brand", limit=400)], traced)
        return _send(h, lay(con, "__opp_sellers", "Top Vendeurs", body), q)
    if path == "/opportunities/categories":
        days = _int(q.get("jours"), 14)
        days = days if days in (7, 14, 30) else 14
        rows = SV.category_stats.get(con, cfg) if days == 14 else MK.categories(con, cfg, days)
        niches = niche_links(con, cfg, SV)
        if q.get("kind"):
            row = next((r for r in rows if r["kind"] == q["kind"]), None) or MK.empty_category(q["kind"][:60])
            body = UM.page_category(con, cfg, row, days, niches.get(row["kind"].removesuffix(" enfant"), []),
                                    other_brands(con, cfg, SV, row, niches))
            return _send(h, lay(con, "__opp_categories", row["kind"], body), q)
        if q.get("enfant") != "1":
            rows = [r for r in rows if not r["kind"].endswith(" enfant")]
        if q.get("petits") != "1":
            rows = [r for r in rows if not r["cheap"]]
        rows = MK.sort_categories(rows, q.get("sort", "vitesse"))
        body = UM.page_categories(con, cfg, rows, q, MK.sample_counts(con), days, niches)
        return _send(h, lay(con, "__opp_categories", "Catégories", body), q)
    if path == "/opportunities/seller":
        sid = _int(q.get("id"), None)
        if sid is None:
            h.redirect("/opportunities/sellers", "Vendeur introuvable.", "err")
            return True
        period = q.get("period", "30") if q.get("period") in V.PERIODS else "30"
        p = V.profile(con, sid, period)
        tab = q.get("tab") if q.get("tab") in ("overview", "niche", "flux") else "overview"
        body = UX.page_seller(con, cfg, p, tab, str(sid) in S.fav_keys(con, "vendeur"))
        return _send(h, lay(con, "__opp_sellers", p["login"], body), q)
    if path == "/opportunities/traces":
        cards = [V.trace_card(con, r) for r in S.list_traces(con)]
        cards += [V.niche_trace_card(con, r) for r in con.execute(
            f"SELECT * FROM trackers WHERE {T.FILTER_SQL} ORDER BY name COLLATE NOCASE")]
        return _send(h, lay(con, "__opp_traces", "Traces", UX.page_traces(con, cfg, cards)), q)
    if path == "/opportunities/favorites":
        cur = q.get("folder") if "folder" in q else None
        body = UX.page_favorites(con, cfg, S.fav_list(con), S.fav_folders(con), cur)
        return _send(h, lay(con, "__opp_favorites", "Favoris", body), q)
    return False


def vendor_block(con, rows):
    """Mode Vendeur : vendeurs les plus actifs de ce scan (lien vers leur page)."""
    by = {}
    for r in rows:
        if r["status"] == "sold" and r["seller_id"]:
            b = by.setdefault(r["seller_id"], {"login": r["seller_login"], "n": 0, "ca": 0.0})
            b["n"] += 1
            b["ca"] += r["price"] or 0
    top = sorted(by.items(), key=lambda x: (x[1]["ca"], x[1]["n"]), reverse=True)[:15]
    if not top:
        return ""
    trs = "".join(f'<tr><td><a href="/opportunities/seller?id={sid}">{UX.esc(b["login"] or "#" + str(sid))}</a></td>'
                  f'<td class="n">{b["n"]}</td><td class="n">{UX.eur(b["ca"])}</td></tr>' for sid, b in top)
    return (f'<section class="card"><h2>Vendeurs de ce scan</h2><p class="h2s">Mode Vendeur : qui vend le plus dans cette catégorie.</p>'
            f'<table class="otable"><thead><tr><th>Vendeur</th><th class="n">Ventes</th><th class="n">CA estimé</th></tr></thead>'
            f'<tbody>{trs}</tbody></table></section>')


def esc_title(m):
    return UX.esc(m.get("title"))


def safe(s):
    return "".join(c if c.isalnum() else "_" for c in str(s or "scan"))[:50]


def niche_links(con, cfg, SV):
    """Type de pièce → marques de niche (page Marques de niche) qui s'y vendent, la plus solide d'abord."""
    out = {}
    try:
        rows = SV.niche_results(con, cfg)
    except Exception:
        return out
    order = {"confirmed": 0, "early": 1, "interest": 2}
    for r in sorted(rows, key=lambda r: (order.get(r["stage"], 3), -r["score"])):
        lst = out.setdefault(r["type"], [])
        if all(x["brand"] != r["brand"] for x in lst):
            lst.append({"brand": r["brand"], "stage": r["stage"], "price": r["price"], "sold": r["sold"]})
    return out


def other_brands(con, cfg, SV, row, niches, limit=15):
    """Autres marques peu connues vendues dans cette catégorie : ni grand public, ni déjà dans tes filtres,
    ni déjà en Marques de niche. Avec leur état dans l'analyse des niches (bouton « Analyser »)."""
    big = SV.big_brands(con, cfg)
    mine = SV.FilterBrands(con)
    known = {P.norm(x["brand"]) for lst in niches.values() for x in lst}
    counts, prices = {}, {}
    for r in row["rows"]:
        b = (r["brand"] or "").strip()
        k = P.norm(b)
        if not b or k in ("", "sans marque") or k in big or k in known or b in mine or P.filtre_nom(k, cfg):
            continue
        counts[b] = counts.get(b, 0) + 1
        prices.setdefault(b, []).append(r["price"])
    keys = {P.norm(b): b for b in counts}
    status = {}
    if keys:
        part = list(keys)
        for k, st, req in con.execute(f"""SELECT key, status, requested_at FROM pep_brands
                                         WHERE key IN ({','.join('?' * len(part))})""", part):
            status[k] = "programmee" if req and st == "candidat" else st
    out = [{"brand": b, "key": P.norm(b), "sales": n, "price": MK.med(prices[b]), "status": status.get(P.norm(b))}
           for b, n in counts.items() if status.get(P.norm(b)) not in P.EXCLUES]
    out.sort(key=lambda x: (-x["sales"], -(x["price"] or 0)))
    return out[:limit]


def _int(x, default):
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def _send(h, html_, q):
    if q.get("msg"):
        html_ = html_.replace("<main>", f'<main><div class="msg {UX.esc(q.get("kind", "ok"))}">{UX.esc(q["msg"])}</div>', 1)
    h.send_html(html_)
    return True


# ---------------------------------------------------------------- POST

def post(h, path, f, multi, SV):
    if not (path.startswith("/opportunities/") or path == "/api/favorites/toggle"):
        return False
    cfg = T.load_config()
    con = T.db()
    try:
        S.ensure(con)
        if path == "/opportunities/niches/analyze":
            if P.request_analysis(con, f.get("key", "")):
                SV.discovery_lists.invalidate()
                h.send_json({"queued": True})
            else:
                h.send_json({"error": "Cette marque n’est plus candidate. Actualise les résultats."}, 409)
            return True
        if path == "/opportunities/scan/save":
            editing = f.get("editing") or None
            try:
                c = S.criteria_from_form(f, multi)
            except ValueError as e:
                return _form_error(h, con, cfg, SV, [str(e)], None, f, editing)
            unknown = S.resolve_brands(con, c)
            errors = S.validate(c)
            if unknown:
                errors.append("Marque(s) inconnue(s) du catalogue Vinted local : " + ", ".join(unknown)
                              + ". Choisis-la dans les suggestions (« Nom #id »).")
            if errors:
                return _form_error(h, con, cfg, SV, errors, c, f, editing)
            if editing and S.get(con, editing):
                S.update(con, editing, c, f.get("title"), f.get("mode"))
                SV.log(f"Scan « {S.meta(S.get(con, editing)).get('title')} » modifié")
                name = editing
            else:
                name = S.create(con, c, f.get("title"), f.get("mode", "niche"))
                SV.log(f"Scan « {S.meta(S.get(con, name)).get('title')} » lancé ({len(S.slices(c))} tranche(s))")
                S.STATE["next_at"] = 0
            h.redirect("/opportunities/scan/view?" + urlencode({"name": name}),
                       "Scan enregistré." if editing else "Scan lancé : la collecte démarre (une tranche à la fois, sans ralentir le flux direct).")
            return True
        if path == "/opportunities/scan/delete":
            row = S.get(con, f.get("name", ""))
            title = S.meta(row).get("title") if row else ""
            if S.delete(con, f.get("name", "")):
                SV.log(f"Scan « {title} » supprimé")
                h.redirect("/opportunities/scan", f"Scan « {title} » supprimé.")
            else:
                h.redirect("/opportunities/scan", "Scan introuvable.", "err")
            return True
        if path == "/opportunities/traces/new":
            try:
                sid, login, domain = S.parse_profile(f.get("profile", ""), con)
            except ValueError as e:
                cards = [V.trace_card(con, r) for r in S.list_traces(con)]
                h.send_html(SV.layout(con, "__opp_traces", "Traces", UX.page_traces(con, cfg, cards, str(e))), 400)
                return True
            name, created = S.create_trace(con, sid, login, domain, f.get("tag", ""))
            S.STATE["next_at"] = 0
            if created:
                SV.log(f"Trace posée sur le vendeur {login or sid}")
            h.redirect(f"/opportunities/seller?id={sid}", "Trace posée : son dressing sera relu régulièrement."
                       if created else "Ce vendeur est déjà tracé.")
            return True
        if path == "/opportunities/traces/delete":
            S.delete(con, f.get("name", ""))
            h.redirect("/opportunities/traces", "Trace supprimée.")
            return True
        if path == "/api/favorites/toggle":
            kind = f.get("kind", "")
            if kind not in UX.KIND_LABELS or not f.get("key"):
                h.send_json({"error": "favori invalide"}, 400)
                return True
            try:
                data = json.loads(f.get("data") or "{}")
            except ValueError:
                data = {}
            on = S.fav_toggle(con, kind, f["key"], f.get("label") or f["key"], data if isinstance(data, dict) else {})
            h.send_json({"on": on})
            return True
        if path == "/opportunities/favorites/folder/new":
            try:
                S.folder_create(con, f.get("name"))
            except ValueError as e:
                h.redirect("/opportunities/favorites", str(e), "err")
                return True
            h.redirect("/opportunities/favorites?" + urlencode({"folder": f.get("name", "").strip()[:40]}), "Dossier créé.")
            return True
        if path == "/opportunities/favorites/folder/rename":
            try:
                S.folder_rename(con, f.get("old", ""), f.get("new"))
            except ValueError as e:
                h.redirect("/opportunities/favorites", str(e), "err")
                return True
            h.redirect("/opportunities/favorites", "Dossier renommé.")
            return True
        if path == "/opportunities/favorites/folder/delete":
            S.folder_delete(con, f.get("name", ""))
            h.redirect("/opportunities/favorites", "Dossier supprimé (ses favoris sont gardés, sans dossier).")
            return True
        if path == "/opportunities/favorites/move":
            S.fav_move(con, f.get("id", 0), f.get("folder", ""))
            h.redirect("/opportunities/favorites", "Favori rangé.")
            return True
        if path == "/opportunities/favorites/delete":
            S.fav_delete(con, f.get("id", 0))
            h.redirect("/opportunities/favorites", "Favori retiré.")
            return True
        return False
    finally:
        con.close()


def _form_error(h, con, cfg, SV, errors, c, f, editing):
    if editing:
        body = UX.head("Modifier le scan", "") + UX.scan_form(con, cfg, c, f.get("title", ""), f.get("mode", "niche"),
                                                              editing=editing, errors=errors)
    else:
        body = UX.page_scan_list(con, cfg, history(con, cfg), S.fav_keys(con, "scan"), errors,
                                 {"criteria": c, "title": f.get("title", ""), "mode": f.get("mode", "niche")})
    h.send_html(SV.layout(con, "__opp_scan", "Scan", body), 400)
    return True


# ---------------------------------------------------------------- pré-remplissage de /filters/new

def filter_seed(con, cfg, q):
    """Filtre d'achat pré-rempli depuis un scan (bouton « Ajouter aux filtres », « Créer le filtre » d'une niche
    ou d'un modèle) : catégorie, marque par identifiant, prix min, états et pays du scan ; dossier = nom du scan."""
    row = S.get(con, q.get("from_scan", ""))
    if not row:
        return None
    m = S.meta(row)
    c = dict(m.get("criteria") or {})
    crit = F.criteria_from_url(S.scan_url(c))
    name = m.get("title", "Scan")
    if q.get("niche_brand"):
        if (q.get("brand_id") or "").isdigit():
            crit["brand"] = [q["brand_id"]]
            F.remember_labels(con, "brand", {q["brand_id"]: q["niche_brand"]})
        else:
            crit["search_text"] = " ".join(x for x in (crit.get("search_text"), q["niche_brand"]) if x)
        if (q.get("niche_catalog") or "").isdigit():
            crit["catalog"] = [q["niche_catalog"]]
        name = q["niche_brand"]
        cats = F.labels(con, "catalog")
        if crit.get("catalog") and len(crit["catalog"]) == 1:
            name += " · " + cats.get(str(crit["catalog"][0]), "").split(" › ")[-1]
    if q.get("kw"):
        crit["search_text"] = q["kw"]
        name = f"{q.get('niche_brand', '')} {q['kw']}".strip()
    if (q.get("niche_max") or "").replace(".", "", 1).isdigit():
        crit["price_to"] = float(q["niche_max"])
    return {"name": name[:60], "folder": m.get("title", "")[:40], "criteria": crit, "active": True, "live": True,
            "bot_vtools": False, "bot_kops": False, "meta": {"source": "scan"}}


def activity(con, c, now=None):
    """« Ce filtre en ce moment » : annonces par jour qui correspondent au filtre, estimées sur 7 jours à partir
    des annonces déjà collectées par tous les trackers (marque par identifiant ou par nom, mots-clés, prix, catégorie)."""
    now = now or T.now()
    since = T.iso(now - timedelta(days=7))
    where, args = ["first_seen>=?"], [since]
    names = []
    if c.get("brand"):
        bl = F.labels(con, "brand")
        names = [bl[str(b)] for b in c["brand"] if bl.get(str(b))]
        cond = [f"brand_id IN ({','.join('?' * len(c['brand']))})"]
        args += [int(b) for b in c["brand"]]
        if names:
            cond.append(f"brand IN ({','.join('?' * len(names))}) COLLATE NOCASE")
            args += names
        where.append("(" + " OR ".join(cond) + ")")
    for w in (c.get("search_text") or "").split()[:4]:
        where.append("(title LIKE ? OR brand LIKE ?)")
        args += [f"%{w}%", f"%{w}%"]
    if c.get("catalog"):
        cats = F.labels(con, "catalog")
        ids = set()
        for cid in c["catalog"]:
            base = cats.get(str(cid))
            ids |= {k for k, v in cats.items() if base and (v == base or v.startswith(base + " › "))} | {str(cid)}
        where.append(f"(catalog_id IS NULL OR catalog_id IN ({','.join('?' * len(ids))}))")
        args += [int(i) for i in ids]
    if c.get("price_from") is not None:
        where.append("price>=?")
        args.append(c["price_from"])
    if c.get("price_to") is not None:
        where.append("price<=?")
        args.append(c["price_to"])
    if len(where) == 1:
        return {"n7": None, "per_day": None, "level": None}
    n7 = con.execute(f"SELECT COUNT(DISTINCT id) FROM items WHERE {' AND '.join(where)}", args).fetchone()[0]
    per_day = n7 / 7
    level = "strict" if per_day < 1 else ("large" if per_day > 50 else "ok")
    return {"n7": n7, "per_day": per_day, "level": level}
