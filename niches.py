"""Découverte de marques. Une seule observation par annonce, horizons comparables,
et une séparation stricte entre ventes, premiers résultats et intérêt sans vente."""
from collections import Counter, defaultdict
from functools import lru_cache
from datetime import timedelta
import math
import re
from statistics import median
from urllib.parse import urlencode

import filtres as F
import live as L
import pepites as P
import tracker as T

WINDOW = timedelta(hours=48)
CATALOG = dict(F.CATALOGUE)
ROOTS = {"Hommes": "homme", "Femmes": "femme", "Enfants": "enfant"}
ROOT_IDS = {ROOTS[label]: key for key, label in F.GENRES if label in ROOTS}
MEN = re.compile(r"\b(hommes?|men|mens|man|uomo|herren|hombre|heren|homem)\b")
WOMEN = re.compile(r"\b(femmes?|women|womens|woman|donna|damen|mujer|dames|mulher)\b")
BUNDLES = re.compile(r"\b(lot de|lots?|bundle|pack of|set of|lotto di|lote de)\s*\d*\b")
# Un modèle doit être identifiable et recherchable. Les mentions de couleur et taille
# ne sont jamais utilisées. Les variantes sont spécifiques à la marque.
MODELS = L.MODELS


def signature(r):
    text = (r["title"] or "").casefold().replace("moth tech", "mothtech")
    if BUNDLES.search(text) or P.TITRES_SUSPECTS.search(text):
        return None
    path = CATALOG.get(str(r["catalog_id"])) or []
    kind, conflict = L.classify(text, r["brand"], r["catalog_id"])
    if conflict:
        return None
    sex = ROOTS.get(path[0]) if path else None
    if not sex:
        if L._KIDS.search(text):
            sex = "enfant"
        elif bool(MEN.search(text)) != bool(WOMEN.search(text)):
            sex = "homme" if MEN.search(text) else "femme"
    if kind:
        kind = kind.removesuffix(" enfant")
    if not kind and len(path) >= 3 and sex:
        leaf = path[-1].lower()
        if " et " not in leaf and "autre" not in leaf:
            kind = leaf
    if not kind:
        return None
    model = next((w for w in MODELS.get(P.norm(r["brand"]), ())
                  if re.search(r"\b" + re.escape(w) + r"\b", text)), "")
    return sex or "public non précisé", kind, model


