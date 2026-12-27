"""Outils du Copilote. Le modèle choisit l'outil et ses paramètres, Python calcule et met en forme.

Chaque outil renvoie `texte` (chiffres vérifiés, lus par le modèle) et `blocs` (affichés tels quels à l'utilisateur).
Les outils de modification ne font que préparer une proposition : voir copilot_actions.
"""
from collections import defaultdict
from datetime import timedelta
import math
import re
from statistics import median
from urllib.parse import urlencode

import carnet
import copilot_actions as A
import copilot_donnees as D
import copilot_memoire as M
import pilotage
import tracker as T
from copilot import plain
from copilot_controls import ALIASES, VIEWS
from copilot_donnees import euro, mois_nom, nombre, pct

MARCHE = "Ventes détectées par ton tracker, prix affichés. Le prix réellement négocié reste inconnu."


class Cadre:
    """Ce qu'un tour de conversation met à disposition des outils."""

    def __init__(self, con, cfg, m, cid, page="/", article=None):
        self.con, self.cfg, self.m, self.cid, self.page, self.article = con, cfg, m, cid, page, article
        self.propositions = []


# ---------------------------------------------------------------- blocs d'affichage

def stats(*cases):
    return dict(type="stats", cases=[dict(zip(("libelle", "valeur", "detail", "ton"), c)) for c in cases])


def tableau(titre, colonnes, lignes):
    return dict(type="tableau", titre=titre, colonnes=colonnes, lignes=[[str(c) for c in l] for l in lignes])


def graphe(titre, points, unite="€"):
    return dict(type="barres", titre=titre, unite=unite, points=[dict(nom=n, valeur=round(v, 2), texte=t) for n, v, t in points])


def cartes(liste, titre=""):
    return dict(type="cartes", titre=titre, cartes=liste)


def note(texte):
    return dict(type="note", texte=texte)


def liens(*xs):
    """(libellé, chemin) ouvre une page ; (libellé, None, message) envoie une demande dans la conversation."""
    return dict(type="liens", liens=[dict(libelle=x[0], href=x[1]) if x[1] else dict(libelle=x[0], envoi=x[2]) for x in xs])


def res(texte, *blocs):
    return dict(texte=texte, blocs=[b for b in blocs if b])


def s(n, mot, pluriel=None):
    return f"{nombre(n)} {mot if abs(n) < 2 else pluriel or mot + 's'}"


# ---------------------------------------------------------------- carnet

def _periode(v, defaut="ce_mois"):
    p = D.periode(v or defaut)
    if not p:
        raise A.Refus(f"Période « {v} » non comprise. Exemples : ce_mois, mois_dernier, novembre, 30j, 2026-11-01/2026-11-15.")
    return p


def bilan(x, periode="ce_mois", comparer_a=None):
    today, items = D.aujourd_hui(), carnet.items(x.con)
    a, b, nom = _periode(periode)
    r = D.resultats(x.con, a, b, items)
    if not r["n"]:
        ventes = [i["sold_at"] for i in items if i["status"] == "vendu" and i["sold_at"]]
        mois = D.resultats(x.con, *_periode("ce_mois")[:2], items)
        suite = (f" Dernière vente enregistrée le {max(ventes)[8:10]}/{max(ventes)[5:7]}. Depuis le début du mois : {euro(mois['benefice'])} de bénéfice sur {s(mois['n'], 'vente')}. "
                 "Si une vente récente manque, elle n’est pas encore notée dans le carnet." if ventes and mois["n"] else "")
        return res(f"Aucune vente confirmée dans le carnet {nom} : bénéfice 0 €." + suite, liens(("Ouvrir le carnet", "/dashboard?tab=ventes")))
    lignes = [f"Bilan {nom} : {s(r['n'], 'vente confirmée', 'ventes confirmées')}, CA {euro(r['ca'])}, bénéfice {euro(r['benefice'])}, "
              f"bénéfice moyen par vente {euro(r['moyen'])}, panier moyen {euro(r['panier'])}, coût d’achat moyen {euro(r['achat'])}, "
              f"boosts {euro(r['boosts'])}, frais {euro(r['frais'])}, délai médian achat-vente {nombre(r['delai']) if r['delai'] is not None else 'inconnu'} jours."]
    if r["connus"] < r["n"]:
        lignes.append(f"Attention : coût d’achat manquant pour {r['n'] - r['connus']} vente(s), exclue(s) du bénéfice.")
    blocs = [stats(("Bénéfice", euro(r["benefice"]), f"{euro(r['moyen'])} par vente", "bon" if r["benefice"] > 0 else "alerte"),
                   ("Chiffre d’affaires", euro(r["ca"]), f"panier {euro(r['panier'])}"), ("Ventes", str(r["n"]), nom))]
    if comparer_a or (a and a == today.replace(day=1) and b == today):
        c, d, nom2 = _periode(comparer_a or "mois_dernier")
        if a and (c is None or c >= a):  # même période ou postérieure : prendre celle d'avant, de même durée
            d = a - timedelta(days=1)
            c = d.replace(day=1) if a.day == 1 and (b - a).days >= 27 else a - timedelta(days=(b - a).days + 1)
            nom2 = mois_nom(c.isoformat()[:7]) if c.day == 1 and a.day == 1 else "la période précédente"
        if a == today.replace(day=1) and b == today and c.day == 1 and (d - c).days > (b - a).days:
            entier = D.resultats(x.con, c, d, items)
            d = c + (b - a)
            nom2 = f"{mois_nom(c.isoformat()[:7]).split()[0]} du 1er au {d.day}"
            lignes.append(f"Mois en cours : la comparaison porte sur la même durée, {nom2}. Le mois entier de {mois_nom(c.isoformat()[:7])} avait fait {euro(entier['benefice'])} de bénéfice et {euro(entier['ca'])} de CA sur {entier['n']} ventes.")
        lignes += _ecart(x, r, D.resultats(x.con, c, d, items), nom, nom2, blocs)
    familles = defaultdict(list)
    for i in r["rows"]:
        if carnet.profit(i) is not None:
            familles[D.famille(i)].append(carnet.profit(i))
    tri = sorted(familles.items(), key=lambda f: -sum(f[1]))
    lignes.append("Par type : " + " ; ".join(f"{k} {s(len(v), 'vente')}, bénéfice {euro(sum(v))}" for k, v in tri[:6]) + ".")
    if a and (b - a).days > 45 or not a:
        mois = _mois(items)
        blocs.append(graphe("Bénéfice par mois", [(mois_nom(k).split()[0], g, euro(g)) for k, g, _ in mois]))
        lignes.append("Par mois : " + " ; ".join(f"{mois_nom(k)} {euro(g)} sur {n} ventes" for k, g, n in mois) + ".")
    else:
        blocs.append(graphe("Bénéfice par type de pièce", [(k, sum(v), euro(sum(v))) for k, v in tri[:6]]))
    blocs.append(note("Bénéfice = vente − achat − frais − boosts du carnet, avant impôt."))
    return res("\n".join(lignes), *blocs)


def _mois(items):
    par = defaultdict(lambda: [0, 0])
    for i in items:
        if i["status"] == "vendu" and i["sold_at"] and carnet.profit(i) is not None:
            par[i["sold_at"][:7]][0] += carnet.profit(i)
            par[i["sold_at"][:7]][1] += 1
    return [(k, round(g, 2), n) for k, (g, n) in sorted(par.items())][-12:]


def _ecart(x, r, p, nom, nom2, blocs):
    """Décomposition vérifiable d'un écart de bénéfice : effet du nombre de ventes, puis effet du gain par vente."""
    if not p["n"]:
        return [f"Aucune vente à comparer sur {nom2}."]
    d = round(r["benefice"] - p["benefice"], 2)
    volume = round((r["connus"] - p["connus"]) * p["moyen"], 2) if p["moyen"] is not None else 0
    marge = round(d - volume, 2)
    causes = sorted((("nombre de ventes", volume), ("bénéfice par vente", marge)), key=lambda c: c[1] if d < 0 else -c[1])
    blocs.append(tableau(f"Comparaison avec {nom2}", ["", nom2, nom, "Écart"], [
        ["Bénéfice", euro(p["benefice"]), euro(r["benefice"]), euro(d, True)],
        ["Ventes", p["n"], r["n"], f"{r['n'] - p['n']:+d}"],
        ["Bénéfice par vente", euro(p["moyen"]), euro(r["moyen"]), euro((r["moyen"] or 0) - (p["moyen"] or 0), True)],
        ["Prix de vente moyen", euro(p["panier"]), euro(r["panier"]), euro((r["panier"] or 0) - (p["panier"] or 0), True)],
        ["Coût d’achat moyen", euro(p["achat"]), euro(r["achat"]), euro((r["achat"] or 0) - (p["achat"] or 0), True)]]))
    out = [f"Comparaison avec {nom2} ({s(p['n'], 'vente')}, CA {euro(p['ca'])}, bénéfice {euro(p['benefice'])}, "
           f"{euro(p['moyen'])} par vente) : écart de bénéfice {euro(d, True)}.",
           f"Cause principale : {causes[0][0]}, effet total {euro(causes[0][1], True)}. Second effet : {causes[1][0]}, effet total {euro(causes[1][1], True)} sur la période.",
           f"Nombre de ventes : {p['n']} → {r['n']}. Bénéfice moyen par vente : {euro(p['moyen'])} → {euro(r['moyen'])}.",
           f"Prix de vente moyen {euro(p['panier'])} → {euro(r['panier'])} ; coût d’achat moyen {euro(p['achat'])} → {euro(r['achat'])}."]
    par = defaultdict(lambda: [0, 0, 0, 0])
    for k, rows in enumerate((p["rows"], r["rows"])):
        for i in rows:
            if carnet.profit(i) is not None:
                par[D.famille(i)][k] += carnet.profit(i)
                par[D.famille(i)][k + 2] += 1
    ecarts = sorted(par.items(), key=lambda f: (f[1][1] - f[1][0]) * (1 if d < 0 else -1))[:3]
    out.append("Types qui expliquent le plus l’écart : " + " ; ".join(
        f"{k} {euro(v[1] - v[0], True)} ({v[2]} → {v[3]} ventes)" for k, v in ecarts) + ".")
    return out


