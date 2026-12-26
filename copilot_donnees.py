"""Mesures vérifiables du Copilote. Lecture seule : carnet, marché observé, filtres.

Les montants sont en euros. Chaque fonction renvoie des nombres et la taille d'échantillon qui les justifie.
"""
from collections import Counter, defaultdict
from datetime import date, timedelta
import math
import re
from statistics import median
import threading
import time

import carnet
import market_sales
import niches as N
import pepites as P
import pilotage
import tracker as T
from copilot import MONTHS, plain
from copilot_market import SEASONS

ACCENTS = {"fevrier": "février", "aout": "août", "decembre": "décembre"}
SAISONS = {k: set(v) for k, v in SEASONS.items()}
SAISONS["hiver"] |= {"veste en peau lainée", "manteau en peau lainée", "veste en cuir"}


def euro(v, signe=False):
    """Format français, sans décimales inutiles."""
    if v is None:
        return "inconnu"
    v = round(float(v) + 0.0, 2)
    brut = f"{abs(v):,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00")
    return ("-" if v < 0 else "+" if signe and v > 0 else "") + brut + " €"


def pct(v, signe=False):
    if v is None:
        return "inconnu"
    s = f"{abs(100 * v):.1f}".replace(".", ",").removesuffix(",0")
    return ("-" if v < 0 else "+" if signe and v > 0 else "") + s + " %"


def nombre(v):
    return f"{v:.1f}".replace(".", ",").removesuffix(",0")


def quantile(xs, q):
    xs = sorted(xs)
    return xs[int((len(xs) - 1) * q)] if xs else None


def aujourd_hui():
    return date.fromisoformat(carnet.today())


# ---------------------------------------------------------------- dates

def jour(texte, today=None, futur=False):
    """« hier », « il y a 3 jours », « lundi », « 12 décembre », « 2026-12-01 », « 12/12 » → date ou None."""
    today = today or aujourd_hui()
    if not texte:
        return None
    s = str(texte).strip()
    m = re.match(r"(20\d\d)-(\d\d?)-(\d\d?)", s)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.match(r"(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?$", s)
        if m:
            an = int(m[3]) if m[3] else today.year
            d = date(an + 2000 if an < 100 else an, int(m[2]), int(m[1]))
            return d.replace(year=d.year - 1) if not m[3] and d > today and not futur else d
        q = plain(s).replace("aujourdhui", "aujourd hui")
        if q in ("aujourd hui", "ce jour", "maintenant", "ce matin", "ce soir", "today"):
            return today
        if q in ("hier", "hier soir", "hier matin", "yesterday"):
            return today - timedelta(days=1)
        if q in ("avant hier", "avanthier"):
            return today - timedelta(days=2)
        m = re.search(r"(?:il y a|ya|y a) (\d+|un|une|deux|trois) (jours?|semaines?)", q)
        if m:
            n = {"un": 1, "une": 1, "deux": 2, "trois": 3}.get(m[1]) or int(m[1])
            return today - timedelta(days=n * (7 if m[2].startswith("s") else 1))
        jours = "lundi mardi mercredi jeudi vendredi samedi dimanche".split()
        for i, nom in enumerate(jours):
            if re.search(r"\b" + nom + r"\b", q):
                return today - timedelta(days=((today.weekday() - i) % 7) or 7)
        m = re.search(r"\b(\d{1,2})(?:er)? (" + "|".join(MONTHS) + r")(?: (20\d\d))?", q)
        if m:
            d = date(int(m[3]) if m[3] else today.year, MONTHS.index(m[2]) + 1, int(m[1]))
            return d.replace(year=d.year - 1) if not m[3] and d > today and not futur else d
    except ValueError:
        return None
    return None


def mois_nom(cle):
    nom = MONTHS[int(cle[5:7]) - 1]
    return ACCENTS.get(nom, nom) + " " + cle[:4]