def _records(con, cfg, mine, big, now):
    """Cibler d'abord les marques à étudier. Ne jamais construire une fenêtre SQL
    sur l'ensemble des centaines de milliers d'annonces de l'exploration."""
    since = T.iso(now - timedelta(days=30))
    blocked = set(P.EXCLUES) | {"trop_bon_marche", "introuvable", "confidentielle"}
    meta = {r["key"]: r for r in con.execute("""
        SELECT key,name,brand_id,status,cooc_n,supply,supply_exact FROM pep_brands
        WHERE status!='candidat' OR supply IS NOT NULL""")}
    excluded = {P._plain(k) for k in big} | {P._plain(k) for k,b in meta.items() if b["status"] in blocked}
    excluded.add("sansmarque")
    keys = {}

    def allowed(name):
        if name not in keys:
            keys[name] = bool(name and P._plain(name) not in excluded and name not in mine
                              and not P.filtre_nom(name, cfg) and not P.imitation(name, cfg))
        return keys[name]

    # Pour les marques mesurées directement, conserver l'échantillon de la marque.
    # Les observations issues d'une recherche personnelle ne changent pas sa composition.
    records = {}
    monitored = set()
    for r in con.execute("""SELECT p.id,b.name AS brand,b.brand_id,p.catalog_id,p.title,p.price,
                p.first_seen,p.status,p.sold_at,p.checked_at,p.seller_id,p.photo,p.favs,p.url,p.size,p.condition,p.shade
            FROM pep_items p JOIN pep_brands b ON b.key=p.brand_key
            WHERE p.first_seen>=? AND b.status IN ('observation','reference','candidat','grand_public')
            AND p.currency='EUR'""", (since,)):
        if allowed(r["brand"]):
            monitored.add(P.norm(r["brand"]))
            records[r["id"]] = dict(r)

    # Complément pour les nouvelles marques détectées par les scans ou l'exploration.
    # Chercher les ventes d'abord, puis récupérer AUSSI toutes les invendues de ces marques.
    names = [name for (name,) in con.execute("""SELECT brand FROM items
        WHERE status='sold' AND sold_at>=? AND currency='EUR' AND price>0
        GROUP BY brand COLLATE NOCASE HAVING count(DISTINCT id)>=2""", (since,))
        if allowed(name) and P.norm(name) not in monitored]
    for start in range(0, len(names), 900):
        chunk = names[start:start+900]
        for r in con.execute(f"""SELECT id,brand,brand_id,catalog_id,title,price,first_seen,
                status,sold_at,max(coalesce(last_checked,''),coalesce(last_seen,'')) AS checked_at,
                seller_id,photo,favs,url,size,condition,shade FROM items
                WHERE brand COLLATE NOCASE IN ({','.join('?'*len(chunk))}) AND currency='EUR'""", chunk):
            prev = records.get(r["id"])
            if prev is None:
                records[r["id"]] = dict(r)
                continue
            prev["first_seen"] = min(prev["first_seen"], r["first_seen"])
            prev["checked_at"] = max(prev["checked_at"] or "", r["checked_at"])
            for field in ("catalog_id", "brand_id", "seller_id", "photo"):
                prev[field] = prev[field] or r[field]
            if r["status"] == "sold" and r["sold_at"] and (not prev["sold_at"] or r["sold_at"] < prev["sold_at"]):
                prev.update(status="sold", sold_at=r["sold_at"], price=r["price"])
    return records.values(), meta, monitored


def buy_limit(prudent, cfg):
    """Plafond avant frais, sous les deux contraintes de prudence et de coefficient."""
    reserve = sum(float(cfg.get(k, v)) for k, v in (("niche_marge_cible_pct", .25),
                  ("niche_risque_invendu_pct", .10), ("niche_couts_pct", .05)))
    coef = max(1, float(cfg.get("niche_objectif_coef", 2)))
    net = prudent * min(1 - reserve, 1 / coef)
    return max(0, math.floor((net - float(cfg.get("frais_protection_fixe", .7))
                              - float(cfg.get("niche_livraison_eur", 0))) /
                             (1 + float(cfg.get("frais_protection_pct", 5)) / 100)))


def catalogs(rows, limit=5):
    """Catégories Vinted où la niche se vend vraiment : ventes d'abord, sinon annonces observées.
    Une catégorie marginale (moins de 15 % des pièces) est écartée pour ne pas élargir le filtre."""
    sold = [r for r in rows if r.get("status") == "sold"]
    counts = Counter(str(r.get("catalog_id")) for r in (sold or rows) if str(r.get("catalog_id") or "").isdigit())
    total = sum(counts.values())
    return [c for c, k in counts.most_common(limit) if k >= .15 * total]


_SPECIAL = re.compile(r"sport|maternit|ski|snowboard|moto|randonn|déguisement|costume", re.I)


def base_kind(kind):
    """« veste en cuir » → (« veste », « cuir ») : le type couvert par la catégorie et la précision restante."""
    kind = kind or ""
    base = next((k for k in L._KINDS if kind == k or kind.startswith(k + " ")), kind)
    return base, re.sub(r"^(en|de|d')\s*", "", kind[len(base):].strip())


def types(label):
    return [L._TYPES[m.group(1)] for m in L._PRODUCT.finditer(label.casefold())]