def classer_ventes(x, periode="tout", par="type", ordre="meilleurs"):
    a, b, nom = _periode(periode, "tout")
    rows = [i for i in D.ventes(x.con, a, b) if carnet.profit(i) is not None]
    if not rows:
        return res(f"Aucune vente avec coût connu {nom}.")
    pires = ordre in ("pires", "moins_bons")
    if par == "article":
        tri = sorted(rows, key=carnet.profit, reverse=not pires)[:8]
        lignes = [[i["name"], euro(i["buy_price"]), euro(i["sale_price"]), euro(carnet.profit(i), True), i["sold_at"]] for i in tri]
        return res(f"{'Pires' if pires else 'Meilleures'} ventes {nom} : " + " ; ".join(
            f"{l[0]} acheté {l[1]}, vendu {l[2]} le {l[4]}, bénéfice {l[3]}" for l in lignes) + ".",
            tableau(f"{'Moins bonnes' if pires else 'Meilleures'} ventes {nom}", ["Article", "Achat", "Vente", "Bénéfice", "Date"], lignes))
    groupes = defaultdict(list)
    lues = 0
    for i in rows:
        if par == "marque":
            cle, saisie = D.marque_de(x.con, i)
            lues += bool(cle and not saisie)
            cle = cle or "marque non renseignée"
        elif par == "mois":
            cle = i["sold_at"][:7]
        else:
            cle = D.famille(i)
        groupes[cle].append(i)
    lignes = []
    for k, v in groupes.items():
        g = [carnet.profit(i) for i in v]
        delais = [d for d in map(D.duree, v) if d is not None and d >= 0]
        lignes.append((k, len(v), sum(g), median(g), median(delais) if delais else None))
    lignes.sort(key=(lambda l: l[0]) if par == "mois" else (lambda l: l[2]), reverse=not pires and par != "mois")
    nommer = mois_nom if par == "mois" else str
    inconnues = next((l for l in lignes if l[0] == "marque non renseignée"), None)
    if inconnues:
        lignes.remove(inconnues)
    texte = f"Résultats {nom} par {par} : " + " ; ".join(
        f"{nommer(k)} : {s(n, 'vente')}, bénéfice total {euro(t)}, médian {euro(g)}" + (f", {nombre(d)} j pour vendre" if d is not None else "")
        for k, n, t, g, d in lignes[:9]) + "."
    if inconnues:
        texte += f" {inconnues[1]} autres ventes ({euro(inconnues[2])}) n’ont aucune marque identifiable : hors classement, ce n’est pas une catégorie à viser."
    if lues:
        texte += f" Marque lue dans le titre pour {lues} ventes, car le champ marque du carnet est vide."
    return res(texte, tableau(f"Résultats par {par} · {nom}", [par.capitalize(), "Ventes", "Bénéfice", "Médian", "Délai"],
                              [[nommer(k), n, euro(t), euro(g), f"{nombre(d)} j" if d is not None else "—"] for k, n, t, g, d in lignes[:9]]),
               note(f"Marque déduite du titre pour {lues} ventes." if lues else "Moins de 5 ventes : tendance à confirmer."))


def voir_stock(x, vue="resume"):
    st = D.stock(x.con)
    if not st:
        return res("Le stock est vide.", liens(("Ajouter un article", "/dashboard?tab=stock")))
    couts = [i["cout"] for i in st if i["cout"] is not None]
    pub = [i for i in st if i["status"] == "a_publier"]
    vieux = [i for i in st if (i["age"] or 0) >= 30]
    choix = pub if vue == "a_publier" else vieux if vue == "ancien" else [i for i in st if i["status"] == "en_ligne"] if vue == "en_ligne" else st
    hist = {h["type"]: h for h in D.historique(x.con)}
    potentiel = [hist[i["type"]]["gain"] for i in st if i["type"] in hist and hist[i["type"]]["n"] >= 5]
    texte = [f"Stock : {s(len(st), 'article')}, {euro(sum(couts))} immobilisés" + (f" ({len(st) - len(couts)} sans coût connu)" if len(couts) < len(st) else "") +
             f". À publier : {len(pub)} pour {euro(sum(i['cout'] or 0 for i in pub))}. En ligne : {len(st) - len(pub)}. En stock depuis 30 jours ou plus : {len(vieux)}."]
    if potentiel:
        texte.append(f"Bénéfice possible (pas un chiffre d’affaires) si {len(potentiel)} articles se vendent comme d’habitude : {euro(sum(potentiel))}, estimation d’après tes médianes par type.")
    texte.append("Articles : " + " ; ".join(f"{i['name']} ({i['type']}, {euro(i['cout'])}, {i['age']} j, {carnet.STATUSES[i['status']].lower()})" for i in choix[:12]))
    return res("\n".join(texte), stats(("Argent immobilisé", euro(sum(couts)), s(len(st), "article")), ("À publier", str(len(pub)), euro(sum(i["cout"] or 0 for i in pub)), "alerte" if pub else ""),
                                       ("30 jours et plus", str(len(vieux)), "à relancer")),
               tableau("Articles en stock", ["Article", "Type", "Coût", "Âge", "Statut"],
                       [[i["name"], i["type"], euro(i["cout"]), f"{i['age']} j", carnet.STATUSES[i["status"]]] for i in choix[:12]]),
               liens(("Ouvrir le stock", "/dashboard?tab=stock")))


def _prix_conseille(x, i):
    """Repères de prix pour un article en stock : marché observé de sa marque, puis ventes personnelles du même type."""
    lu = D.marque_de(x.con, i)
    marque, genre = (lu[0] if isinstance(lu, tuple) else lu), D.famille(i)
    reperes = []
    if marque:
        rows = sorted((r for r in _filtrer(x, marque=marque)[0] if r["type"].startswith(genre) or genre.startswith(r["type"])), key=lambda r: -r["ventes"])
        if rows:
            r = rows[0]
            reperes.append((r["prudent"], r["median"], f"{r['nom']} : {s(r['ventes'], 'vente')} détectées, prix affichés entre {euro(r['prudent'])} et {euro(r['median'])}, confiance {r['confiance']}"))
    h = next((h for h in D.historique(x.con) if h["type"] == genre and h["n"] >= 3), None)
    if h:
        reperes.append((h["prudent"], h["vente"], f"tes {s(h['n'], 'vente')} de type {genre} : entre {euro(h['prudent'])} et {euro(h['vente'])}"))
    if not reperes:
        return " Aucun repère de prix fiable pour cet article : pas assez de ventes comparables."
    bas, haut, _ = reperes[0]
    cout = None if i["buy_unknown"] else i["buy_price"]
    t = " Repères pour son prix de vente : " + " ; ".join(r[2] for r in reperes) + f". Fourchette conseillée : {euro(bas)} pour partir vite, {euro(haut)} pour attendre."
    if cout is not None:
        t += f" Coût d’achat {euro(cout)} : bénéfice estimé de {euro(bas - cout, True)} à {euro(haut - cout, True)}." + (" Descendre au bas de la fourchette ferait perdre de l’argent." if bas < cout else "")
    return t + " Le prix actuellement affiché sur Vinted n’est pas dans le carnet."


def chercher_article(x, texte):
    mots = [w for w in plain(texte).split() if len(w) > 2]
    trouves = [i for i in carnet.items(x.con) if mots and all(w in plain(i["name"] + " " + (i.get("brand") or "") + " " + D.famille(i)) for w in mots)]
    if not trouves:
        return res(f"Aucun article « {texte} » dans le carnet.")
    def ligne(i):
        g = carnet.profit(i) if i["status"] == "vendu" else None
        return [i["name"], euro(i["buy_price"]) if not i["buy_unknown"] else "inconnu", carnet.STATUSES[i["status"]],
                euro(i["sale_price"]) if i["sale_price"] is not None else "—", euro(g, True) if g is not None else "—"]
    return res(f"{s(len(trouves), 'article trouvé', 'articles trouvés')} : " + " ; ".join(
        f"{l[0]} (achat {l[1]} le {i['added_at']}, {l[2].lower()}, vente {l[3]}" + (f" le {i['sold_at']}" if i["sold_at"] else "") + f", bénéfice {l[4]}, id {i['id']})"
        for i in trouves[:8] for l in [ligne(i)]) + (_prix_conseille(x, trouves[0]) if len(trouves) == 1 and trouves[0]["status"] != "vendu" else ""), tableau("Dans ton carnet", ["Article", "Achat", "Statut", "Vente", "Bénéfice"], [ligne(i) for i in trouves[:8]]))


def virements(x):
    r = pilotage.reconcile(x.con)
    att = [t for t in carnet.transfers(x.con) if not t["received_at"]]
    if not att:
        return res(f"Aucun virement en attente. Déjà reçu : {euro(r['received'] / 100)}.")
    return res(f"Virements en attente : {len(att)} pour {euro(r['waiting'] / 100)}. Déjà reçus : {euro(r['received'] / 100)}. Détail : " +
               " ; ".join(f"{euro(t['amount'])} du {t['date']}" for t in att[:12]) + ".",
               stats(("En attente", euro(r["waiting"] / 100), s(len(att), "virement")), ("Reçus", euro(r["received"] / 100), "depuis le début")),
               tableau("Virements en attente", ["Date", "Montant"], [[t["date"], euro(t["amount"])] for t in att[:12]]),
               liens(("Ouvrir les virements", "/dashboard?tab=virements")))


# ---------------------------------------------------------------- marché

def _sens(recent, avant):
    """Dire le sens de l'évolution : le petit modèle inverse parfois « 66 contre 139 »."""
    if recent + avant < 10 or not avant:
        return "trop peu de ventes pour parler de tendance"
    v = (recent - avant) / avant
    return "stable" if abs(v) < .1 else f"{'EN HAUSSE' if v > 0 else 'EN BAISSE'} de {pct(abs(v))}, la collecte a pu varier aussi"


def _filtrer(x, marque=None, type=None, public=None, saison=None, prix_achat_max=None, notoriete=None, nouvelles=False):
    rows = [r for r in D.marche(x.con, x.cfg)]
    ecartees = sum(r["suspecte"] for r in rows)
    rows = [r for r in rows if not r["suspecte"]]
    if marque:
        m = A.trouver_marque(x.con, marque)
        cle = plain(m[1] if m else marque)
        rows = [r for r in rows if plain(r["marque"]) == cle or cle in plain(r["marque"]).split() or plain(r["marque"]).startswith(cle)]
    if type:
        kind = A.type_piece(type) or plain(type)
        rows = [r for r in rows if r["type"] == kind or (kind in ("veste", "manteau", "pantalon", "jean", "pull", "sac") and r["type"].startswith(kind))
                or (kind == "blouson aviateur" and "lainée" in r["type"])]
    sexe = A.public(public)
    if sexe:
        rows = [r for r in rows if r["public"] in (sexe, "")]
    if saison:
        q = plain(saison)
        cle = next((k for k in D.SAISONS if k in q), None) or {"noel": "hiver", "froid": "hiver", "chaud": "ete", "rentree": "automne"}.get(q)
        if cle:
            rows = [r for r in rows if r["type"] in D.SAISONS[cle]]
    if prix_achat_max:
        plafond = A.montant(prix_achat_max, "Le budget par article")
        rows = [r for r in rows if (r["achat"] or r["prudent"]) <= plafond]
    n = plain(notoriete or "")
    if n in ("confidentielle", "inconnue", "peu connue", "niche"):
        rows = [r for r in rows if r["notoriete"] == "confidentielle"]
    elif n in ("connue", "connues", "grand public"):
        rows = [r for r in rows if r["notoriete"] in ("connue", "grand public")]
    elif n == "luxe":
        rows = [r for r in rows if plain(r["marque"]) in D.LUXE]
    if nouvelles:
        rows = [r for r in rows if not r["suivie"]]
    return rows, ecartees


def dire(r):
    t = (f"{r['nom']} : {r['ventes']} ventes détectées en 30 j chez {s(r['vendeurs'], 'vendeur')}, prix affiché médian {euro(r['median'])} "
         f"(bas de fourchette {euro(r['prudent'])})")
    if r["achat"]:
        t += f", achat conseillé ≤ {euro(r['achat'])}, marge prudente estimée {euro(r['marge'])}"
    else:
        t += ", AUCUN prix d’achat conseillé (échantillon trop petit ou prix trop dispersés)"
    if r["taux"] is not None:
        t += f", {pct(r['taux'])} des {r['taux_n']} annonces de la marque vendues en 7 j ou moins"
    return t + f", {r['notoriete']}, confiance {r['confiance']}" + (", déjà dans tes filtres" if r["suivie"] else "")