def periode(texte, today=None):
    """Période nommée ou « AAAA-MM-JJ/AAAA-MM-JJ » → (début, fin, libellé). None si incompréhensible."""
    today = today or aujourd_hui()
    s = str(texte or "ce_mois").strip()
    q = plain(s.replace("_", " "))
    debut_mois = today.replace(day=1)
    fin_prec = debut_mois - timedelta(days=1)
    lundi = today - timedelta(days=today.weekday())
    fixes = {
        "aujourd hui": (today, today, "aujourd’hui"), "hier": (today - timedelta(1), today - timedelta(1), "hier"),
        "cette semaine": (lundi, today, "cette semaine"),
        "semaine derniere": (lundi - timedelta(7), lundi - timedelta(1), "la semaine dernière"),
        "ce mois": (debut_mois, today, "ce mois-ci"),
        "mois dernier": (fin_prec.replace(day=1), fin_prec, "le mois dernier"),
        "cette annee": (date(today.year, 1, 1), today, "cette année"), "tout": (None, today, "depuis le début"),
    }
    q = {"depuis le debut": "tout", "la semaine derniere": "semaine derniere", "le mois dernier": "mois dernier",
         "ce mois ci": "ce mois", "aujourdhui": "aujourd hui", "annee": "cette annee", "mois": "ce mois"}.get(q, q)
    if q in fixes:
        return fixes[q]
    m = re.search(r"(\d+) ?(j|jours?|semaines?|mois)\b", q)
    if m and not re.match(r"20\d\d", s):
        n = int(m[1]) * (1 if m[2].startswith("j") else 7 if m[2].startswith("s") else 30)
        if 0 < n <= 3660:
            return today - timedelta(days=n - 1), today, f"les {n} derniers jours"
    m = re.fullmatch(r"(20\d\d-\d\d-\d\d)\s*(?:/|au|à|\.\.)\s*(20\d\d-\d\d-\d\d)", s)
    if m:
        a, b = jour(m[1]), jour(m[2])
        return (a, b, f"du {a:%d/%m/%Y} au {b:%d/%m/%Y}") if a and b and a <= b else None
    m = re.fullmatch(r"(20\d\d)-(\d\d)", s)
    cle = None
    if m and 1 <= int(m[2]) <= 12:
        cle = s
    else:
        m = re.search(r"\b(" + "|".join(MONTHS) + r")(?: (20\d\d))?\b", q)
        if m:
            mo = MONTHS.index(m[1]) + 1
            cle = f"{m[2] or (today.year if mo <= today.month else today.year - 1)}-{mo:02d}"
    if cle:
        a = date(int(cle[:4]), int(cle[5:]), 1)
        b = (a.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return a, min(b, today) if a <= today else b, mois_nom(cle)
    return None


# ---------------------------------------------------------------- carnet

_LAINEE = re.compile(r"shearling|montone|mouton|lammfell|\bfell\b|\bb ?3\b|aviat|flieger|peau laine|ovino|trapper|bombardier|piloto")
_CUIR = re.compile(r"\bcuir\b|leather|leder|\bpelle\b|\bpiel\b|perfecto|motera")
_marques = {}


def famille(item):
    """Type de pièce d'un article du carnet, d'après sa catégorie sinon son titre (souvent en langue étrangère)."""
    import live
    if item.get("category"):
        return item["category"].strip().lower()
    q = plain(item["name"])
    if re.search(r"\b(pull|sweat|sac|chaussure|lunettes|pantalon)", q):
        return live.product(item["name"], item.get("brand") or "") or "autre"
    if _LAINEE.search(q):
        return "aviateur et peau lainée"
    if _CUIR.search(q):
        return "veste en cuir"
    kind = live.product(item["name"], item.get("brand") or "")
    if kind:
        return kind
    if "barbour" in q:
        return "veste"
    return "veste" if re.search(r"jacke|cazadora", q) else "autre"


def _connues(con):
    chemin = T.DB_PATH
    if chemin in _marques and time.monotonic() - _marques[chemin][0] < 600:
        return _marques[chemin][1]
    noms = {}
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='ref_labels'").fetchone():
        vagues = set("""vintage cuir leather original shearling jeans collection classic design streetwear fashion paris
            italy homme femme blouson manteau veste bomber military sport denim black brown aviator sans marque
            giacca giubbotto cappotto pelle jacke jacket leder lederjacke lammfell shearling montone chaqueta cazadora abrigo
            suede oversize unisex premium luxury handmade western biker""".split())
        for nom, _ in con.execute("SELECT name,n FROM ref_labels WHERE kind='brand' AND n>=5 ORDER BY n"):
            cle = plain(nom)
            if len(cle) >= 5 and not set(cle.split()) <= vagues | {"real", "vera", "genuine", "made", "in", "style", "the", "de", "en"}:
                noms[cle] = nom
    _marques[chemin] = (time.monotonic(), noms)
    return noms


def marque_de(con, item):
    """(marque, saisie ?) : marque du carnet, sinon marque lue dans le titre."""
    if (item.get("brand") or "").strip():
        return item["brand"].strip(), True
    connues = _connues(con)
    mots = plain(item["name"]).split()
    trouve = [" ".join(mots[i:i + n]) for n in (4, 3, 2, 1) for i in range(len(mots) - n + 1)]
    for cle in trouve:
        if cle in connues:
            return connues[cle], False
    return "", False


def duree(item):
    try:
        return (date.fromisoformat(item["sold_at"]) - date.fromisoformat(item["added_at"])).days
    except (TypeError, ValueError):
        return None


def ventes(con, a=None, b=None, items=None):
    lo, hi = (a.isoformat() if a else "0"), (b.isoformat() if b else "9")
    return [i for i in (items if items is not None else carnet.items(con))
            if i["status"] == "vendu" and i["sold_at"] and lo <= i["sold_at"] <= hi]


def resultats(con, a, b, items=None):
    rows = ventes(con, a, b, items)
    connus = [i for i in rows if carnet.profit(i) is not None]
    ca = sum(i["sale_price"] or 0 for i in rows)
    gain = sum(carnet.profit(i) for i in connus)
    delais = [d for d in map(duree, rows) if d is not None and d >= 0]
    return dict(rows=rows, n=len(rows), connus=len(connus), ca=round(ca, 2), benefice=round(gain, 2),
                panier=ca / len(rows) if rows else None, moyen=gain / len(connus) if connus else None,
                achat=sum(i["buy_price"] for i in connus) / len(connus) if connus else None,
                frais=round(sum(i["fees"] or 0 for i in rows), 2), boosts=round(sum(carnet.boost_cost(i) for i in rows), 2),
                delai=median(delais) if delais else None, jours=(b - a).days + 1 if a else None)


def historique(con, items=None, today=None, jours=None):
    """Résultats personnels confirmés par type de pièce."""
    today = today or aujourd_hui()
    debut = today - timedelta(days=jours - 1) if jours else None
    groupes = defaultdict(list)
    for i in ventes(con, debut, today, items):
        if carnet.profit(i) is not None:
            groupes[famille(i)].append(i)
    out = []
    for nom, rows in groupes.items():
        gains = [carnet.profit(i) for i in rows]
        prix = [i["sale_price"] for i in rows]
        delais = [d for d in map(duree, rows) if d is not None and d >= 0]
        out.append(dict(type=nom, n=len(rows), achat=median(i["buy_price"] for i in rows), vente=median(prix),
                        prudent=quantile(prix, .25), gain=median(gains), moyen=sum(gains) / len(gains), total=sum(gains),
                        pertes=sum(g < 0 for g in gains), delai=median(delais) if delais else None))
    return sorted(out, key=lambda r: -r["total"])


def stock(con, items=None, today=None):
    today = today or aujourd_hui()
    out = []
    for i in (items if items is not None else carnet.items(con)):
        if i["status"] == "vendu":
            continue
        try:
            age = (today - date.fromisoformat(i["added_at"])).days
        except (TypeError, ValueError):
            age = None
        out.append(dict(i, age=age, cout=None if i["buy_unknown"] else i["buy_price"], type=famille(i)))
    return sorted(out, key=lambda i: -(i["age"] or 0))


# ---------------------------------------------------------------- marché observé

_cache = {}
_verrou = threading.Lock()


def _memo(nom, con, delai, calcul):
    cle = (nom, T.DB_PATH)
    with _verrou:
        vu = _cache.get(cle)
        if vu and time.monotonic() - vu[0] < delai:
            return vu[1]
    valeur = calcul()
    with _verrou:
        _cache[cle] = (time.monotonic(), valeur)
    return valeur


def vider():
    with _verrou:
        _cache.clear()
    _marques.clear()


def taux_marques(con):
    """Taux de vente sous 7 jours par marque : ventes détectées / annonces suivies depuis au moins 7 jours.

    Une annonce non revérifiée compte comme invendue : le taux est un minimum, jamais gonflé par les ventes
    rapides, qui sont constatées avant les autres. Même règle que la page Marques."""
    def calcul():
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='pep_items'").fetchone():
            return {}
        out, limite = {}, T.iso(T.now() - timedelta(days=7))
        for r in con.execute("""SELECT brand_key AS k, count(*) AS suivies,
                sum(status='sold' AND julianday(sold_at)-julianday(first_seen)<=7) AS vendues,
                sum(status IN ('sold','gone') OR first_seen<=?) AS connues,
                avg(favs) AS favoris FROM pep_items GROUP BY brand_key""", (limite,)):
            out[r["k"]] = dict(suivies=r["suivies"], vendues=r["vendues"] or 0, connues=r["connues"] or 0,
                               favoris=r["favoris"])
        return out
    return _memo("taux", con, 300, calcul)


def confiance(ventes_, vendeurs, stable):
    if ventes_ >= 10 and vendeurs >= 6 and stable:
        return "élevée"
    return "moyenne" if ventes_ >= 5 and vendeurs >= 3 else "faible"


def marche(con, cfg):
    """Une ligne par marque × type × public observé avec au moins deux ventes sur 30 jours."""
    def calcul():
        import server
        groupes = market_sales.index(con)
        maintenant = T.now()
        s7, s14 = T.iso(maintenant - timedelta(days=7)), T.iso(maintenant - timedelta(days=14))
        grandes = {P._plain(k) for k in server.big_brands(con, cfg)}
        miennes = server.FilterBrands(con)
        infos = {}
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='pep_brands'").fetchone():
            infos = {r["key"]: r for r in con.execute(
                "SELECT key,brand_id,supply,status,cooc_n FROM pep_brands WHERE status!='candidat' OR supply IS NOT NULL")}
        taux = taux_marques(con)
        out = []
        for (cle, sexe, kind, modele), rows in groupes.items():
            rows = [r for r in rows if r["seller_id"] and r["sold_at"]]
            if len(rows) < 2:
                continue
            vendeurs = Counter(r["seller_id"] for r in rows)
            prix = [r["price"] for r in rows]
            mid, bas, haut = median(prix), quantile(prix, .25), quantile(prix, .75)
            divers = len(vendeurs) >= 3 and max(vendeurs.values()) * 2 <= len(rows)
            stable = (haut - bas) / mid <= .6 if mid else False
            info, t = infos.get(cle), taux.get(cle)
            suspect = P.filtre_nom(cle, cfg) or P.imitation(cle, cfg) or (info and info["status"] in P.EXCLUES)
            bids = Counter(r["brand_id"] for r in rows if r["brand_id"])
            achat = N.buy_limit(bas, cfg) if len(rows) >= 5 and divers and stable else None
            offre = info["supply"] if info else None
            grande = P._plain(cle) in grandes
            ligne = dict(marque=rows[0]["brand"], cle=cle, type=kind, modele=modele,
                         public=sexe if sexe in N.ROOT_IDS else "", ventes=len(rows), vendeurs=len(vendeurs),
                         recentes=sum(r["sold_at"] >= s7 for r in rows), avant=sum(s14 <= r["sold_at"] < s7 for r in rows),
                         median=mid, prudent=bas, haut=haut, stable=stable, divers=divers, achat=achat or None,
                         marque_id=(info["brand_id"] if info else None) or (bids.most_common(1)[0][0] if bids else None),
                         offre=offre, suivie=cle in miennes, suspecte=bool(suspect),
                         notoriete="grand public" if grande else "connue" if (offre or 0) > 15000
                         else "confidentielle" if offre is not None or len(vendeurs) < 12 else "à vérifier",
                         taux=t["vendues"] / t["connues"] if t and t["connues"] >= 25 else None,
                         taux_n=t["connues"] if t else 0, taux_k=t["vendues"] if t else 0,
                         catalogues=N.catalogs([dict(r, status="sold") for r in rows]) or list(N.kind_catalogs(kind, sexe)))
            ligne["nom"] = " · ".join(x for x in (ligne["marque"], kind, modele, ligne["public"]) if x)
            ligne["confiance"] = confiance(len(rows), len(vendeurs), stable and divers)
            if achat:
                ligne["cout"] = pilotage.cost(dict(price=achat, currency="EUR"), cfg) / 100
                ligne["marge"] = round(bas - ligne["cout"], 2)
            else:
                ligne["cout"] = ligne["marge"] = None
            ligne["score"] = score(ligne)
            out.append(ligne)
        return sorted(out, key=lambda r: -r["score"])
    return _memo("marche", con, 120, calcul)


def score(r):
    """0 à 100. Demande chez des vendeurs distincts, ventes récentes, marge prudente, taux de vente mesuré."""
    demande = min(1, math.log1p(r["vendeurs"]) / math.log1p(12))
    elan = min(1, r["recentes"] / 5)
    marge = min(1, (r["marge"] or 0) / 45)
    vitesse = min(1, P.wilson(r["taux_k"], r["taux_n"]) / .2) if r["taux_n"] >= 25 else .25
    malus = 1 if r["confiance"] == "élevée" else .9 if r["confiance"] == "moyenne" else .6
    return round(100 * (.35 * demande + .2 * elan + .25 * marge + .2 * vitesse) * malus)


def categories(con, cfg):
    import marche as M
    return _memo("categories", con, 300, lambda: M.sort_categories(M.categories(con, cfg)))


def tendances(con):
    """Marques dont les ventes détectées montent entre deux semaines de même durée."""
    def calcul():
        fin = T.now()
        a, b = T.iso(fin - timedelta(days=7)), T.iso(fin - timedelta(days=14))
        groupes = defaultdict(dict)
        for r in con.execute("""SELECT id,brand,sold_at,seller_id,price FROM items WHERE status='sold' AND sold_at>=?
                                AND brand IS NOT NULL AND price>0""", (b,)):
            cle = P.norm(r["brand"])
            if cle and cle != "sans marque":
                groupes[cle].setdefault(r["id"], r)
        out = []
        for rows in groupes.values():
            rows = list(rows.values())
            recent = [r for r in rows if r["sold_at"] >= a]
            avant = len(rows) - len(recent)
            vendeurs = len({r["seller_id"] for r in recent if r["seller_id"]})
            if len(recent) >= 5 and vendeurs >= 3:
                out.append(dict(marque=rows[0]["brand"], recent=len(recent), avant=avant, vendeurs=vendeurs,
                                prix=median(r["price"] for r in recent),
                                hausse=(len(recent) - avant) / avant if avant >= 5 else None))
        return sorted(out, key=lambda r: -(r["recent"] - r["avant"]))
    return _memo("tendances", con, 180, calcul)


# ---------------------------------------------------------------- filtres

LUXE = set( """acne studios|alexander mcqueen|balenciaga|balmain|berluti|bottega veneta|brunello cucinelli|burberry|celine|chanel|chloe|christian dior|dior|
dolce gabbana|dolce and gabbana|dsquared2|etro|fendi|givenchy|goyard|gucci|hermes|isabel marant|jacquemus|jil sander|jimmy choo|kenzo|lanvin|loewe|loro piana|
louis vuitton|maison margiela|marni|max mara|miu miu|moncler|mugler|off white|prada|ralph lauren purple label|rick owens|saint laurent|stella mccartney|
the row|thierry mugler|tom ford|valentino|versace|yves saint laurent|zegna|ermenegildo zegna|fred|cartier|barbara bui|vivienne westwood|comme des garcons|canada goose""".replace("\n", "").split("|"))


def _plafond(con, cfg, c, reco):
    """Corrige un biais : les ventes vues par un filtre plafonné sont toutes sous son maximum, leur médiane sous-estime
    la revente. Une baisse n'est conseillée que si le marché observé hors plafond la confirme."""
    if not reco.get("ok") or not c["price_to"] or reco.get("action") != "lower":
        return reco
    types = set(c["catalog"])
    lignes = [r for r in marche(con, cfg) if len(c["brand"]) == 1 and str(r["marque_id"]) == c["brand"][0]
              and (not types or types & {str(k) for k in r["catalogues"]})]
    lignes = sorted(lignes, key=lambda r: -r["ventes"])[:1]
    if not lignes or not lignes[0]["achat"]:
        return dict(ok=False, resale=reco["resale"], reason="les ventes du filtre sont limitées par son propre maximum : pas de baisse fiable à conseiller")
    r = lignes[0]
    ecart = r["achat"] - c["price_to"]
    action = "keep" if abs(ecart) < max(3, c["price_to"] * .05) else "raise" if ecart > 0 else "lower"
    return dict(reco, price=r["achat"], action=action, source=f"{r['nom']}, {r['ventes']} ventes, revente basse {r['prudent']:.0f} €", n=r["ventes"])


def performances(con, cfg):
    """Ventes rapides, prix et annonces des filtres sur les 14 derniers jours."""
    import filtres as F
    def calcul():
        fin = T.now()
        d14, d2 = T.iso(fin - timedelta(days=14)), T.iso(fin - timedelta(days=2))
        mesures = {r["tracker"]: r for r in con.execute("""SELECT tracker, count(*) AS vues,
              sum(first_seen<=?) AS mures, sum(status='sold') AS vendues,
              sum(first_seen<=? AND status='sold' AND julianday(sold_at)-julianday(first_seen)<=2) AS rapides,
              sum(live_seen=1) AS direct, max(live_at) AS dernier FROM items
              WHERE tracker NOT LIKE '\\_\\_%' ESCAPE '\\' AND first_seen>=? GROUP BY tracker""", (d2, d2, d14))}
        out = []
        for row in con.execute("SELECT * FROM trackers WHERE " + T.FILTER_SQL + " ORDER BY name COLLATE NOCASE"):
            m = mesures.get(row["name"])
            c = F.criteria_from_url(row["url"])
            reco = _plafond(con, cfg, c, F.recommend(con, cfg, row))
            mures, rapides = (m["mures"] or 0, m["rapides"] or 0) if m else (0, 0)
            out.append(dict(nom=row["name"], dossier=row["folder"] or "", actif=bool(row["active"]),
                            direct=bool(row["live"]), criteres=c, pastilles=[t for _, t in F.pills(con, c, F.meta_of(row))],
                            max=c["price_to"], vues=m["vues"] if m else 0, par_jour=(m["vues"] if m else 0) / 14,
                            vendues=(m["vendues"] or 0) if m else 0, mures=mures, rapides=rapides,
                            taux=rapides / mures if mures >= 20 else None, borne=P.wilson(rapides, mures) if mures else 0,
                            revente=reco["resale"]["median"], n_revente=reco["resale"]["n"], conseil=reco,
                            dernier=m["dernier"] if m else None))
        return out
    return _memo("filtres", con, 60, calcul)