def covers(kind, cats):
    """Vrai si les catégories désignent le type lui-même, pas seulement son rayon (derbies → Chaussures)."""
    base = base_kind(kind)[0]
    tree = dict(F.CATALOGUE)
    return bool(cats) and all(base in types(tree.get(c, [""])[-1]) or tree.get(c, [""])[-1].casefold() == base
                              for c in cats)


@lru_cache(maxsize=None)
def kind_catalogs(kind, sex):
    """Catégories Vinted d'un type de pièce, d'après les noms de l'arbre Vinted.
    Garde le nœud le plus large (ses sous-catégories sont incluses), écarte sport et maternité,
    et refuse une catégorie dont le nom ou le parent désigne une autre famille (« Vestes en jean »)."""
    kind = base_kind(kind)[0]
    root = {v: k for k, v in ROOTS.items()}.get(sex)
    family = next((kinds for kinds in L._FAMILY.values() if kind in kinds), {kind})
    hits = []
    for cid, path in F.CATALOGUE:
        path = tuple(path)
        if len(path) < 2 or path[0] != (root or path[0]) or path[0] not in ROOTS or (not root and path[0] == "Enfants"):
            continue
        if any(_SPECIAL.search(x) for x in path):
            continue
        leaf = types(path[-1])
        if not ((leaf and leaf[0] == kind) or path[-1].casefold() == kind):
            continue
        if any(t and not set(t) & family for t in map(types, path[2:-1])):
            continue
        hits.append((cid, path))
    if not hits and kind != "chaussures" and "chaussures" in family:
        return kind_catalogs("chaussures", sex)  # derbies, etc. : rayon chaussures entier
    return tuple(c for c, p in hits if not any(p[:len(q)] == q and p != q for _, q in hits))[:6]


def links(n):
    """L'éditeur de filtre et la recherche externe doivent porter exactement les mêmes critères."""
    cats = n.get("catalogs") or []
    # Avec les vraies catégories, le type de pièce est déjà couvert : ne pas l'exiger aussi dans le titre.
    query = " ".join(x for x in ((base_kind(n["type"])[1] if covers(n["type"], cats) else n["type"]), n["detail"]) if x)
    if not n["brand_id"]:
        query = (n["brand"] + " " + query).strip()
    vt = {"search_text": query, "order": "newest_first"}
    form = {"discover": n["name"], "niche_query": query, "niche_brand": n["brand"]}
    if n["brand_id"]:
        vt["brand_ids[]"] = form["brand_id"] = n["brand_id"]
    if cats:
        vt["catalog[]"] = cats
        form["niche_catalog"] = ",".join(cats)
    elif n["sex"] in ROOT_IDS:
        vt["catalog[]"] = form["niche_catalog"] = ROOT_IDS[n["sex"]]
    if n["buy"]:
        vt["price_to"] = form["niche_max"] = n["buy"]
    return "/filters/new?" + urlencode(form), "https://www.vinted.fr/catalog?" + urlencode(vt, doseq=True)


def signals(complete, priced, now):
    # Two equal cohorts. Each listing had its entire 48h observation window.
    rates = []
    for offset in (0, 7):
        end = now - WINDOW - timedelta(days=offset)
        cohort = [r for r in complete if end - timedelta(days=7) < r["start"] <= end]
        if len(cohort) >= 10 and sum(r["covered"] for r in cohort) >= .7 * len(cohort):
            rates.append(sum(r["hours"] is not None for r in cohort) / len(cohort))
    trend = round(100 * (rates[0] - rates[1])) if len(rates) == 2 else None
    dimensions = []
    for field, label in (("size","Taille"), ("condition","État"), ("shade","Couleur")):
        groups = defaultdict(list)
        for r in priced:
            value = r.get(field)
            if value:
                groups[value].append(r["price"])
        for value, prices in sorted(groups.items(), key=lambda pair:-len(pair[1]))[:3]:
            if len(prices) >= 3:
                dimensions.append([label, value, len(prices), median(prices)])
    return dict(trend=trend, dimensions=dimensions)