def carte(r):
    prix = f" à {r['achat']} € maximum" if r["achat"] else ""
    actions = [dict(libelle="Créer un filtre", envoi=f"Crée un filtre {r['marque']} {r['type']} {r['public']}".strip() + prix)] if not r["suivie"] else []
    actions.append(dict(libelle="Voir les ventes", href="/opportunities/sellers?" + urlencode(dict(vue="pieces", marque=r["marque"]))))
    return dict(titre=r["marque"], sous=" · ".join(v for v in (r["type"], r["modele"], r["public"]) if v), etiquette="Confiance " + r["confiance"],
                ton={"élevée": "bon", "moyenne": "moyen"}.get(r["confiance"], "alerte"),
                mesures=[["Achat conseillé", f"≤ {euro(r['achat'])}" if r["achat"] else "à étudier"], ["Prix médian", euro(r["median"])],
                         ["Marge prudente", euro(r["marge"]) if r["marge"] is not None else "—"], ["Ventes 30 j", f"{r['ventes']} · {r['vendeurs']} vend."]],
                actions=actions)


def explorer_marche(x, marque=None, type=None, public=None, saison=None, prix_achat_max=None, notoriete=None, nouvelles=False, tri="score", limite=5):
    rows, ecartees = _filtrer(x, marque, type, public, saison, prix_achat_max, notoriete, nouvelles)
    total = len(rows)
    if not rows:
        return res("Aucune pièce de tes données ne correspond à ces critères. " + ("Élargis le type, le public ou le budget." if type or public or prix_achat_max else
                   f"« {marque} » n’a pas au moins deux ventes détectées sur 30 jours." if marque else "Collecte insuffisante."), note(MARCHE))
    cles = {"marge": lambda r: r["marge"] or -1, "ventes": lambda r: r["ventes"], "vitesse": lambda r: (r["taux"] or 0, r["recentes"]), "prix": lambda r: -r["median"]}
    rows.sort(key=cles.get(tri, lambda r: r["score"]), reverse=True)
    if tri != "prix":
        # Une piste sans prix d'achat fiable, ou qui rapporte à peine quelques euros, passe après.
        rows.sort(key=lambda r: 2 if not r["achat"] else (r["marge"] or 0) < 10)
    if not marque:
        vues, uniques = set(), []
        for r in rows:
            if r["cle"] not in vues:
                vues.add(r["cle"])
                uniques.append(r)
        rows = uniques
    rows = rows[:max(1, min(int(limite or 5), 8))]
    faible = all(r["confiance"] == "faible" for r in rows)
    maigre = all(r["achat"] and (r["marge"] or 0) < 10 for r in rows)
    texte = f"{total} pièces correspondent (marque × type × public), {len(rows)} retenues, triées par {tri} :\n" + "\n".join(f"{i}. {dire(r)}" for i, r in enumerate(rows, 1))
    if notoriete == "luxe":
        texte += "\nLuxe : contrefaçons fréquentes, demander preuve d’achat et photos des étiquettes avant tout achat."
    elif notoriete:
        texte += "\n« Confidentielle » est déduite du nombre d’annonces mesuré, pas d’une notoriété vérifiée."
    if maigre:
        texte += "\nToutes ces pistes rapportent moins de 10 € par pièce : dis-le franchement, ce n’est intéressant qu’en lot ou à prix cassé."
    if faible:
        texte += "\nToutes ces pistes ont une confiance faible : à présenter comme pistes à étudier, pas comme valeurs sûres."
    return res(texte, cartes([carte(r) for r in rows]), note(MARCHE + (f" {ecartees} pistes douteuses écartées (collaborations, contrefaçons fréquentes)." if ecartees else "")))


def analyser_marques(x, marques, type=None, public=None):
    marques = A._liste(marques)[:4]
    if not marques:
        raise A.Refus("Quelle marque ?")
    textes, lignes, blocs, taux = [], [], [], D.taux_marques(x.con)
    vendues = [i for i in carnet.items(x.con) if i["status"] == "vendu" and carnet.profit(i) is not None]
    perfs = D.performances(x.con, x.cfg)
    for demande in marques:
        m = A.trouver_marque(x.con, demande)
        nom = m[1] if m else demande
        rows, _ = _filtrer(x, nom, type, public)
        rows = [r for r in rows if plain(r["marque"]) == plain(nom)] or rows
        rows.sort(key=lambda r: -r["ventes"])
        cle = rows[0]["cle"] if rows else plain(nom)
        t = taux.get(cle)
        tranche = x.con.execute("SELECT supply,first_seen FROM pep_brands WHERE key=?", (cle,)).fetchone() if x.con.execute("SELECT 1 FROM sqlite_master WHERE name='pep_brands'").fetchone() else None
        miennes = [i for i in vendues if plain(nom) in plain(i["name"] + " " + (i.get("brand") or ""))]
        suivis = [p["nom"] for p in perfs if m and m[0] in p["criteres"]["brand"]]
        n = sum(r["ventes"] for r in rows)
        bout = [f"{nom}" + (f" (compris depuis « {demande} »)" if m and m[2] else "") + (f" : {n} ventes détectées sur 30 jours, réparties sur {len(rows)} types suivis." if rows else " : moins de deux ventes détectées sur 30 jours par type de pièce, aucune conclusion de prix possible.")]
        bout += [f"- {dire(r)}" for r in rows[:4]]
        if t and t["connues"]:
            bout.append(f"Taux de vente en 7 j : {pct(t['vendues'] / t['connues'])} au minimum, soit {t['vendues']} sur {t['connues']} annonces suivies." + (" Échantillon trop petit." if t["connues"] < 25 else ""))
        if tranche and tranche["supply"]:
            bout.append(f"Concurrence : environ {nombre(tranche['supply'])} annonces en vente sur Vinted au dernier relevé.")
        bout.append(f"Ton historique : {s(len(miennes), 'vente')}, bénéfice {euro(sum(carnet.profit(i) for i in miennes))}." if miennes else "Ton historique : aucune vente de cette marque dans ton carnet.")
        bout.append(("Filtres existants : " + ", ".join(suivis[:4]) + ".") if suivis else "Aucun filtre dédié.")
        textes.append("\n".join(bout))
        best = max(rows, key=lambda r: r["score"], default=None)
        lignes.append([nom, n or "< 2", euro(best["median"]) if best else "—", f"≤ {euro(best['achat'])}" if best and best["achat"] else "—",
                       euro(best["marge"]) if best and best["marge"] is not None else "—", pct(t["vendues"] / t["connues"]) if t and t["connues"] >= 25 else "—",
                       best["confiance"] if best else "insuffisante"])
        if len(marques) == 1 and rows:
            blocs.append(cartes([carte(r) for r in rows[:4]]))
    if len(marques) > 1:
        blocs.append(tableau("Comparaison", ["Marque", "Ventes 30 j", "Prix médian", "Achat conseillé", "Marge prudente", "Vendues en 7 j", "Confiance"], lignes))
    return res("\n\n".join(textes), *blocs, note(MARCHE))


def explorer_categories(x, tri="vitesse", type=None):
    rows = [r for r in D.categories(x.con, x.cfg) if r["sample"]]
    if type:
        kind = A.type_piece(type) or plain(type)
        rows = [r for r in rows if r["kind"].startswith(kind)] or rows
    if tri == "prix":
        rows.sort(key=lambda r: -(r["price"] or 0))
    elif tri == "ventes":
        rows.sort(key=lambda r: -r["sales"])
    rows = rows[:8]
    demande = ""
    if type:
        m = [r for r in D.marche(x.con, x.cfg) if r["type"].startswith(kind) and not r["suspecte"]]
        if m:
            rec, av = sum(r["recentes"] for r in m), sum(r["avant"] for r in m)
            demande = (f"Demande pour {kind} sur 30 jours : {sum(r['ventes'] for r in m)} ventes détectées sur {len({r['marque'] for r in m})} marques, "
                       f"{rec} sur les 7 derniers jours contre {av} les 7 jours d’avant ({_sens(rec, av)}). Marques les plus vendues : "
                       + ", ".join(f"{r['nom']} ({r['ventes']} ventes, médiane {euro(r['median'])})" for r in sorted(m, key=lambda r: -r["ventes"])[:4])
                       + ". C’est ce chiffre qui compte pour juger si le type marche. ")
    if not rows and demande:
        return res(demande, liens(("Ouvrir Marques", "/opportunities/marques")))
    if not rows:
        return res("Pas encore assez d’annonces suivies par catégorie.", liens(("Ouvrir Catégories", "/opportunities/categories")))
    return res(demande + "Vitesse par type, sur un échantillon d’annonces suivies 48 h : " + " ; ".join(
        f"{r['kind']} {pct(r['rate']) if r['rate'] is not None else 'échantillon trop petit, taux inconnu'} : {r['sold48']} vendues en 48 h sur {r['sample']}, revente médiane {euro(r['price'])}" for r in rows) + ". Ces prix sont des prix de vente affichés, jamais des prix d’achat à conseiller. Échantillon du tracker, pas tout Vinted.",
        tableau("Types qui partent le plus vite", ["Type", "Vendues en 48 h", "Échantillon", "Prix médian", "Marques vues"],
                [[r["kind"], pct(r["rate"]), r["sample"], euro(r["price"]), ", ".join(b for b, _ in r["brands"][:3])] for r in rows]),
        note("Taux mesuré sur un échantillon d’annonces suivies pendant 48 h, pas sur tout Vinted."), liens(("Ouvrir Catégories", "/opportunities/categories")))


def tendances(x):
    rows = D.tendances(x.con)
    if not rows:
        return res("Aucune marque n’a assez de ventes récentes pour mesurer une tendance.")
    hausse = [r for r in rows if r["recent"] > r["avant"]]
    choix = (hausse or rows)[:7]
    return res(("Marques en hausse" if hausse else "Aucune hausse nette. Marques les plus vendues") + " (ventes détectées, 7 derniers jours contre 7 précédents) : " + " ; ".join(
        f"{r['marque']} {r['recent']} contre {r['avant']}, {s(r['vendeurs'], 'vendeur')}, prix médian {euro(r['prix'])}" for r in choix) + ". Une hausse peut aussi venir d’un nouveau filtre ou d’une collecte plus large.",
        tableau("7 derniers jours contre 7 précédents", ["Marque", "7 jours", "Avant", "Vendeurs", "Prix médian"],
                [[r["marque"], r["recent"], r["avant"], r["vendeurs"], euro(r["prix"])] for r in choix]),
        note("Variation des ventes détectées par ton tracker. Un nouveau filtre peut aussi créer une hausse."))


