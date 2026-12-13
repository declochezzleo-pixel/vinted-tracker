"""
Modèles : regroupe les ventes d'une niche par modèle, à partir des mots du titre.

Pour chaque marque, on découpe le titre en mots, on retire la marque, la catégorie, les tailles, les
couleurs, les états et les mots vides, puis on prend les suites de 1 à 3 mots qui se suivent (n-grammes).
Un modèle est gardé s'il a au moins `min_ventes` ventes (3 par défaut). Quand un modèle plus précis
(« detroit jacket ») couvre presque toutes les ventes d'un modèle plus court (« detroit »), seul le plus
précis reste : on ne compte pas deux fois les mêmes ventes.
"""
import json
import re
import statistics
import unicodedata
from collections import defaultdict

STOP = set("""
a au aux avec ce ces dans de des du en et est la le les leur lui ma mais me mes mon ne ni nos notre ou par pas peu
plus pour qu que qui sa sans se ses son sur ta te tes ton tres trop un une vos votre tout tous toute toutes
the and for with of in on to by from new old very
taille size tailles sizes t eu fr uk us it homme femme femmes hommes enfant enfants fille garcon garcons filles bebe
unisexe unisex mixte adulte etat neuf neuve neufs etiquette etiquettes porte portee jamais tbe be bon bonne tres
excellent parfait parfaite occasion vintage authentique original originale authentic rare collector look style
ete hiver automne printemps saison lot pieces piece article pcs vendu vend vends cede
""".split())
SIZES = set("""
xxs xs s m l xl xxl xxxl 2xl 3xl 4xl 5xl xs/s s/m m/l l/xl one tu unique os
""".split())
COLORS = set("""
noir noire noirs noires blanc blanche blancs blanches gris grise bleu bleue bleus marine navy rouge rouges rose roses
vert verte verts kaki jaune orange violet violette beige camel marron brun brune creme ecru taupe bordeaux argent
dore doree multicolore black white grey gray blue red green pink yellow brown cream olive sable chocolat anthracite
""".split())
SIZE_RE = re.compile(r"^(?:\d+(?:[.,]\d+)?|[twl]\d+|\d+/\d+|\d+(?:ans|mois|cm|mm|m|ml|g|kg))$")


def fold(s):
    s = unicodedata.normalize("NFKD", str(s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def words(s):
    return re.findall(r"[a-z0-9][a-z0-9'/.-]*", fold(s))


def tokens(title, brand="", catalog=""):
    """Mots utiles d'un titre, en segments (un mot retiré coupe la suite : pas de n-gramme à cheval)."""
    banned = set(words(brand)) | set(words(catalog)) | STOP | SIZES | COLORS
    banned |= {w.rstrip("s") for w in words(catalog)} | {w + "s" for w in words(catalog)}
    segs, cur = [], []
    for w in words(title):
        w = w.strip("'./-")
        if not w or len(w) < 2 or w in banned or SIZE_RE.match(w):
            if cur:
                segs.append(cur)
            cur = []
            continue
        cur.append(w)
    if cur:
        segs.append(cur)
    return segs


def ngrams(segs, nmax=3):
    out = set()
    for seg in segs:
        for n in range(1, nmax + 1):
            for i in range(len(seg) - n + 1):
                out.add(" ".join(seg[i:i + n]))
    return out


def median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def models(rows, catalog_labels=None, min_ventes=3, cover=0.8):
    """Modèles par marque à partir des annonces vendues.
    rows : annonces (dicts ou sqlite Row) avec id, title, brand, catalog_id, price, status, photos, photo, sold_at.
    Renvoie une liste de {brand, name, sales, ids, prices, median, photos, catalog_id}."""
    catalog_labels = catalog_labels or {}
    by_brand = defaultdict(list)
    for r in rows:
        if r["status"] != "sold" or not r["brand"] or r["brand"] == "Sans marque":
            continue
        by_brand[fold(r["brand"]).strip()].append(r)
    out = []
    for _, rs in by_brand.items():
        brand = rs[0]["brand"]
        grams = defaultdict(set)
        for r in rs:
            cat = catalog_labels.get(str(r["catalog_id"]), "") if r["catalog_id"] else ""
            for g in ngrams(tokens(r["title"], brand, cat.split(" › ")[-1] if cat else "")):
                grams[g].add(r["id"])
        kept = {g: ids for g, ids in grams.items() if len(ids) >= min_ventes}
        # un n-gramme plus court presque entièrement couvert par un plus long disparaît
        final = {}
        for g, ids in sorted(kept.items(), key=lambda x: (-len(x[0].split()), -len(x[1]))):
            longer = [h for h in final if len(h.split()) > len(g.split()) and f" {g} " in f" {h} "]
            if any(len(final[h] & ids) >= cover * len(ids) for h in longer):
                continue
            final[g] = ids
        by_id = {r["id"]: r for r in rs}
        for g, ids in final.items():
            items = sorted((by_id[i] for i in ids), key=lambda r: r["sold_at"] or "", reverse=True)
            photos = []
            for r in items:
                try:
                    ph = (json.loads(r["photos"] or "[]") or [r["photo"]])[0]
                except (ValueError, TypeError):
                    ph = r["photo"]
                if ph:
                    photos.append({"url": ph, "price": r["price"], "link": r["url"]})
                if len(photos) == 3:
                    break
            cats = defaultdict(int)
            for r in items:
                cats[r["catalog_id"]] += 1
            prices = [r["price"] for r in items if r["price"] is not None]
            out.append({"brand": brand, "name": g, "sales": len(ids), "ids": sorted(ids), "prices": prices,
                        "median": median(prices), "photos": photos,
                        "catalog_id": max(cats, key=cats.get) if cats else None})
    out.sort(key=lambda m: (m["sales"], m["median"] or 0), reverse=True)
    return out