def _group(rs, now, cfg, measured):
    """Les confirmations utilisent toutes les annonces assez anciennes, y compris les invendues.
    Les pistes récentes n'affichent ni taux comparable ni recommandation de prix."""
    min_price = float(cfg.get("opportunite_prix_min", 25))
    complete = [r for r in rs if now - r["start"] >= WINDOW]
    fast = [r for r in complete if r["hours"] is not None]
    checked = sum(r["covered"] for r in complete)
    n = len(complete)
    coverage = checked / n if n else 0
    fast_rate = len(fast) / n if n else 0
    priced = [r for r in fast if r["price"] and r["price"] > 0]
    vendors = Counter(r["seller_id"] for r in priced if r["seller_id"])
    confident = (n >= 20 and len(priced) >= 5 and fast_rate >= .15 and coverage >= .70
                 and len(vendors) >= 3 and max(vendors.values()) <= len(priced) / 2)
    if confident:
        stage, sample, sold = "confirmed", complete, priced
    else:
        sample = [r for r in rs if now - r["start"] <= timedelta(days=7)]
        sold = [r for r in sample if r["hours"] is not None and r["price"] and r["price"] > 0]
        if len({r["seller_id"] for r in sold if r["seller_id"]}) >= 2:
            stage = "early"
        elif measured:
            # La rareté seule ne suffit pas. On cherche un intérêt répété chez des vendeurs distincts.
            stage = "interest"
            sample = [r for r in sample if r["status"] == "active" and r["price"] and r["price"] > 0]
            if len(sample) < 8 or median(r["favs"] or 0 for r in sample) < 4:
                return
        else:
            return
        if n >= 20 and coverage >= .70 and fast_rate < .15:
            return  # preuve de faible rotation : ne pas recycler la niche comme simple signal
    sellers = Counter(r["seller_id"] for r in sample if r["seller_id"])
    if not sellers or max(sellers.values()) > .35 * len(sample) or (stage == "interest" and len(sellers) < 6):
        return
    if len(sample) >= 10 and len(set(P.norm(r["title"]) for r in sample)) < .4 * len(sample):
        return
    evidence = sold if stage != "interest" else sample
    prices = sorted(r["price"] for r in evidence)
    typical = median(prices)
    prudent = prices[(len(prices) - 1) // 4]
    if typical < min_price or prudent < min_price * .8:
        return
    days = median(r["hours"] for r in sold) / 24 if sold else None
    favs = median(r["favs"] or 0 for r in sample)
    buy = None
    if stage == "confirmed":
        buy = buy_limit(prudent, cfg)
        if not buy:
            return
        # Borne prudente du taux, délai et dispersion. Le prix seul ne donne aucun point.
        score = P.wilson(len(fast), n, z=1.96) * (.8 + .2 * (1 - days/2)) * (.75 + .25 * prudent/typical)
    elif stage == "early":
        score = P.wilson(len(sold), len(sample)) * (1 - .25 * days/2)
    else:
        score = P.wilson(sum((r["favs"] or 0) >= 5 for r in sample), len(sample)) * min(1, favs/12)
    evidence = sorted(evidence, key=lambda r: (r["sold_at"] or "", r["favs"] or 0, r["id"]), reverse=True)
    return dict(stage=stage, sold=len(sold) if stage != "interest" else 0, closed=len(sample),
                rate=fast_rate if confident else None, days=days if stage != "interest" else None,
                resale=typical if stage != "interest" else None, price=typical, prudent=prudent, buy=buy,
                score=score, signals=signals(complete, priced, now), checked=checked, mature=n, sellers=len(sellers), favs=favs,
                photo=next((r["photo"] for r in evidence if r["photo"]), None),
                examples=[{k: r[k] for k in ("id","title","price","photo","hours","sold_at","favs","seller_id")} for r in evidence[:6]])


def rank(con, cfg, mine, big, now=None):
    now = now or T.now()
    rows, meta, monitored = _records(con, cfg, mine, big, now)
    groups = defaultdict(list)
    for r in rows:
        try:
            start = T.parse_iso(r["first_seen"])
            if not timedelta() <= now - start <= timedelta(days=30):
                continue
            sold = T.parse_iso(r["sold_at"]) if r["status"] == "sold" and r["sold_at"] else None
            if sold and not start <= sold <= now:
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        sig = signature(r)
        if not sig:
            continue
        if not r.get("shade"):
            color = re.search(r"\b(noir|bleu|blanc|beige|gris|vert|rouge|marron|kaki|rose|violet|bordeaux|camel|orange|écru)\b", (r["title"] or "").casefold())
            if color:
                r["shade"] = color.group(1) + " (titre)"
        r["start"] = start
        r["hours"] = (sold - start).total_seconds() / 3600 if sold and sold - start <= WINDOW else None
        r["covered"] = bool(sold or r["status"] == "gone" or (r["checked_at"] or "") >= T.iso(start + WINDOW))
        groups[(P.norm(r["brand"]), *sig)].append(r)

    candidates = []
    for (key, sex, kind, model), rs in groups.items():
        b = meta.get(key)
        measured = bool(b and b["status"] == "observation" and b["brand_id"] and key in monitored)
        if measured and b["supply"] and not (float(cfg.get("pepite_offre_min", 300)) <= b["supply"]
                                           <= float(cfg.get("pepite_offre_max", 15000))):
            continue
        result = _group(rs, now, cfg, measured)
        if not result:
            continue
        brand = b["name"] if b else rs[0]["brand"]
        bid = (b["brand_id"] if b else None) or next((r["brand_id"] for r in rs if r["brand_id"]), None)
        name = " · ".join(x for x in (brand, kind, model, sex if sex in ROOT_IDS else "") if x)
        result.update(name=name, brand=brand, brand_key=key, brand_id=bid, sex=sex, type=kind, detail=model,
                      supply=b["supply"] if b and b["supply_exact"] else None, via=P.via(con, key),
                      catalogs=catalogs(rs) or list(kind_catalogs(kind, sex)))
        result["create"], result["vinted"] = links(result)
        candidates.append(result)
    order = {"confirmed": 0, "early": 1, "interest": 2}
    return sorted(candidates, key=lambda r: (order[r["stage"]], -r["score"], -r["sold"], r["name"]))


def related(con, cfg, mine, big):
    """Proximité fondée sur les mêmes dressings de particuliers, sans rapport avec le volume vendu.
    Ne garder que les paires présentes chez au moins deux personnes, jamais une simple ressemblance de nom."""
    common = defaultdict(list)
    by_seller = defaultdict(list)
    labels, stats, eligible = {}, {}, {}
    counts = Counter()
    for r in con.execute("""SELECT sb.seller_id, b.key, b.name, b.status, b.requested_at, b.supply, b.cooc_n
                            FROM seller_brands sb JOIN sellers s ON s.id=sb.seller_id
                            JOIN pep_brands b ON b.key=sb.brand_key
                            WHERE s.business=0 AND sb.n>0"""):
        if r["status"] in P.EXCLUES:
            continue
        key = r["key"]
        labels[key] = r["name"]
        by_seller[r["seller_id"]].append(key)
        counts[key] += 1
        stats[key] = r
    banned = {P._plain(k) for k in big}
    for key, n in counts.items():
        b = stats[key]
        eligible[key] = (n >= 2 and b["status"] in ("candidat", "observation") and P._plain(key) not in banned
                         and b["name"] not in mine and not P.filtre_nom(key, cfg) and not P.imitation(key, cfg))
    pairs = Counter()
    for brands in by_seller.values():
        for other in brands:
            if eligible[other]:
                for source in brands:
                    if source != other and counts[source] >= 2:
                        pairs[source, other] += 1
    for (source, other), n in pairs.items():
        if n < 2 or P._plain(source) == P._plain(other):
            continue
        b = stats[other]
        common[source].append(dict(key=other, brand=labels[other], shared=n, sellers=counts[other],
                                   queued=bool(b["requested_at"]), status=b["status"], supply=b["supply"]))
    out = []
    for key, others in common.items():
        # Pour une même référence, privilégier les associations répétées et spécifiques.
        others.sort(key=lambda r: (-r["shared"] / math.sqrt(r["sellers"] + 4), -r["shared"], r["brand"]))
        out.append(dict(brand=labels[key], sellers=counts[key], others=others[:30]))
    return sorted(out, key=lambda a: (-len(a["others"]), -a["sellers"], a["brand"]))


def refresh_pool(con, cfg, mine):
    """Repérer hors des dressings des marques de mode à étudier, sans nouvelle requête.
    Le prix est testé sur tout le groupe, jamais sur une sélection d'articles chers."""
    keys = {b["key"] for b in con.execute("""
        SELECT key FROM pep_brands WHERE status='candidat' AND market_count>=6""")}
    big = {P._plain(k) for k in P.mainstream(cfg)}
    accepted = {}
    groups = defaultdict(list)
    since = T.iso(T.now() - timedelta(days=14))
    for r in con.execute("""SELECT brand, title, price, seller_id, favs, condition
            FROM items WHERE tracker='__exploration__' AND first_seen>=? AND status='active'
            AND currency='EUR' AND price>0 AND seller_id IS NOT NULL AND COALESCE(seller_pro,0)=0""", (since,)):
        name = r["brand"]
        if name not in accepted:
            k = P.norm(name)
            accepted[name] = k if (k in keys and name not in mine and P._plain(k) not in big
                                   and not P.filtre_nom(k, cfg) and not P.imitation(k, cfg)) else None
        key = accepted[name]
        if key and not (P.TITRES_SUSPECTS.search(P.norm(r["title"])) or BUNDLES.search(P.norm(r["title"]))):
            kind = L.product(r["title"], name)
            if kind:
                groups[key, kind].append(r)
    pool = {}
    for (key, kind), rs in groups.items():
        owners = Counter(r["seller_id"] for r in rs)
        if len(owners) < 6 or max(owners.values()) > .25 * len(rs):
            continue
        prices = sorted(r["price"] for r in rs)
        if median(prices) < max(P.prix_min(cfg), float(cfg.get("pepite_prix_recherche_min", 40))):
            continue
        if prices[(len(prices)-1)//4] < P.prix_min(cfg):
            continue
        if P.suspect([dict(title=r["title"], price=r["price"], nwt=P.is_nwt(r["condition"])) for r in rs]):
            continue
        # Préférer un intérêt réparti chez plusieurs vendeurs à une seule annonce très populaire.
        engaged = len({r["seller_id"] for r in rs if (r["favs"] or 0) >= 2})
        score = P.wilson(engaged, len(owners)) + .05 * min(1, len(owners)/15)
        if key not in pool or pool[key][-1] < score:
            pool[key] = (key, kind, len(owners), len(rs), median(prices), score)
    with con:
        con.execute("DELETE FROM pep_outside")
        con.executemany("INSERT INTO pep_outside VALUES(?,?,?,?,?,?)", pool.values())
        con.execute("INSERT OR REPLACE INTO pep_meta VALUES('outside_at',?)", (int(T.now().timestamp()),))
    return len(pool)


def outside(con, mine):
    rows = con.execute("""SELECT b.name AS brand, b.key, b.requested_at, p.kind, p.sellers,
            p.listings, p.price FROM pep_outside p JOIN pep_brands b ON b.key=p.key
            WHERE b.status='candidat' ORDER BY p.score DESC, b.key""")
    return [dict(r) for r in rows if r["brand"] not in mine]