def vendeurs(x, marque=None, type=None, nom=None):
    import marche as K
    import vendeurs as V
    if nom:
        r = x.con.execute("SELECT id FROM mk_sellers WHERE login=? COLLATE NOCASE", (nom.lstrip("@"),)).fetchone() or \
            x.con.execute("SELECT seller_id FROM items WHERE seller_login=? COLLATE NOCASE LIMIT 1", (nom.lstrip("@"),)).fetchone()
        if not r:
            return res(f"Le vendeur « {nom} » n’est pas dans tes données. Un lien de profil Vinted permet de le suivre.")
        p = V.profile(x.con, r[0])
        c = p["cur"]
        lies = liens(("Ouvrir la fiche", f"/opportunities/sellers/{p['id']}"), *([] if p["trace"] else [("Suivre ce vendeur", None, f"Suis le vendeur {p['login']}")]))
        mesure = next((v for v in K.seller_ranking(x.con, x.cfg, limit=100000)[0] if plain(v["login"] or "") == plain(p["login"] or "")), None)
        if mesure and c["sales"] < 5:
            return res(f"{p['login']} ≈ {nombre(mesure['rate'])} ventes par jour d’après son compteur public (mesuré sur {nombre(mesure['rate_days'])} j), prix habituel {euro(mesure['price'])}. "
                       f"Il vend surtout : {', '.join(mesure['kinds'][:5])}. Marques : {', '.join(mesure['brands'][:6])}. Le détail de ses ventes n’est pas collecté, le suivre permet de le mesurer. " + ("Déjà suivi." if p["trace"] else "Pas encore suivi."),
                       stats(("Rythme estimé", "≈ " + nombre(mesure["rate"]), "ventes par jour"), ("Prix habituel", euro(mesure["price"]))),
                       tableau("Ce qu’il vend", ["Types", "Marques"], [[", ".join(mesure["kinds"][:5]), ", ".join(mesure["brands"][:6])]]), lies)
        return res(f"{p['login']} : {c['sales']} ventes détectées par ton tracker sur 30 jours, panier affiché {euro(c['basket'])}. Marques : " +
                   ", ".join(f"{b['name']} ({b['sales']})" for b in p["top_brands"][:5]) + ". Types : " + ", ".join(f"{k['name']} ({k['sales']})" for k in p["top_cats"][:4]) +
                   ". Ce sont les ventes vues par tes collectes, pas toutes ses ventes. " + ("Déjà suivi." if p["trace"] else "Pas encore suivi."),
                   stats(("Ventes détectées", str(c["sales"]), "30 jours"), ("Panier affiché", euro(c["basket"]))),
                   lies)
    kind = A.type_piece(type) or "" if type else ""
    m = A.trouver_marque(x.con, marque) if marque else None
    rows, total = K.seller_ranking(x.con, x.cfg, kind=kind, brand=m[1] if m else marque or "", limit=6)
    if not rows:
        return res("Aucun vendeur mesuré ne correspond.", liens(("Ouvrir Top vendeurs", "/opportunities/sellers")))
    return res(f"{total} vendeurs mesurés. Les plus actifs : " + " ; ".join(
        f"{r['login']} ≈ {nombre(r['rate'])} ventes par jour (mesuré sur {nombre(r['rate_days'])} j), prix habituel {euro(r['price'])}, surtout {', '.join(r['kinds'][:2])} et {', '.join(r['brands'][:3])}" for r in rows) + ".",
        tableau("Vendeurs les plus actifs", ["Vendeur", "Ventes par jour", "Prix habituel", "Types", "Marques"],
                [[r["login"], "≈ " + nombre(r["rate"]), euro(r["price"]), ", ".join(r["kinds"][:2]), ", ".join(r["brands"][:3])] for r in rows]),
        note("Rythme calculé entre deux relevés du compteur public de chaque vendeur."), liens(("Ouvrir Top vendeurs", "/opportunities/sellers")))


# ---------------------------------------------------------------- décisions

def _disponibles(x, r):
    """Annonces de la marque et du type vues sous le plafond conseillé pendant 30 jours : le prix est-il trouvable ?"""
    import live
    depuis = T.iso(T.now() - timedelta(days=30))
    vues = set()
    for i in x.con.execute("SELECT id,title,brand,catalog_id FROM items WHERE brand=? COLLATE NOCASE AND first_seen>=? AND price BETWEEN 1 AND ? LIMIT 3000",
                           (r["marque"], depuis, r["achat"])):
        if live.product(i["title"] or "", i["brand"] or "") == r["type"]:
            vues.add(i["id"])
    return len(vues)


def repartir_budget(x, budget, type=None, public=None, prix_achat_max=None):
    total = A.montant(budget, "Le budget")
    if not total:
        raise A.Refus("Quel budget total ?")
    if total < 15:
        raise A.Refus("Sous 15 € de budget total, une seule petite pièce est possible : aucune répartition utile.")
    reserve = round(total * .1)
    reste = total - reserve
    kind = A.type_piece(type) if type else None
    plafond = A.montant(prix_achat_max, "Le prix maximum") if prix_achat_max else None
    lignes = []
    for h in D.historique(x.con, jours=120):
        if h["n"] < 5 or h["type"] == "autre" or h["achat"] < 5 or h["gain"] <= 0 or (kind and kind not in h["type"] and h["type"] not in kind) or (plafond and h["achat"] > plafond):
            continue
        lignes.append(dict(nom=h["type"].capitalize(), source="ton carnet", cout=math.ceil(h["achat"]), gain=h["gain"], bas=min(h["gain"], h["prudent"] - h["achat"]),
                           preuve=f"{h['n']} ventes réelles, {nombre(h['delai']) if h['delai'] is not None else '?'} j pour vendre", force=h["gain"] * min(1, h["n"] / 10) / max(3, h["delai"] or 10), r=None))
    lignes.sort(key=lambda l: -l["force"])
    choix, depense = [], 0
    def prendre(l, part):
        nonlocal depense
        n = int(min(part, reste - depense) // l["cout"])
        if n >= 1:
            choix.append(dict(l, n=n))
            depense += n * l["cout"]
    miennes = [l for l in lignes if l["cout"] <= reste][:2]
    for l in miennes:
        prendre(l, max(l["cout"], reste * (.35 if len(miennes) > 1 else .45)))
    rows, _ = _filtrer(x, type=type, public=public, prix_achat_max=plafond, nouvelles=False)
    vues = set()
    for r in rows:
        if len(choix) >= 5 or depense >= reste * .97:
            break
        if not r["achat"] or r["confiance"] == "faible" or r["cle"] in vues or r["marge"] < 10 or r["cout"] > reste - depense:
            continue
        dispo = _disponibles(x, r)
        if dispo < 3:
            continue
        vues.add(r["cle"])
        prendre(dict(nom=r["nom"], source="marché observé", cout=math.ceil(r["cout"]), gain=r["marge"], bas=r["marge"], r=r,
                     preuve=f"{r['ventes']} ventes détectées chez {s(r['vendeurs'], 'vendeur')}, {dispo} annonces vues sous {euro(r['achat'])} en 30 j"), max(r["cout"], reste * .22))
    if not choix:
        bons = [] if type else _affaires(x, total)[:3]
        if bons:
            return res(f"{euro(total)} ne suffisent pas pour répartir sur plusieurs lignes solides. Annonces du flux qui entrent dans ce budget : " + " ; ".join(_dire_annonce(l) for l in bons) + ". Une seule pièce à la fois, à vérifier avant d’acheter.",
                       liens(*[(l["titre"][:40], l["url"] or "/feed") for l in bons], ("Voir le flux", "/feed")))
        return res(f"Avec {euro(total)}, aucune ligne n’a assez de preuves pour être recommandée avec ces critères.")
    bas, haut = sum(l["n"] * l["bas"] for l in choix), sum(l["n"] * l["gain"] for l in choix)
    st = D.stock(x.con)
    pub = [i for i in st if i["status"] == "a_publier"]
    texte = [f"Répartition de {euro(total)} au total ({euro(depense)} d’achats, {euro(total - depense)} gardés en réserve pour frais, boosts et imprévus) :"]
    texte += [f"- {l['nom']} : {s(l['n'], 'pièce')} à {euro(l['cout'])} maximum tout compris = {euro(l['n'] * l['cout'])} ; bénéfice estimé {euro(l['gain'])} par pièce ; preuve : {l['preuve']} ({l['source']})" for l in choix]
    texte.append(f"Bénéfice total estimé si tout se vend : entre {euro(max(0, bas))} et {euro(haut)}. Estimation, pas une garantie.")
    if len(pub) >= 5:
        texte.append(f"À dire en premier : {len(pub)} articles déjà payés ({euro(sum(i['cout'] or 0 for i in pub))}) attendent d’être publiés. Les publier rapporte sans dépenser.")
    nouv = [l["r"] for l in choix if l["r"] and not l["r"]["suivie"]]
    return res("\n".join(texte), stats(("Achats", euro(depense), s(sum(l["n"] for l in choix), "pièce")), ("Réserve", euro(total - depense), "frais et imprévus"),
                                       ("Bénéfice estimé", f"{euro(max(0, bas))} à {euro(haut)}", "si tout se vend", "bon")),
               tableau("Plan d’achat", ["Pièce", "Quantité", "Coût max", "Total", "Gain estimé", "Preuve"],
                       [[l["nom"], l["n"], euro(l["cout"]), euro(l["n"] * l["cout"]), euro(l["gain"]) + " / pièce", l["preuve"]] for l in choix]),
               note("Lignes « ton carnet » : ventes réelles. Lignes « marché » : prix affichés, marge prudente après achat et frais configurés."),
               liens(*[(f"Filtre {r['marque']}", None, f"Crée un filtre {r['marque']} {r['type']} {r['public']} à {r['achat']} € maximum") for r in nouv[:3]]) if nouv else None)


def plan_objectif(x, benefice, periode="30j"):
    but = A.montant(benefice, "L’objectif")
    if not but:
        raise A.Refus("Quel bénéfice viser ?")
    today = D.aujourd_hui()
    q = plain(str(periode or "").replace("_", " "))
    if "mois prochain" in q:
        a = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        b = (a.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        nom, jours = mois_nom(a.isoformat()[:7]), (b - a).days + 1
        deja = 0
    elif q in ("ce mois", "ce mois ci", "mois", "mois en cours"):
        fin = (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        nom, jours = "ce mois-ci", (fin - today).days + 1
        deja = D.resultats(x.con, today.replace(day=1), today)["benefice"]
    else:
        m = re.search(r"(\d+) ?(j|jour|semaine|mois)?", q)
        n = int(m[1]) if m else 1
        jours = n * {"j": 1, "jour": 1, "semaine": 7, "mois": 30}.get(m[2] if m else "", 1) if m else 7 if "semaine" in q else 30
        nom, deja = f"{jours} jours", 0
    reste = max(0, but - deja)
    items = carnet.items(x.con)
    r60 = D.resultats(x.con, today - timedelta(days=59), today, items)
    if not r60["connus"] or r60["moyen"] <= 0:
        return res("Pas assez de ventes avec coût connu sur 60 jours pour construire un plan chiffré.")
    ventes = math.ceil(reste / r60["moyen"])
    rythme, voulu = r60["n"] / 60, ventes / max(1, jours)
    ratio = voulu / rythme
    complets = [m for m in _mois(items) if m[0] < today.isoformat()[:7]]
    meilleur = max(complets, key=lambda m: m[1], default=None)
    verdict = "déjà atteint" if not reste else "réaliste" if ratio <= 1.05 else "ambitieux mais atteignable" if ratio <= 1.5 else "très ambitieux" if ratio <= 2.2 else "peu réaliste au rythme actuel"
    st = D.stock(x.con, items)
    manque = max(0, ventes - len(st))
    capital = manque * (r60["achat"] or 0)
    projection = r60["benefice"] / 60 * jours
    hist = [h for h in D.historique(x.con, items) if h["n"] >= 5 and h["achat"] >= 5]
    top = max(hist, key=lambda h: h["gain"], default=None)
    texte = [f"Objectif {euro(but)} de bénéfice sur {nom} ({jours} jours)." + (f" Déjà réalisé ce mois-ci : {euro(deja)}, reste {euro(reste)}." if deja else ""),
             f"Verdict : {verdict}. À ton rythme des 60 derniers jours, tu ferais environ {euro(projection)} sur cette durée.",
             f"Calcul : {euro(reste)} ÷ {euro(r60['moyen'])} de bénéfice moyen = {ventes} ventes, soit {nombre(voulu * 7)} par semaine contre {nombre(rythme * 7)} aujourd’hui.",
             f"Stock disponible : {len(st)} articles. Il faudrait encore acheter environ {manque} pièces, soit {euro(capital)} au coût moyen de {euro(r60['achat'])}. Ce capital peut tourner, délai de vente médian {nombre(r60['delai'] or 0)} jours."]
    if meilleur:
        texte.append(f"Ton meilleur mois complet : {euro(meilleur[1])} en {mois_nom(meilleur[0])} avec {meilleur[2]} ventes.")
    if top:
        texte.append(f"Levier : le type « {top['type']} » te rapporte {euro(top['gain'])} en médiane ({top['n']} ventes). Avec uniquement ce type, il faudrait {math.ceil(reste / top['gain'])} ventes.")
    pub = sum(i["status"] == "a_publier" for i in st)
    if pub:
        texte.append(f"Première action : publier les {pub} articles déjà en stock.")
    if ratio > 1.5:
        texte.append(f"Palier plus réaliste : {euro(round(projection * 1.3, -1))}, soit 30 % au-dessus de ton rythme.")
    return res("\n".join(texte), stats(("Ventes nécessaires", str(ventes), f"{nombre(voulu * 7)} par semaine"), ("Rythme actuel", f"{nombre(rythme * 7)} par semaine", f"≈ {euro(projection)} sur la durée"),
                                       ("Achats à financer", euro(capital), s(manque, "pièce")), ("Verdict", verdict.capitalize(), "", "alerte" if ratio > 1.5 else "bon")),
               graphe("Bénéfice par mois et objectif", [(mois_nom(k).split()[0], g, euro(g)) for k, g, _ in _mois(items)[-5:]] + [("objectif", but, euro(but))]),
               note(f"Projection d’après {r60['n']} ventes sur 60 jours. Estimation, pas une garantie."),
               liens(("Répartir un budget", None, f"Comment répartir {max(50, round(min(capital, 500) / 50) * 50)} € d’achats pour cet objectif ?")))


def priorites(x):
    today, items = D.aujourd_hui(), carnet.items(x.con)
    st = D.stock(x.con, items)
    pub = [i for i in st if i["status"] == "a_publier"]
    vieux = [i for i in st if i["status"] == "en_ligne" and (i["age"] or 0) >= 30]
    hist = {h["type"]: h for h in D.historique(x.con, items)}
    taches = []
    if pub:
        def attendu(i):
            h = hist.get(i["type"])
            return h["gain"] if h and h["n"] >= 5 else 0
        pub.sort(key=lambda i: -attendu(i))
        gain = sum(map(attendu, pub))
        taches.append((f"Publier {s(len(pub), 'article')} déjà payé" + ("s" if len(pub) > 1 else ""), f"{euro(sum(i['cout'] or 0 for i in pub))} immobilisés" + (f", environ {euro(gain)} de bénéfice possible d’après tes médianes" if gain else "") +
                       ". Commence par : " + ", ".join(i["name"] for i in pub[:3]), "/dashboard?tab=stock&statut=a_publier", "Voir le stock"))
    att = [t for t in carnet.transfers(x.con) if not t["received_at"]]
    if att:
        taches.append((f"Pointer {s(len(att), 'virement')}", f"{euro(sum(t['amount'] for t in att))} notés en attente, le plus ancien du {min(t['date'] for t in att)}", "/dashboard?tab=virements", "Voir les virements"))
    if vieux:
        taches.append((f"Relancer {s(len(vieux), 'annonce')} de 30 jours ou plus", ", ".join(f"{i['name']} ({i['age']} j)" for i in vieux[:3]), "/dashboard?tab=stock&vue=ancien", "Voir"))
    bons = _affaires(x, None)[:2]
    for l in bons:
        taches.append(("Regarder une annonce du flux", _dire_annonce(l), l["url"] or "/feed", "Ouvrir l’annonce"))
    perfs = D.performances(x.con, x.cfg)
    ajuster = [p for p in perfs if p["actif"] and p["conseil"].get("ok") and p["conseil"].get("action") in ("raise", "lower", "set")]
    if ajuster:
        p = ajuster[0]
        taches.append((f"Ajuster {s(len(ajuster), 'filtre')}", f"{p['nom']} : maximum {euro(p['max']) if p['max'] else 'absent'}, conseillé {euro(p['conseil'].get('price'))} d’après {p['conseil'].get('n') or p['n_revente']} ventes", "/filters", "Voir les filtres"))
    piste = next((r for r in D.marche(x.con, x.cfg) if not r["suivie"] and not r["suspecte"] and r["achat"] and r["confiance"] != "faible"), None)
    if piste:
        taches.append(("Tester une nouvelle pièce", dire(piste), None, f"Crée un filtre {piste['marque']} {piste['type']} {piste['public']} à {piste['achat']} € maximum"))
    if not taches:
        return res("Rien d’urgent : stock publié, virements pointés, filtres corrects.")
    mois = D.resultats(x.con, today.replace(day=1), today, items)
    texte = f"Contexte : {euro(mois['benefice'])} de bénéfice ce mois-ci sur {mois['n']} ventes.\nPriorités classées :\n" + "\n".join(f"{i}. {t[0]} : {t[1]}." for i, t in enumerate(taches, 1))
    return res(texte, dict(type="etapes", titre="À faire aujourd’hui", etapes=[dict(titre=t[0], texte=t[1], **(dict(libelle=t[3], href=t[2]) if t[2] else dict(libelle="Créer le filtre", envoi=t[3]))) for t in taches[:6]]))


def simuler(x, prix_achat, prix_vente=None, livraison=None, frais=0, boost=0, marge_voulue=None):
    achat, port = A.montant(prix_achat, "Le prix d’achat"), A.montant(livraison, "La livraison")
    if achat is None:
        raise A.Refus("Quel prix d’achat ?")
    port = x.cfg.get("niche_livraison_eur", 0) if port is None else port
    protection = round(achat * x.cfg.get("frais_protection_pct", 5) / 100 + x.cfg.get("frais_protection_fixe", .7), 2)
    cout = round(achat + protection + port, 2)
    base = f"Achat {euro(achat)} + protection acheteur {euro(protection)} + livraison {euro(port)} = coût {euro(cout)}."
    vente = A.montant(prix_vente, "Le prix de vente")
    if vente is None:
        cible = A.montant(marge_voulue, "La marge") or max(x.cfg.get("alerte_marge_min_eur", 15), cout * x.cfg.get("alerte_marge_min_pct", 25) / 100)
        return res(base + f" Pour gagner {euro(cible)}, il faut revendre au moins {euro(cout + cible)} net de frais.", stats(("Coût complet", euro(cout)), ("Revente minimum", euro(cout + cible), f"pour {euro(cible)} de bénéfice")))
    autres = (A.montant(frais) or 0) + (A.montant(boost) or 0)
    gain = round(vente - cout - autres, 2)
    return res(base + f" Vente {euro(vente)}" + (f" − frais et boost {euro(autres)}" if autres else "") + f" → bénéfice {euro(gain)}, soit {pct(gain / cout)} du coût. Équilibre à {euro(cout + autres)}.",
               stats(("Coût complet", euro(cout), f"protection {euro(protection)}, livraison {euro(port)}"), ("Bénéfice", euro(gain, True), f"{pct(gain / cout)} du coût", "bon" if gain > 0 else "alerte"), ("Équilibre", euro(cout + autres), "prix de vente")),
               note("Livraison comptée à 0 €. Indique-la pour un calcul complet." if not port else "Avant impôt."))


# ---------------------------------------------------------------- flux direct

def _lire(x, r):
    ref = r.get("indicative") or (r if r["floor"] is not None else None)
    out = dict(id=str(r["id"]), titre=r["title"], marque=r["brand"], prix=r["price"] / 100, cout=r["paid"] / 100, url=r["url"], photo=r["photo"], taille=r["size"], etat=r["condition"], filtre=r["tracker"],
               vu=r["seen"], bas=None, gain=None, plafond=None, n=0, confiance="insuffisante", type=r["kind"],
               reserves=[z for z in r["reasons"] if not z.startswith(("Marge", "Fiche incomplète", "Moins de 5", "Ventes trop", "Prix de revente"))], raison=r.get("estimate_reason"))
    if ref:
        total, liste = pilotage.ceilings(ref["floor"], x.cfg)
        out.update(bas=ref["floor"] / 100, gain=(ref["floor"] - r["paid"]) / 100, plafond=liste / 100, n=ref["count"], confiance=ref["confidence"].lower(),
                   mediane=ref["median"] / 100 if ref.get("median") else None, meme_taille=ref.get("exact_size"))
    return out


def _affaires(x, budget, marque=None, tout=False):
    rows = [_lire(x, r) for r in pilotage.stream(x.con, x.cfg, hours=48, limit=200)]
    if marque:
        q = plain(marque)
        rows = [r for r in rows if q in plain((r["marque"] or "") + " " + r["titre"] + " " + r["filtre"])]
    if budget:
        rows = [r for r in rows if r["cout"] <= budget]
    if not tout:
        mini, taux = x.cfg.get("alerte_marge_min_eur", 15), x.cfg.get("alerte_marge_min_pct", 25) / 100
        rows = [r for r in rows if r["gain"] is not None and r["gain"] >= max(mini, r["cout"] * taux) and not r["reserves"]]
        rows.sort(key=lambda r: (r["confiance"] in ("modérée", "élevée"), r["gain"]), reverse=True)
    return rows


def _dire_annonce(l):
    t = f"{l['titre']} ({l['marque'] or 'sans marque'}, {l['taille'] or 'taille ?'}, {l['etat'] or 'état ?'}, id {l['id']}) affiché {euro(l['prix'])}, coût complet {euro(l['cout'])}"
    if l["gain"] is not None:
        t += f", revente prudente {euro(l['bas'])}, marge estimée {euro(l['gain'], True)}, prix d’achat maximum {euro(l['plafond'])}, {l['n']} ventes comparables, confiance {l['confiance']}"
    else:
        t += f", pas d’estimation fiable ({l['raison'] or 'comparables insuffisants'})"
    return t + (", à vérifier : " + ", ".join(l["reserves"][:3]) if l["reserves"] else "")


def _carte_annonce(l):
    return dict(titre=l["titre"], sous=" · ".join(v for v in (l["marque"], l["taille"], l["etat"]) if v), photo=l["photo"], etiquette="Confiance " + l["confiance"],
                ton="bon" if (l["gain"] or 0) >= 15 else "alerte" if (l["gain"] or 0) < 0 else "moyen",
                mesures=[["Prix affiché", euro(l["prix"])], ["Coût complet", euro(l["cout"])], ["Revente prudente", euro(l["bas"]) if l["bas"] else "—"], ["Marge estimée", euro(l["gain"], True) if l["gain"] is not None else "—"]],
                actions=([dict(libelle="Voir sur Vinted", href=l["url"])] if l["url"] else []) + [dict(libelle="Analyser", envoi=f"Analyse l’annonce {l['id']}")])


def voir_flux(x, budget=None, marque=None, vue="affaires"):
    b = A.montant(budget, "Le budget")
    if vue == "recentes":
        rows = _affaires(x, b, marque, True)[:6]
        return res("Dernières annonces du flux : " + "\n".join("- " + _dire_annonce(l) for l in rows) if rows else "Aucune annonce récente ne correspond.", cartes([_carte_annonce(l) for l in rows]) if rows else None, liens(("Ouvrir le flux", "/feed")))
    tout = _affaires(x, b, marque, True)
    rows = _affaires(x, b, marque)[:5]
    if not rows:
        proches = sorted((l for l in tout if l["gain"] is not None and l["plafond"] and not l["reserves"]), key=lambda l: -l["gain"])[:3]
        return res(f"{len(tout)} annonces analysées sur 48 h, aucune n’atteint la marge minimum configurée au prix affiché." + (" Les plus proches, à négocier :\n" + "\n".join("- " + _dire_annonce(l) for l in proches) if proches else ""),
                   cartes([_carte_annonce(l) for l in proches], "À négocier") if proches else None, liens(("Ouvrir le flux", "/feed")))
    return res(f"{len(tout)} annonces analysées sur 48 h, {len(rows)} meilleures :\n" + "\n".join(f"{i}. {_dire_annonce(l)}" for i, l in enumerate(rows, 1)) + "\nMarges estimées avant frais de revente. État et authenticité à vérifier.",
               cartes([_carte_annonce(l) for l in rows]), note("Marge estimée = revente prudente − coût complet, avant frais de revente. Vérifie l’état, les mesures et l’authenticité."), liens(("Ouvrir le flux", "/feed")))


def _annonce(x, ref):
    m = re.findall(r"\d{6,}", str(ref or ""))
    aid = m[0] if m else str(x.article or "") if plain(str(ref or "")) in ("", "cette annonce", "celle ci", "selectionnee", "cet article") else ""
    if not aid:
        q = plain(str(ref or ""))
        return next((l for l in _affaires(x, None, None, True) if q and q in plain(l["titre"])), None)
    direct = next((r for r in pilotage.stream(x.con, x.cfg, hours=72, limit=300) if str(r["id"]) == aid), None)
    if direct:
        return _lire(x, direct)
    row = x.con.execute("SELECT * FROM items WHERE id=? ORDER BY first_seen DESC", (aid,)).fetchone()
    if not row:
        return None
    import market_sales
    items, now = carnet.items(x.con), T.now()
    d = dict(row)
    d["live_at"] = d.get("live_at") or d["first_seen"]
    groupes = market_sales.index(x.con)
    try:
        e = pilotage.compare(x.con, d, groupes, pilotage.stock_report(items), pilotage.history(items), x.cfg, now.date(), {}, {})
    except (ValueError, TypeError, KeyError, ArithmeticError):
        return None
    if not e:
        return None
    if e["floor"] is None:
        e["indicative"] = pilotage.indicative(d, groupes, now.date(), e)
    l = _lire(x, e)
    if d["status"] != "active":
        l["reserves"].insert(0, "Annonce plus disponible")
    return l


def analyser_annonces(x, annonces=None, prix_propose=None):
    refs = A._liste(annonces)[:4] or [x.article]
    if not refs[0]:
        raise A.Refus("Quelle annonce ? Donne son lien ou ouvre-la depuis le flux direct.")
    lus = [(r, _annonce(x, r)) for r in refs]
    ok = [l for _, l in lus if l]
    manque = [str(r) for r, l in lus if not l]
    if not ok:
        return res("Annonce absente de tes données : " + ", ".join(manque) + ". Je ne lis que les annonces vues par le tracker. Donne le prix et la description pour une simulation.")
    prix = A.montant(prix_propose, "Le prix proposé")
    textes = []
    for l in ok:
        t = _dire_annonce(l)
        if l["gain"] is not None:
            offre = math.floor(min(l["plafond"], l["prix"]) * .9)
            if l["prix"] <= l["plafond"] and l["gain"] >= 15:
                t += f". Conclusion : intéressant au prix affiché. Négociation : ouvrir vers {euro(offre)}, ne pas dépasser {euro(l['plafond'])}"
            elif l["plafond"] >= l["prix"] * .6:
                t += f". Conclusion : à négocier. Ouvrir vers {euro(offre)}, maximum {euro(l['plafond'])}"
            else:
                t += f". Conclusion : à éviter à ce prix. Il faudrait descendre à {euro(l['plafond'])}, soit {pct(1 - l['plafond'] / l['prix'])} de moins"
            if prix:
                c = pilotage.cost(dict(price=prix, currency="EUR"), x.cfg) / 100
                t += f". À {euro(prix)} : coût complet {euro(c)}, marge estimée {euro(l['bas'] - c, True)}" + (", dans l’objectif" if prix <= l["plafond"] else ", au-dessus du plafond")
        else:
            t += ". Conclusion : impossible de chiffrer la revente honnêtement"
        textes.append(t + ".")
    blocs = [cartes([_carte_annonce(l) for l in ok])]
    if len(ok) > 1:
        tri = sorted((l for l in ok if l["gain"] is not None), key=lambda l: -l["gain"])
        if tri:
            textes.append(f"Meilleure marge estimée : {tri[0]['titre']}.")
        blocs.insert(0, tableau("Comparaison", ["Annonce", "Prix", "Coût", "Revente prudente", "Marge", "Confiance"], [[l["titre"][:40], euro(l["prix"]), euro(l["cout"]), euro(l["bas"]) if l["bas"] else "—", euro(l["gain"], True) if l["gain"] is not None else "—", l["confiance"]] for l in ok]))
    if manque:
        textes.append("Introuvables : " + ", ".join(manque) + ".")
    return res("\n".join(textes), *blocs, note("Marge avant frais de revente. L’offre d’ouverture est une règle de négociation (10 % sous le plafond), pas une donnée Vinted."))


# ---------------------------------------------------------------- filtres (lecture)

def voir_filtres(x, vue="liste", nom=None):
    ps = D.performances(x.con, x.cfg)
    if nom:
        noms = {r["name"] for r in A.filtre(x.con, nom, False)}
        ps = [p for p in ps if p["nom"] in noms]
    if not ps:
        return res("Aucun filtre enregistré.", liens(("Créer un filtre", "/filters/new")))
    def dit(p):
        return (f"{p['nom']} ({'actif' if p['actif'] else 'en pause'}{', dossier ' + p['dossier'] if p['dossier'] else ''}) : maximum {euro(p['max']) if p['max'] else 'aucun'}, {p['vues']} annonces en 14 j, {p['vendues']} vendues"
                + (f", {pct(p['taux'])} vendues en 48 h sur {p['mures']}" if p["taux"] is not None else "") + (f", revente médiane {euro(p['revente'])} sur {p['n_revente']} ventes" if p["n_revente"] >= 5 else ""))
    colonnes = ["Filtre", "État", "Maximum", "Annonces 14 j", "Vendues", "Vendues en 48 h"]
    def ligne(p):
        return [p["nom"], "Actif" if p["actif"] else "En pause", euro(p["max"]) if p["max"] else "—", p["vues"], p["vendues"], pct(p["taux"]) if p["taux"] is not None else "—"]
    actifs = [p for p in ps if p["actif"]]
    if vue == "inutiles":
        muets = [p for p in actifs if p["vues"] <= 3]
        lents = [p for p in actifs if p["mures"] >= 100 and p["rapides"] / p["mures"] < .01]
        if not muets and not lents:
            return res(f"Aucun des {len(actifs)} filtres actifs n’est clairement inutile sur 14 jours.")
        return res(("Presque muets sur 14 j : " + " ; ".join(f"{p['nom']} ({p['vues']} annonces)" for p in muets) + ". " if muets else "") +
                   ("Beaucoup d’annonces mais moins de 1 % vendues en 48 h : " + " ; ".join(f"{p['nom']} ({p['rapides']} sur {p['mures']})" for p in lents) + ". " if lents else "") +
                   "Un filtre sur une pièce rare peut rester utile même s’il est muet. Mettre en pause conserve l’historique.",
                   tableau("Filtres à revoir", colonnes, [ligne(p) for p in (muets + lents)[:12]]), liens(("Mettre les muets en pause", None, "Mets en pause " + ", ".join(p["nom"] for p in muets[:6])), ("Ouvrir les filtres", "/filters")) if muets else None)
    if vue == "a_ajuster":
        rows = [p for p in actifs if p["conseil"].get("ok") and p["conseil"].get("action") in ("raise", "lower", "set")]
        if not rows:
            return res("Aucun plafond à changer : les filtres avec assez de ventes sont cohérents, les autres manquent de données (5 ventes minimum).")
        flous = sum(1 for p in actifs if not p["conseil"].get("ok") and "propre maximum" in p["conseil"].get("reason", ""))
        preuve = lambda p: p["conseil"].get("source") or f"{p['n_revente']} ventes vues par le filtre"
        return res("Prix d’achat maximum à changer pour garder la marge visée (ce n’est pas un prix de vente) : " + " ; ".join(
                   f"{p['nom']} : {euro(p['max']) if p['max'] else 'aucun maximum'} → {euro(p['conseil'].get('price'))} ({preuve(p)})" for p in rows[:8]) + "."
                   + (f" {s(flous, 'filtre')} sans conseil fiable : leurs ventes connues sont limitées par leur propre maximum." if flous else ""),
                   tableau("Prix d’achat maximum conseillés", ["Filtre", "Actuel", "Conseillé", "D’après"], [[p["nom"], euro(p["max"]) if p["max"] else "aucun", euro(p["conseil"].get("price")), preuve(p)] for p in rows[:8]]),
                   liens(*[(f"Appliquer · {p['nom'][:24]}", None, f"Mets le prix maximum du filtre {p['nom']} à {euro(p['conseil'].get('price'))}") for p in rows[:3]]))
    if vue == "suggestions":
        return explorer_marche(x, nouvelles=True, limite=5)
    if vue == "performance":
        ps = sorted(ps, key=lambda p: -p["borne"])
        mesures = [p for p in ps if p["mures"] >= 20]
        texte = "Classement par part d’annonces vendues en 48 h, échantillon pris en compte (14 j) :\n" + "\n".join("- " + dit(p) for p in mesures[:8]) if mesures else "Aucun filtre n’a encore 20 annonces assez anciennes pour un taux fiable. " + "\n".join("- " + dit(p) for p in ps[:8])
        return res(texte, tableau("Performance des filtres · 14 jours", colonnes, [ligne(p) for p in ps[:12]]), note("Un taux élevé montre que les pièces partent vite, pas qu’elles sont rentables."), liens(("Ouvrir les filtres", "/filters")))
    if len(ps) == 1:
        p = ps[0]
        return res(dit(p) + ". Critères : " + " ; ".join(p["pastilles"]) + ".", tableau(p["nom"], ["Critère", "Valeur"], [t.split(" : ", 1) if " : " in t else ["", t] for t in p["pastilles"]]), liens(("Ouvrir le filtre", A.lien_fiche(p["nom"]))))
    return res(f"{len(ps)} filtres, {len(actifs)} actifs. " + " ; ".join(f"{p['nom']} ({'actif' if p['actif'] else 'pause'}, max {euro(p['max']) if p['max'] else 'aucun'})" for p in ps[:30]) + ".",
               tableau("Tes filtres", colonnes, [ligne(p) for p in ps[:30]]), liens(("Ouvrir les filtres", "/filters")))


# ---------------------------------------------------------------- application

def etat_tracker(x):
    import live
    import server
    code, texte = live.health()
    en_cours, analyse = server.status_text()
    jour = T.iso(T.now() - timedelta(days=1))
    vues = x.con.execute("SELECT count(DISTINCT id) FROM items WHERE live_seen=1 AND live_at>=?", (jour,)).fetchone()[0]
    vendues = x.con.execute("SELECT count(DISTINCT id) FROM items WHERE status='sold' AND sold_at>=?", (jour,)).fetchone()[0]
    dernier = x.con.execute("SELECT max(live_at) FROM items WHERE live_seen=1").fetchone()[0]
    n = x.con.execute("SELECT count(*),sum(active) FROM trackers WHERE " + T.FILTER_SQL).fetchone()
    vieux = (T.now() - T.parse_iso(dernier)).total_seconds() / 60 if dernier else None
    diag = {"ok": "Le flux direct fonctionne.", "inactif": "Aucun filtre n’est en direct : active le direct sur un filtre.", "demarrage": "Le flux démarre. Attends une minute.",
            "pause": "Vinted a limité les lectures. Le tracker reprend seul après la pause.", "degrade": "Le flux répond en partie : une source est en pause ou lente."}.get(code, texte)
    cfg = x.cfg
    lignes = [["Flux direct", texte], ["Analyse des ventes", analyse], ["Filtres", f"{n[1] or 0} actifs sur {n[0]}"], ["Annonces reçues en 24 h", vues], ["Ventes détectées en 24 h", vendues],
              ["Dernière annonce", f"il y a {nombre(round(vieux))} min" if vieux is not None and vieux < 600 else dernier or "aucune"], ["Notifications", "activées" if cfg.get("notifications", True) else "coupées"],
              ["Scans et vendeurs suivis", "collecte active" if cfg.get("scans_actifs") else "collecte arrêtée"], ["Achat automatique", "activé" if cfg.get("purchase_enabled") else "désactivé"]]
    return res("État du tracker. Diagnostic : " + diag + " " + " ; ".join(f"{a} : {b}" for a, b in lignes) + ". Les notifications d’annonces viennent du flux direct des filtres, pas des scans.", tableau("État du tracker", ["Élément", "État"], lignes), liens(("Réglages", "/settings"), ("Sécurité", "/securite")))


def reglages(x, cle=None, valeur=None):
    if cle and valeur is not None:
        return _propose(x, A.preparer_reglage, cle, valeur)
    lignes = []
    for k, d in A.REGLAGES.items():
        v = x.cfg.get(k, T.DEFAULT_CONFIG.get(k))
        lignes.append([d[0], ("activé" if v else "coupé") if d[1] is bool else v if isinstance(v, str) else nombre(v or 0), k])
    return res("Réglages modifiables ici : " + " ; ".join(f"{a} = {b} (clé {c})" for a, b, c in lignes) + ". L’achat automatique se gère uniquement dans Sécurité.",
               tableau("Réglages", ["Réglage", "Valeur"], [l[:2] for l in lignes]), liens(("Ouvrir les réglages", "/settings")))


EXPORTS = {"carnet": ("Carnet (CSV)", "/carnet/export.csv"), "sauvegarde": ("Carnet (JSON)", "/carnet/export.json"), "filtres": ("Filtres (JSON)", "/filters/export.json")}


def ouvrir_page(x, page):
    q = plain(page).replace("la page ", "").strip()
    q = re.sub(r"^(?:(?:le|la|les|mes|mon|ma|page|onglet) )+", "", q)
    cible = VIEWS.get(ALIASES.get(q, q))
    if not cible:
        ligne = next((v for k, v in VIEWS.items() if k in q or plain(v[1]) in q or (len(q) > 3 and q in plain(v[1]))), None)
        if ligne:
            cible = ligne
        else:
            try:
                r = A.filtre(x.con, q)
                cible = (A.lien_fiche(r["name"]), "Filtre " + r["name"])
            except A.Refus:
                raise A.Refus("Page inconnue. Pages : " + ", ".join(v[1] for v in VIEWS.values())) from None
    return dict(texte=f"Bouton vers « {cible[1]} » affiché.", blocs=[liens(("Ouvrir " + cible[1], cible[0]))], navigation=cible[0])


def exporter(x, quoi="carnet"):
    q = plain(quoi)
    choix = [v for k, v in EXPORTS.items() if k in q or q in ("tout", "donnees")] or list(EXPORTS.values())
    return res("Boutons de téléchargement affichés : " + ", ".join(c[0] for c in choix) + ".", liens(*[("Télécharger · " + a, b) for a, b in choix]))


def favoris_et_scans(x):
    import scans as S
    scans = [(S.meta(r).get("title") or r["name"], r["name"]) for r in S.list_scans(x.con)]
    favs, suivis = S.fav_list(x.con), S.list_traces(x.con)
    actif = x.cfg.get("scans_actifs")
    return res(f"Scans : {', '.join(t for t, _ in scans) or 'aucun'}. Collecte {'active' if actif else 'arrêtée dans les réglages (clé scans_actifs)'}. Vendeurs suivis : {', '.join(S.meta(t).get('login') or t['name'] for t in suivis) or 'aucun'}. "
               f"Favoris : {', '.join(f['label'] for f in favs[:15]) or 'aucun'}.", liens(("Ouvrir les scans", "/opportunities/scan"), ("Ouvrir les favoris", "/opportunities/favorites")))


def memoire(x, action="lire", texte=None):
    connus = M.souvenirs(x.m)
    if action == "retenir":
        try:
            t = M.retenir(x.m, texte or "")
        except ValueError as e:
            raise A.Refus(str(e)) from None
        return res(f"Retenu : {t}", dict(type="souvenir", texte=t))
    if action == "oublier":
        mots = [w for w in plain(texte or "").split() if len(w) > 3]
        vises = connus if plain(texte or "") in ("tout", "toutes") else [c for c in connus if mots and any(w in plain(c["texte"]) for w in mots)]
        if len(vises) != 1 and plain(texte or "") not in ("tout", "toutes"):
            raise A.Refus("Quel souvenir oublier ? " + (" ; ".join(c["texte"] for c in vises or connus) or "La mémoire est vide."))
        for c in vises:
            M.oublier(x.m, c["id"])
        return res("Oublié : " + " ; ".join(c["texte"] for c in vises))
    return res("Souvenirs : " + (" ; ".join(c["texte"] for c in connus) or "aucun") + ".", note("Tu peux gérer la mémoire depuis le panneau Mémoire du Copilote."))


# ---------------------------------------------------------------- modifications proposées

def _propose(x, f, *args):
    aid, vue = f(x.con, x.cfg, x.m, x.cid, *args)
    x.propositions.append(aid)
    details = " ; ".join(" → ".join(l) if len(l) == 3 else f"{l[0]} : {l[1]}" for l in vue["lignes"])
    return dict(texte=f"PROPOSITION AFFICHÉE, PAS ENCORE ENREGISTRÉE : {vue['titre']}. {details}." + (" Attention : " + " ".join(vue["alertes"]) if vue["alertes"] else "") + " L’utilisateur doit cliquer sur le bouton de confirmation.",
                blocs=[dict(type="action", id=aid)], propose=True)


def creer_filtre(x, **a):
    return _propose(x, A.preparer_filtre, a)


def modifier_filtre(x, **a):
    return _propose(x, A.preparer_modif_filtre, a)


def gerer_filtres(x, action, filtres, nouveau_nom=None):
    if action not in ("activer", "pause", "dupliquer", "supprimer"):
        raise A.Refus("Action possible : activer, pause, dupliquer, supprimer.")
    return _propose(x, A.preparer_etat_filtres, filtres, action, nouveau_nom)


def ajouter_article(x, **a):
    return _propose(x, A.preparer_ajout, a)


def vendre_article(x, **a):
    return _propose(x, A.preparer_vente, a)


def modifier_article(x, **a):
    return _propose(x, A.preparer_modif_article, a)


def supprimer_article(x, article):
    return _propose(x, A.preparer_suppression_article, dict(article=article))


def noter_virement(x, **a):
    return _propose(x, A.preparer_virement, a)


def lancer_scan(x, **a):
    return _propose(x, A.preparer_scan, a)


def suivre(x, action, nom, dossier=None):
    if action == "vendeur":
        return _propose(x, A.preparer_suivi_vendeur, nom)
    if action in ("exclure_marque", "marque_reference"):
        return _propose(x, A.preparer_avis_marque, nom, "exclure" if action == "exclure_marque" else "reference")
    return _propose(x, A.preparer_favori, dict(action="retirer" if action == "retirer_favori" else "ajouter", nom=nom, dossier=dossier))


# ---------------------------------------------------------------- déclaration au modèle

S_, N_, B_ = "string", "number", "boolean"
_PIECE = dict(marque=(S_, "marque"), type=(S_, "type de pièce : veste, veste en cuir, pull, bottes…"), public=(S_, "homme, femme ou enfant"))
_FILTRE = dict(marques=(S_, "marque(s), séparées par des virgules"), type=_PIECE["type"], public=_PIECE["public"], mots_cles=(S_, "mots à chercher, seulement si demandés"),
               prix_max=(N_, "prix maximum en €"), prix_min=(N_, "prix minimum en €"), tailles=(S_, "ex. L, XL"), etats=(S_, "ex. très bon état"), couleurs=(S_, "ex. noir"), dossier=(S_, "dossier"), actif=(B_, "faux pour mettre en pause"))
_PER = "ce_mois, mois_dernier, cette_semaine, 30j, novembre, tout, ou AAAA-MM-JJ/AAAA-MM-JJ"

OUTILS = {
    "bilan": (bilan, "Résultats confirmés du carnet sur une période, comparés à une autre, avec les causes de l’écart de bénéfice.", dict(periode=(S_, _PER), comparer_a=(S_, _PER)), ()),
    "classer_ventes": (classer_ventes, "Ce qui rapporte le plus ou le moins dans MES ventes réelles, par type, marque, mois ou article.", dict(par=(S_, "", ("type", "marque", "mois", "article")), periode=(S_, _PER), ordre=(S_, "", ("meilleurs", "pires"))), ()),
    "voir_stock": (voir_stock, "Mon stock, argent immobilisé, articles à publier ou anciens.", dict(vue=(S_, "", ("resume", "a_publier", "en_ligne", "ancien"))), ()),
    "chercher_article": (chercher_article, "Retrouver un article précis de mon carnet.", dict(texte=(S_, "mots du nom")), ("texte",)),
    "virements": (virements, "Virements en attente et reçus.", {}, ()),
    "explorer_marche": (explorer_marche, "Trouver des marques, niches ou pièces rentables dans le marché observé.", dict(_PIECE, saison=(S_, "", ("hiver", "printemps", "ete", "automne")), prix_achat_max=(N_, "€ maximum par article"),
        notoriete=(S_, "confidentielle = marque peu connue, luxe = maison de luxe", ("confidentielle", "connue", "luxe")), nouvelles=(B_, "vrai pour exclure ce que mes filtres surveillent déjà"), tri=(S_, "", ("score", "marge", "ventes", "vitesse", "prix")), limite=(N_, "1 à 8")), ()),
    "analyser_marques": (analyser_marques, "Étudier ou comparer des marques nommées : prix, taux de vente, concurrence, mon historique.", dict(marques=(S_, "une à quatre marques"), type=_PIECE["type"], public=_PIECE["public"]), ("marques",)),
    "explorer_categories": (explorer_categories, "Types de vêtements qui se vendent le plus vite, toutes marques.", dict(tri=(S_, "", ("vitesse", "ventes", "prix")), type=_PIECE["type"]), ()),
    "tendances": (tendances, "Marques dont les ventes montent cette semaine.", {}, ()),
    "vendeurs": (vendeurs, "Vendeurs Vinted les plus actifs, ou fiche d’un vendeur.", dict(nom=(S_, "pseudo"), marque=_PIECE["marque"], type=_PIECE["type"]), ()),
    "repartir_budget": (repartir_budget, "Répartir un budget TOTAL d’achat entre plusieurs pièces.", dict(budget=(N_, "budget total en €"), type=_PIECE["type"], public=_PIECE["public"], prix_achat_max=(N_, "€ maximum par article")), ("budget",)),
    "plan_objectif": (plan_objectif, "Plan chiffré et faisabilité pour un objectif de bénéfice.", dict(benefice=(N_, "bénéfice visé en €"), periode=(S_, "ce_mois, mois_prochain, 1 semaine, 30j")), ("benefice",)),
    "priorites": (priorites, "Que faire maintenant : croise stock, virements, flux, filtres et marché.", {}, ()),
    "simuler": (simuler, "Calculer coût complet et bénéfice d’un achat-revente hypothétique.", dict(prix_achat=(N_, "€"), prix_vente=(N_, "€"), livraison=(N_, "€"), frais=(N_, "€"), boost=(N_, "€"), marge_voulue=(N_, "€")), ("prix_achat",)),
    "voir_flux": (voir_flux, "Meilleures affaires ou dernières annonces du flux direct.", dict(budget=(N_, "€ maximum par article"), marque=_PIECE["marque"], vue=(S_, "", ("affaires", "recentes"))), ()),
    "analyser_annonces": (analyser_annonces, "Analyser ou comparer des annonces : revente, marge, prix de négociation, acheter ou éviter.", dict(annonces=(S_, "identifiants ou liens, séparés par des virgules. Vide = annonce sélectionnée"), prix_propose=(N_, "€")), ()),
    "voir_filtres": (voir_filtres, "Lister mes filtres, leur performance, les inutiles, les plafonds à ajuster ou des idées de filtres.", dict(vue=(S_, "", ("liste", "performance", "inutiles", "a_ajuster", "suggestions")), nom=(S_, "nom d’un filtre précis")), ()),
    "etat_tracker": (etat_tracker, "État du tracker et diagnostic si rien n’arrive.", {}, ()),
    "favoris_et_scans": (favoris_et_scans, "Mes scans, vendeurs suivis et favoris.", {}, ()),
    "ouvrir_page": (ouvrir_page, "Ouvrir une page de l’application.", dict(page=(S_, "accueil, flux, filtres, niches, marques, catégories, scan, vendeurs, favoris, carnet, stock, ventes, virements, réglages, sécurité")), ("page",)),
    "exporter": (exporter, "Télécharger mes données.", dict(quoi=(S_, "", ("carnet", "sauvegarde", "filtres", "tout"))), ()),
    "memoire": (memoire, "Retenir une préférence durable, l’oublier ou lire la mémoire.", dict(action=(S_, "", ("retenir", "oublier", "lire")), texte=(S_, "préférence à la 3e personne")), ("action",)),
    "creer_filtre": (creer_filtre, "Proposer un nouveau filtre de surveillance.", dict(_FILTRE, nom=(S_, "nom, facultatif")), ()),
    "modifier_filtre": (modifier_filtre, "Changer un filtre existant ou la proposition de filtre en cours. Donner uniquement ce qui change.", dict(dict(filtre=(S_, "nom du filtre. Vide = proposition en cours")), **_FILTRE, nouveau_nom=(S_, "nouveau nom")), ()),
    "gerer_filtres": (gerer_filtres, "Activer, mettre en pause, dupliquer ou supprimer des filtres.", dict(action=(S_, "", ("activer", "pause", "dupliquer", "supprimer")), filtres=(S_, "noms séparés par des virgules, ou tous"), nouveau_nom=(S_, "nom de la copie")), ("action", "filtres")),
    "ajouter_article": (ajouter_article, "Noter un achat dans le carnet, éventuellement déjà revendu.", dict(nom=(S_, "article, ex. Veste Barbour"), prix_achat=(N_, "€ hors livraison"), livraison=(N_, "€"), autres_frais=(N_, "€"), date_achat=(S_, "hier, 12 décembre ou AAAA-MM-JJ"), marque=_PIECE["marque"], type=_PIECE["type"],
        statut=(S_, "", ("a_publier", "en_ligne")), prix_vente=(N_, "€ si déjà vendu"), date_vente=(S_, "date")), ("nom",)),
    "vendre_article": (vendre_article, "Enregistrer la vente d’un article du stock ou de la proposition en cours.", dict(article=(S_, "mots du nom"), prix_vente=(N_, "€"), date_vente=(S_, "date"), frais_vente=(N_, "€"), boost=(N_, "€ de boost payé")), ("article", "prix_vente")),
    "modifier_article": (modifier_article, "Corriger un article du carnet : prix, frais, boost, dates, statut, marque.", dict(article=(S_, "mots du nom"), nouveau_nom=(S_, ""), prix_achat=(N_, "€"), livraison=(N_, "€ à ajouter au coût"), prix_vente=(N_, "€"), frais_vente=(N_, "€"), boost=(N_, "€"), statut=(S_, "", ("a_publier", "en_ligne", "vendu")),
        date_achat=(S_, "date"), date_vente=(S_, "date"), marque=_PIECE["marque"], type=_PIECE["type"], note=(S_, "")), ("article",)),
    "supprimer_article": (supprimer_article, "Supprimer un article du carnet.", dict(article=(S_, "mots du nom")), ("article",)),
    "noter_virement": (noter_virement, "Noter un virement Vinted dans le carnet, ou le marquer reçu.", dict(action=(S_, "", ("ajouter", "recu")), montant=(N_, "€"), date=(S_, "date"), recu_le=(S_, "date de réception")), ("action",)),
    "lancer_scan": (lancer_scan, "Créer un scan d’opportunité pour étudier une recherche.", dict(marques=_FILTRE["marques"], type=_PIECE["type"], public=_PIECE["public"], mots_cles=_FILTRE["mots_cles"], prix_max=_FILTRE["prix_max"], prix_min=_FILTRE["prix_min"], zone=(S_, "", ("france", "ouest", "europe")), nom=(S_, "")), ()),
    "suivre": (suivre, "Suivre un vendeur, ajouter ou retirer un favori, exclure une marque ou la prendre en référence.", dict(action=(S_, "", ("vendeur", "ajouter_favori", "retirer_favori", "exclure_marque", "marque_reference")), nom=(S_, "vendeur, marque ou pièce"), dossier=(S_, "")), ("action", "nom")),
    "reglages": (reglages, "Lire ou changer les réglages : notifications, livraison, frais, marge minimum, scans.", dict(cle=(S_, "", tuple(A.REGLAGES)), valeur=(S_, "nouvelle valeur")), ()),
}


def catalogue():
    """Description compacte des outils, lue par le modèle dans ses consignes."""
    lignes = []
    for nom, (_, description, params, requis) in OUTILS.items():
        ps = [k + ("*" if k in requis else "") + ("=" + "|".join(p[2]) if len(p) > 2 else f" ({p[1]})" if p[1] else "") for k, p in params.items()]
        lignes.append(f"- {nom} : {description}" + (" Paramètres : " + ", ".join(ps) + "." if ps else ""))
    return "\n".join(lignes)


def schema_decision():
    """Grammaire de la décision : seuls les outils et paramètres déclarés peuvent être produits."""
    choix = []
    for nom, (_, _, params, requis) in OUTILS.items():
        props = {k: dict(type=p[0], **({"enum": list(p[2])} if len(p) > 2 else {})) for k, p in params.items()}
        choix.append(dict(type="object", properties=dict(outil=dict(const=nom), parametres=dict(type="object", properties=props, required=list(requis), additionalProperties=False)),
                          required=["outil", "parametres"], additionalProperties=False))
    return dict(type="object", properties=dict(intention=dict(type="string", maxLength=220), actions=dict(type="array", maxItems=4, items=dict(anyOf=choix)), encore=dict(type="boolean")),
                required=["intention", "actions", "encore"], additionalProperties=False)


def executer(x, nom, args):
    """Appel tolérant : paramètres inconnus ou vides ignorés, erreurs rendues lisibles pour le modèle."""
    outil = OUTILS.get(nom)
    if not outil:
        return res("Outil inconnu. Outils : " + ", ".join(OUTILS))
    f, _, params, requis = outil
    propres = {}
    for k, v in (args or {}).items():
        if k not in params or v in (None, "", [], {}):
            continue
        genre = params[k][0]
        if genre == B_ and isinstance(v, str):
            v = plain(v) in ("true", "vrai", "oui", "1")
        elif genre == S_ and isinstance(v, (int, float)) and not isinstance(v, bool):
            v = str(v)
        elif genre == S_ and isinstance(v, (list, tuple)) and k not in ("marques", "tailles", "etats", "couleurs", "filtres", "annonces"):
            v = ", ".join(map(str, v))
        if len(params[k]) > 2 and isinstance(v, str) and v not in params[k][2]:
            v = next((c for c in params[k][2] if plain(c.replace("_", " ")) == plain(v.replace("_", " "))), None)
            if v is None:
                continue
        propres[k] = v
    manque = [k for k in requis if k not in propres]
    if manque:
        return dict(texte="Information manquante : " + ", ".join(manque) + ". Demande-la à l’utilisateur.", blocs=[], erreur=True)
    try:
        return f(x, **propres)
    except A.Refus as e:
        blocs = [liens(*[(texte, None, f"Je parle de « {nom_} » (réf. {iid})") for texte, iid, nom_ in e.choix])] if e.choix else []
        return dict(texte="Impossible en l’état : " + str(e) + (" Des boutons pour choisir sont affichés sous ta réponse." if blocs else ""), blocs=blocs, erreur=True)
    except (ValueError, TypeError, KeyError, ArithmeticError, IndexError) as e:
        T.log(f"Copilote : outil {nom} en échec ({type(e).__name__})")
        return dict(texte="Cet outil a échoué. Dis-le simplement et propose une autre approche.", blocs=[], erreur=True)
