"""Modifications proposées par le Copilote. Rien ne change avant la confirmation de l'utilisateur.

Cycle : `preparer_*` valide et décrit le changement → carte d'aperçu → `confirmer` revérifie l'état puis exécute →
`defaire` rétablit l'état précédent tant que l'élément n'a pas été modifié ailleurs.
Le modèle de langage n'a accès qu'à la préparation. Aucun achat, aucune offre, aucun virement réel.
"""
from difflib import get_close_matches
import json
import re
from urllib.parse import quote, urlencode

import carnet
import copilot_donnees as D
import copilot_memoire as M
import filtres as F
import niches as N
import tracker as T
from copilot import plain
from copilot_donnees import euro



class Refus(ValueError):
    """Demande incomplète ou impossible. Le message explique quoi préciser, `choix` liste les réponses possibles."""

    def __init__(self, message, choix=()):
        super().__init__(message)
        self.choix = list(choix)


def apercu(titre, lignes=(), alertes=(), bouton="Confirmer", danger=False, lien=None):
    return dict(titre=titre, lignes=[[str(c) if c is not None else "" for c in l] for l in lignes],
                alertes=[a for a in alertes if a], bouton=bouton, danger=danger, lien=lien)


# ---------------------------------------------------------------- compréhension des critères

SURNOMS = {"rrl": "double rl by ralph lauren", "double rl": "double rl by ralph lauren", "tnf": "the north face",
           "north face": "the north face", "rl": "ralph lauren", "polo rl": "polo ralph lauren", "cdg": "comme des garcons",
           "cp company": "c p company", "arcteryx": "arc teryx", "levis": "levi s", "acne": "acne studios",
           "stone": "stone island", "lv": "louis vuitton", "ysl": "yves saint laurent", "apc": "a p c", "ami": "ami paris",
           "carhartt": "carhartt", "nb": "new balance", "ma julie": "maje"}
SYNONYMES = {"blouson": "veste", "blouson cuir": "veste en cuir", "blouson en cuir": "veste en cuir", "cuir": "veste en cuir",
             "perfecto": "veste en cuir", "veste cuir": "veste en cuir", "vestes en cuir": "veste en cuir",
             "shearling": "veste en peau lainée", "peau lainee": "veste en peau lainée", "peau de mouton": "veste en peau lainée",
             "mouton retourne": "veste en peau lainée", "montone": "veste en peau lainée", "aviateur": "blouson aviateur",
             "b3": "blouson aviateur", "bomber": "veste", "caban": "manteau", "cabans": "manteau", "boots": "bottes",
             "bottines": "bottes", "chelsea": "bottes", "tee shirt": "t-shirt", "tshirt": "t-shirt", "hoodie": "sweat",
             "jeans": "jean", "sneakers": "baskets", "tennis": "baskets", "maille": "pull", "tricot": "pull",
             "souliers": "chaussures", "shoes": "chaussures", "sac a main": "sac", "chino": "pantalon", "veste ciree": "veste"}
SPECIAUX = {"veste en cuir": ({"homme": ["1206"], "femme": ["1037"]}, "cuir"),
            "veste en peau lainée": ({"homme": ["1206"], "femme": ["1037"]}, "shearling"),
            "manteau en peau lainée": ({"homme": ["1206"], "femme": ["1037"]}, "shearling"),
            "blouson aviateur": ({"homme": ["1223"], "femme": ["1078"]}, "")}
PUBLICS = {"homme": "homme", "hommes": "homme", "masculin": "homme", "mec": "homme", "h": "homme", "femme": "femme",
           "femmes": "femme", "feminin": "femme", "f": "femme", "enfant": "enfant", "enfants": "enfant",
           "tous": "", "mixte": "", "unisexe": "", "": ""}
_fr = {plain(v): v for v in N.L._PRODUCT_NAMES}


def public(texte):
    return PUBLICS.get(plain(str(texte or "")), "")


def type_piece(texte):
    """« blousons cuir » → « veste en cuir ». Renvoie None si le type n'est pas reconnu."""
    q = plain(str(texte or ""))
    if not q:
        return None
    seul = " ".join(w[:-1] if w.endswith("s") and len(w) > 4 and w not in ("bottes", "baskets", "mocassins", "derbies", "chaussures")
                    else w for w in q.split())
    for cle in (q, seul):
        if cle in SYNONYMES:
            return SYNONYMES[cle]
        if cle in _fr:
            return _fr[cle]
    for k in SPECIAUX:
        if plain(k) in (q, seul):
            return k
    base = N.L.product(str(texte), "")
    if base:
        return base.removesuffix(" enfant")
    for mot, k in SYNONYMES.items():
        if re.search(r"\b" + mot + r"\b", q):
            return k
    return None


def categories_de(type_, sexe):
    """(catégories Vinted, mots-clés à ajouter, libellé) pour un type de pièce."""
    kind = type_piece(type_)
    if kind in SPECIAUX:
        table, mots = SPECIAUX[kind]
        return (table.get(sexe) or [c for v in table.values() for c in v]), mots, kind
    if kind:
        cats = list(N.kind_catalogs(kind, sexe))
        base, reste = N.base_kind(kind)
        if cats:
            # Les vestes sans manches n'ont pas été demandées.
            garde = [c for c in cats if "sans manches" not in N.CATALOG.get(c, [""])[-1].lower()]
            return garde or cats, reste, kind
        return [], kind, kind
    q = plain(str(type_ or ""))
    racines = {"homme": "Hommes", "femme": "Femmes", "enfant": "Enfants"}
    touches = [(c, p) for c, p in F.CATALOGUE if len(p) > 1 and p[0] in racines.values()
               and (not sexe or p[0] == racines[sexe]) and (plain(p[-1]) == q or plain(p[-1]).rstrip("s") == q.rstrip("s"))]
    if touches:
        return [c for c, _ in touches][:4], "", str(type_).strip().lower()
    return [], str(type_ or "").strip().lower(), str(type_ or "").strip().lower()


def trouver_marque(con, texte):
    """(id, nom, approché ?) d'une marque Vinted, tolérant aux fautes. None si inconnue."""
    q = plain(str(texte or ""))
    if not q:
        return None
    q = SURNOMS.get(q, q)
    noms = {}
    for r in con.execute("SELECT vid,name FROM ref_labels WHERE kind='brand' AND name IS NOT NULL ORDER BY n"):
        noms[plain(r["name"])] = (str(r["vid"]), r["name"])
    if q in noms:
        return (*noms[q], False)
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='pep_brands'").fetchone():
        for r in con.execute("SELECT brand_id,name FROM pep_brands WHERE brand_id IS NOT NULL"):
            noms.setdefault(plain(r["name"]), (str(r["brand_id"]), r["name"]))
        if q in noms:
            return (*noms[q], False)
    colle = q.replace(" ", "")
    for cle, v in noms.items():
        if cle.replace(" ", "") == colle:
            return (*v, False)
    proche = get_close_matches(q, [k for k in noms if abs(len(k) - len(q)) <= 3 and k[:1] == q[:1]], 1, .8)
    return (*noms[proche[0]], True) if proche else None


def _liste(v):
    if v in (None, "", [], {}):
        return []
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[,;/]| et ", v) if x.strip()]
    return [str(x).strip() for x in v if str(x).strip()]


def montant(v, nom="Le prix"):
    if v in (None, ""):
        return None
    n = carnet.num(re.sub(r"euros?|€|eur\b", "", str(v), flags=re.I).strip())
    if n is None or n < 0 or n > 1000000:
        raise Refus(f"{nom} doit être un montant positif en euros.")
    return n


ETATS = {"neuf avec etiquette": "6", "neuf sans etiquette": "1", "neuf": "1", "comme neuf": "1", "tres bon etat": "2",
         "tres bon": "2", "tbe": "2", "bon etat": "3", "bon": "3", "satisfaisant": "4"}


def criteres(con, args, base=None):
    """Applique une demande structurée à des critères Vinted. Renvoie (critères, libellés, remarques, type, public)."""
    c = json.loads(json.dumps(base)) if base else F.criteria_from_url("https://www.vinted.fr/catalog")
    notes, libelles = [], {}
    marques = _liste(args.get("marques") or args.get("marque"))
    libres = []
    if marques:
        c["brand"] = [] if not args.get("garder_marques") else c["brand"]
        for nom in marques:
            m = trouver_marque(con, nom)
            if m:
                if m[0] not in c["brand"]:
                    c["brand"].append(m[0])
                libelles.setdefault("brand", {})[m[0]] = m[1]
                if m[2]:
                    notes.append(f"« {nom} » compris comme {m[1]}.")
            else:
                libres.append(nom)
                notes.append(f"{nom} n’a pas d’identifiant Vinted connu ici : cherchée dans le texte de l’annonce.")
    sexe = public(args.get("public")) if args.get("public") is not None else None
    type_ = args.get("type") or ""
    kind = ""
    if type_:
        if sexe is None and c["catalog"]:
            racines = {N.ROOTS.get(N.CATALOG.get(x, [""])[0]) for x in c["catalog"]}
            sexe = racines.pop() if len(racines) == 1 else None
        cats, mots, kind = categories_de(type_, sexe or "")
        c["catalog"] = cats or ([N.ROOT_IDS[sexe]] if sexe else [])
        if mots and args.get("mots_cles") is None:
            args = dict(args, mots_cles=mots)
    elif sexe is not None:
        if not c["catalog"]:
            c["catalog"] = [N.ROOT_IDS[sexe]] if sexe else []
        elif sexe:
            garde = [x for x in c["catalog"] if N.ROOTS.get(N.CATALOG.get(x, [""])[0]) == sexe]
            if not garde:
                for x in c["catalog"]:
                    feuille = N.CATALOG.get(x, [""])[-1]
                    garde += [k for k, p in F.CATALOGUE if N.ROOTS.get(p[0]) == sexe and plain(p[-1]) == plain(feuille)][:1]
                    if not garde:
                        garde += list(N.kind_catalogs((N.types(feuille) or [feuille.lower()])[0], sexe))
            c["catalog"] = list(dict.fromkeys(garde)) or [N.ROOT_IDS[sexe]]
    if args.get("mots_cles") is not None or libres:
        mots = str(args.get("mots_cles") if args.get("mots_cles") is not None else c["search_text"]).strip()
        c["search_text"] = " ".join(dict.fromkeys((" ".join(libres) + " " + mots).split()))[:80]
    for cle, champ, nom in (("prix_max", "price_to", "Le prix maximum"), ("prix_min", "price_from", "Le prix minimum")):
        if args.get(cle) is not None and args.get(cle) != "":
            v = montant(args[cle], nom)
            c[champ] = v or None
    if args.get("tailles") is not None:
        connues = {}
        for k, v in F.labels(con, "size").items():
            for part in [v] + v.split(" / "):
                connues.setdefault(part.strip().lower(), []).append(k)
        ids, inconnues = [], []
        for t in _liste(args["tailles"]):
            if t.lower() in connues:
                ids += connues[t.lower()]
            else:
                inconnues.append(t)
        if inconnues:
            notes.append("Taille(s) non reconnue(s), à choisir dans l’éditeur : " + ", ".join(inconnues) + ".")
        c["size"] = list(dict.fromkeys(ids))
    if args.get("etats") is not None:
        ids = [ETATS.get(plain(e)) for e in _liste(args["etats"])]
        c["status"] = list(dict.fromkeys(i for i in ids if i))
        if "6" not in c["status"] and any(plain(e) == "neuf" for e in _liste(args["etats"])):
            c["status"].insert(0, "6")
    if args.get("couleurs") is not None:
        codes = {plain(v): k for k, v in F.COULEURS}
        demandees = [plain(x) for x in _liste(args["couleurs"])]
        c["color"] = [codes[x] for x in demandees if x in codes] or \
                     [codes[y] for x in demandees for y in codes if x.startswith(y[:4])]
    if args.get("pays"):
        code = next((d for d, n in F.PAYS if plain(n) == plain(str(args["pays"]))), None)
        if code:
            c["domain"] = code
        else:
            notes.append(f"Pays « {args['pays']} » non pris en charge.")
    return c, libelles, notes, kind, sexe


def _nom_filtre(con, c, libelles, kind, sexe, eviter=None):
    marques = dict(F.labels(con, "brand"), **libelles.get("brand", {}))
    noms = [marques.get(b, "") for b in c["brand"][:2]]
    morceaux = [" + ".join(n for n in noms if n) or c["search_text"].capitalize(), kind, sexe or ""]
    nom = " · ".join(m for m in morceaux if m)[:55] or F.default_name(c)
    return F._free_name(con, nom, {eviter} if eviter else set())


def _decrire(con, c, libelles):
    lignes = []
    pastilles = F.pills(con, c, {"labels": libelles})
    noms = {"brand": "Marque", "catalog": "Catégorie", "size": "Taille", "status": "État", "color": "Couleur",
            "texte": "Mots-clés", "pays": "Pays", "extra": "Autres critères"}
    for cle, texte in pastilles:
        if cle != "prix":
            lignes.append([noms.get(cle, cle), texte.split(" : ", 1)[-1]])
    if c.get("price_from") is not None:
        lignes.append(["Prix minimum", euro(c["price_from"])])
    lignes.append(["Prix maximum", euro(c["price_to"]) if c.get("price_to") is not None else "aucun"])
    return lignes


# ---------------------------------------------------------------- filtres

def filtre(con, texte, unique=True):
    """Retrouve un filtre par nom exact, approché ou par marque."""
    rows = con.execute("SELECT * FROM trackers WHERE " + T.FILTER_SQL + " ORDER BY name COLLATE NOCASE").fetchall()
    q = plain(str(texte or ""))
    if not q:
        raise Refus("Quel filtre ? " + ("Les filtres existants : " + ", ".join(r["name"] for r in rows[:25]) if rows else "Aucun filtre."))
    exact = [r for r in rows if plain(r["name"]) == q]
    mots = [w for w in q.split() if w not in ("filtre", "le", "la", "les", "de", "du", "mon", "ma", "pour", "sur")]
    large = exact or [r for r in rows if mots and all(w in plain(r["name"]).split() for w in mots)] \
        or [r for r in rows if mots and " ".join(mots) in plain(r["name"])]
    if not large:
        proche = get_close_matches(" ".join(mots), [plain(r["name"]) for r in rows], 1, .72)
        large = [r for r in rows if proche and plain(r["name"]) == proche[0]]
    if not large:
        raise Refus(f"Aucun filtre ne correspond à « {texte} ». Filtres existants : " + ", ".join(r["name"] for r in rows[:25]))
    if unique and len(large) > 1:
        raise Refus("Plusieurs filtres correspondent : " + ", ".join(r["name"] for r in large[:8]) + ". Demande lequel.")
    return large[0] if unique else large


def _brouillon(m, cid, texte):
    """Proposition de filtre encore modifiable : la dernière, ou celle qui porte ce nom."""
    attente = M.en_attente(m, cid, ("filtre_creer", "filtre_modifier"))
    q = plain(str(texte or ""))
    for a in attente:
        noms = {plain(a["charge"]["data"]["name"]), plain(a["charge"].get("nom") or "")}
        if not q or q in noms or q in ("brouillon", "ce filtre", "celui ci", "le dernier") or any(q in n for n in noms if n):
            return a
    return None


def preparer_filtre(con, cfg, m, cid, args):
    c, libelles, notes, kind, sexe = criteres(con, args)
    nom = str(args.get("nom") or "").strip()[:60] or _nom_filtre(con, c, libelles, kind, sexe)
    actif = args.get("actif", True) is not False
    if actif and cfg.get("purchase_enabled"):
        actif = False
        notes.append("L’achat automatique est activé : le filtre sera créé en pause.")
    data = dict(name=nom, folder=str(args.get("dossier") or "").strip()[:40], criteria=c, active=actif, live=True,
                bot_vtools=False, bot_kops=False, meta={"labels": libelles, "source": "copilote"})
    erreurs = F.validate(con, data)
    if any("existe déjà" in e for e in erreurs):
        data["name"] = F._free_name(con, nom, set())
        erreurs = F.validate(con, data)
    if erreurs:
        raise Refus(" ".join(erreurs))
    if c["price_to"] is None and len(c["brand"]) == 1:
        nom_marque = plain(libelles.get("brand", {}).get(c["brand"][0], ""))
        rows = [r for r in D.marche(con, cfg) if plain(r["marque"]) == nom_marque and r["achat"] and (not kind or r["type"] == kind) and (not sexe or r["public"] in ("", sexe))]
        if rows:
            r = max(rows, key=lambda r: r["ventes"])
            c["price_to"] = float(r["achat"])
            notes.append(f"Maximum de {euro(r['achat'])} proposé d’après {r['ventes']} ventes détectées ({r['nom']}). Change-le si besoin.")
    if c["price_to"] is None:
        notes.append("Aucun prix maximum : précise un plafond pour éviter les annonces trop chères.")
    double = [r["name"] for r in con.execute("SELECT name,url FROM trackers WHERE " + T.FILTER_SQL)
              if c["brand"] and set(c["brand"]) == set(F.criteria_from_url(r["url"])["brand"])]
    if double:
        notes.append("Même marque déjà surveillée par : " + ", ".join(double[:3]) + ".")
    ancien = M.en_attente(m, cid, ("filtre_creer",))
    remplace = ancien[0]["id"] if ancien and ancien[0]["charge"]["data"]["name"] == data["name"] else None
    vue = apercu(f"Créer le filtre « {data['name']} »", _decrire(con, c, libelles) + (
        [["Dossier", data["folder"]]] if data["folder"] else []) + [["État", "actif" if actif else "en pause"]],
        notes, "Créer le filtre", lien=lien_filtre(data))
    return M.proposer(m, cid, "filtre_creer", dict(data=data), vue, remplace), vue


def lien_filtre(data):
    """Éditeur prérempli pour ajuster à la main avant de créer."""
    c = data["criteria"]
    noms = data.get("meta", {}).get("labels", {}).get("brand", {})
    if len(c["brand"]) > 1 or c["size"] or c["status"] or c["color"]:
        return None
    q = dict(discover=data["name"], niche_query=c["search_text"])
    if c["brand"]:
        q.update(brand_id=c["brand"][0], niche_brand=noms.get(c["brand"][0], ""))
    if c["catalog"]:
        q["niche_catalog"] = ",".join(c["catalog"])
    if c.get("price_to"):
        q["niche_max"] = int(c["price_to"])
    return "/filters/new?" + urlencode(q)


def preparer_modif_filtre(con, cfg, m, cid, args):
    cible = args.get("filtre") or args.get("nom")
    changement = {k: v for k, v in args.items() if k not in ("filtre", "nom") and v is not None}
    b = _brouillon(m, cid, cible)
    exact = None
    if cible:
        try:
            exact = filtre(con, cible)
        except Refus:
            if not b:
                raise
    if b and (not exact or plain(b["charge"]["data"]["name"]) == plain(str(cible)) or b["charge"].get("nom") == exact["name"]):
        data = json.loads(json.dumps(b["charge"]["data"]))
        avant, nom, rev, genre, remplace = data["criteria"], b["charge"].get("nom"), b["charge"].get("rev"), b["genre"], b["id"]
        if nom:
            avant = F.criteria_from_url(F.get(con, nom)["url"])
    else:
        row = exact
        if row is None:
            raise Refus("Quel filtre faut-il modifier ?")
        nom, rev, genre, remplace = row["name"], row["rev"] or 1, "filtre_modifier", None
        avant = F.criteria_from_url(row["url"])
        data = dict(name=nom, folder=row["folder"] or "", criteria=avant, active=bool(row["active"]), live=bool(row["live"]),
                    bot_vtools=bool(row["bot_vtools"]), bot_kops=bool(row["bot_kops"]), meta=F.meta_of(row))
    c, libelles, notes, kind, sexe = criteres(con, changement, data["criteria"])
    for k, v in libelles.items():
        data["meta"].setdefault("labels", {}).setdefault(k, {}).update(v)
    data["criteria"] = c
    if args.get("nouveau_nom"):
        data["name"] = str(args["nouveau_nom"]).strip()[:60]
    if args.get("dossier") is not None:
        data["folder"] = str(args["dossier"]).strip()[:40]
    if args.get("actif") is not None:
        if args["actif"] and cfg.get("purchase_enabled"):
            raise Refus("L’achat automatique est activé. Réactive ce filtre depuis sa fiche après avoir vérifié les règles.")
        data["active"] = bool(args["actif"])
    erreurs = F.validate(con, data, nom)
    if erreurs:
        raise Refus(" ".join(erreurs))
    tous = data["meta"].get("labels", {})
    if genre == "filtre_creer":
        vue = apercu(f"Créer le filtre « {data['name']} »", _decrire(con, c, tous) + (
            [["Dossier", data["folder"]]] if data["folder"] else []) + [["État", "actif" if data["active"] else "en pause"]],
            notes, "Créer le filtre", lien=lien_filtre(data))
        return M.proposer(m, cid, genre, dict(data=data), vue, remplace), vue
    row = F.get(con, nom)
    a, z = dict(_decrire(con, avant, F.meta_of(row).get("labels", {}))), dict(_decrire(con, c, tous))
    lignes = [[k, a.get(k, "aucun"), z.get(k, "aucun")] for k in dict.fromkeys([*a, *z]) if a.get(k) != z.get(k)]
    for libelle, x, y in (("Nom", nom, data["name"]), ("Dossier", row["folder"] or "aucun", data["folder"] or "aucun"),
                          ("État", "actif" if row["active"] else "en pause", "actif" if data["active"] else "en pause")):
        if x != y:
            lignes.append([libelle, x, y])
    if not lignes:
        raise Refus(f"« {nom} » a déjà ces réglages. " + " · ".join(f"{k} : {v}" for k, v in a.items()))
    vue = apercu(f"Modifier le filtre « {nom} »", lignes, notes, "Appliquer")
    return M.proposer(m, cid, genre, dict(nom=nom, rev=rev, data=data), vue, remplace), vue


def preparer_etat_filtres(con, cfg, m, cid, noms, action, nouveau=None):
    noms = _liste(noms) if not isinstance(noms, list) else noms
    if not noms:
        raise Refus("Quel filtre ?")
    rows, vus = [], set()
    for n in noms:
        for r in ([filtre(con, n)] if plain(str(n)) not in ("tous", "tout") else
                  con.execute("SELECT * FROM trackers WHERE " + T.FILTER_SQL).fetchall()):
            if r["name"] not in vus:
                vus.add(r["name"])
                rows.append(r)
    if action == "supprimer":
        lignes = [[r["name"], f"{con.execute('SELECT count(*) FROM items WHERE tracker=?', (r['name'],)).fetchone()[0]} annonces suivies"]
                  for r in rows]
        vue = apercu("Supprimer " + (f"le filtre « {rows[0]['name']} »" if len(rows) == 1 else f"{len(rows)} filtres"), lignes,
                     ["Suppression définitive, avec tout l’historique de ventes du filtre. Une mise en pause conserve cet historique."],
                     "Supprimer définitivement", True)
        return M.proposer(m, cid, "filtre_supprimer", dict(noms=[r["name"] for r in rows]), vue), vue
    if action == "dupliquer":
        r = rows[0]
        nom = F._free_name(con, str(nouveau or f"{r['name']} (copie)")[:60], set())
        vue = apercu(f"Dupliquer « {r['name']} »", [["Copie", nom], ["État", "en pause"]],
                     ["La copie est créée en pause pour que tu puisses l’ajuster."], "Dupliquer")
        return M.proposer(m, cid, "filtre_dupliquer", dict(nom=r["name"], nouveau=nom), vue), vue
    activer = action == "activer"
    if activer and cfg.get("purchase_enabled"):
        raise Refus("L’achat automatique est activé. Réactive ce filtre depuis sa fiche après avoir vérifié les règles.")
    change = [r for r in rows if bool(r["active"]) != activer]
    if not change:
        raise Refus(", ".join(r["name"] for r in rows) + (" est déjà actif." if activer else " est déjà en pause."))
    vue = apercu(("Activer " if activer else "Mettre en pause ") + (f"« {change[0]['name']} »" if len(change) == 1 else f"{len(change)} filtres"),
                 [[r["name"], "actif" if r["active"] else "en pause", "actif" if activer else "en pause"] for r in change],
                 bouton="Activer" if activer else "Mettre en pause")
    return M.proposer(m, cid, "filtre_etat", dict(actif=activer, filtres=[[r["name"], r["rev"] or 1] for r in change]), vue), vue


# ---------------------------------------------------------------- carnet

def article(con, texte, statut=None):
    """Retrouve un article du carnet. Refus explicite s'il y a plusieurs candidats."""
    items = carnet.items(con)
    direct = next((i for i in items if i["id"] == texte), None)
    if direct:
        return direct
    # « Veste Barbour (acheté 43 € le 2026-12-26) » : le nom d'abord, le prix ne sert qu'à départager.
    brut = str(texte or "")
    prix = {float(v.replace(",", ".")) for v in re.findall(r"(\d+(?:[.,]\d+)?)\s*(?:€|euros?)", brut)}
    texte = re.split(r"\s*\(|\s+(?:achetée?s?|payée?s?|à \d)", brut, flags=re.I)[0] or brut
    if statut == "stock":
        items = [i for i in items if i["status"] != "vendu"]
    elif statut == "vendu":
        items = [i for i in items if i["status"] == "vendu"]
    vides = set("le la les un une des de du d l mon ma mes cette ce cet article piece en et avec pour a au veste blouson".split())
    q = [w for w in plain(str(texte or "")).split() if w not in vides]
    tous = [w for w in plain(str(texte or "")).split() if w not in ("le", "la", "les", "un", "une", "ma", "mon", "de", "du", "en")]
    if not tous:
        raise Refus("Quel article ? Donne quelques mots de son nom.")
    notes = []
    for i in items:
        mots = set(plain(i["name"] + " " + (i.get("brand") or "") + " " + D.famille(i)).split())
        def present(w):
            return any(w == x or (len(w) > 4 and (x.startswith(w.rstrip("s")) or get_close_matches(w, [x], 1, .84))) for x in mots)
        cles = sum(present(w) for w in q)
        if (q and cles == len(q)) or (not q and all(present(w) for w in tous)):
            notes.append((sum(present(w) for w in tous), i))
    if not notes:
        proches = [i["name"] for i in items if any(w in plain(i["name"]) for w in q)][:6]
        raise Refus(f"Aucun article « {texte} » dans " + ("le stock" if statut == "stock" else "le carnet") + "." +
                    (" Articles proches : " + ", ".join(proches) + "." if proches else ""))
    meilleur = max(n for n, _ in notes)
    bons = [i for n, i in notes if n == meilleur]
    exacts = [i for i in bons if plain(i["name"]) == plain(texte)]
    bons = exacts or bons
    bons = [i for i in bons if i["buy_price"] in prix] or bons
    if len(bons) > 1:
        raise Refus("Plusieurs articles correspondent. Demande à l’utilisateur lequel : " + " ; ".join(
            f"{i['name']} (acheté {euro(i['buy_price'])} le {i['added_at']})" for i in bons[:6]), [(f"{i['name']} · {euro(i['buy_price'])} · {i['added_at'][8:]}/{i['added_at'][5:7]}", i["id"], i["name"]) for i in bons[:6]])
    return bons[0]


def _entree(i):
    return dict(name=i["name"], buy_price=i["buy_price"], buy_unknown="1" if i["buy_unknown"] else "", sale_price=i["sale_price"],
                status=i["status"], added_at=i["added_at"], sold_at=i["sold_at"], fees=i["fees"], boost_mode=i["boost_mode"],
                boost_paid=i["boost_paid"], note=i["note"], brand=i.get("brand"), category=i.get("category"))


def _date(v, defaut=None):
    if not v:
        return defaut
    d = D.jour(v)
    if not d:
        raise Refus(f"Date « {v} » non comprise. Demande le jour exact.")
    if d > D.aujourd_hui():
        raise Refus("Cette date est dans le futur.")
    return d.isoformat()


def _gain(e):
    i = dict(e, buy_unknown=bool(e.get("buy_unknown")), status="vendu" if e.get("sale_price") is not None else e.get("status"),
             fees=e.get("fees") or 0, boost_mode=e.get("boost_mode") or "aucun")
    return carnet.profit(i)


def _lignes_vente(e):
    gain = _gain(e)
    lignes = [["Vendu", f"{euro(e['sale_price'])} le {e['sold_at'][8:]}/{e['sold_at'][5:7]}/{e['sold_at'][:4]}"],
              ["Coût d’achat", euro(e["buy_price"]) if not e.get("buy_unknown") else "inconnu"]]
    boost = carnet.boost_cost(dict(e, status="vendu"))
    if e.get("fees"):
        lignes.append(["Frais de vente", euro(e["fees"])])
    if boost:
        lignes.append(["Boost" + (" estimé" if e["boost_mode"] == "estime" else ""), euro(boost)])
    lignes.append(["Bénéfice", euro(gain, True) if gain is not None else "inconnu (coût d’achat manquant)"])
    return lignes


def preparer_ajout(con, cfg, m, cid, args):
    nom = " ".join(str(args.get("nom") or "").split())[:200]
    if not nom:
        raise Refus("Quel est l’article acheté ?")
    prix, port = montant(args.get("prix_achat"), "Le prix d’achat"), montant(args.get("livraison"), "La livraison") or 0
    autres = montant(args.get("autres_frais"), "Les frais") or 0
    if prix is None and not args.get("prix_inconnu"):
        raise Refus("Combien l’article a-t-il coûté ?")
    marque = trouver_marque(con, args.get("marque")) if args.get("marque") else None
    e = dict(name=nom[:1].upper() + nom[1:], buy_price=None if prix is None else round(prix + port + autres, 2),
             buy_unknown="1" if prix is None else "", sale_price=montant(args.get("prix_vente"), "Le prix de vente"),
             status={"en ligne": "en_ligne", "en_ligne": "en_ligne"}.get(str(args.get("statut") or "").replace("_", " "), "a_publier"),
             added_at=_date(args.get("date_achat"), carnet.today()), sold_at=None, fees=montant(args.get("frais_vente"), "Les frais"),
             boost_mode="aucun", boost_paid=None, brand=marque[1] if marque else (args.get("marque") or None),
             category=type_piece(args.get("type") or nom), note=None)
    if port or autres:
        e["note"] = f"Prix {euro(prix)}" + (f" + livraison {euro(port)}" if port else "") + (f" + frais {euro(autres)}" if autres else "")
    if e["sale_price"] is not None:
        e["sold_at"] = _date(args.get("date_vente"), carnet.today())
        e["status"] = "vendu"
    return _proposer_ajout(m, cid, e, args)


def _proposer_ajout(m, cid, e, args=None, remplace=None):
    carnet_ok(e)
    j = e["added_at"]
    lignes = [["Coût total", euro(e["buy_price"]) + (f" ({e['note'].lower()})" if e.get("note") else "") if not e["buy_unknown"] else "inconnu"],
              ["Date d’achat", f"{j[8:]}/{j[5:7]}/{j[:4]}"]]
    if e.get("brand"):
        lignes.append(["Marque", e["brand"]])
    if e.get("category"):
        lignes.append(["Type", e["category"]])
    if e["sale_price"] is not None:
        lignes += [l for l in _lignes_vente(e) if l[0] != "Coût d’achat"]
    else:
        lignes.append(["Statut", carnet.STATUSES[e["status"]]])
    vue = apercu(f"Ajouter « {e['name']} » au carnet", lignes, bouton="Ajouter au carnet")
    return M.proposer(m, cid, "article_ajouter", dict(entree=e), vue, remplace), vue


def carnet_ok(e):
    try:
        carnet.validate_entry({k: ("" if v is None else str(v) if not isinstance(v, str) else v) for k, v in e.items()})
    except ValueError as err:
        raise Refus(str(err)) from None


def _ajout_en_attente(m, cid, texte):
    q = [w for w in plain(str(texte or "")).split() if len(w) > 2]
    for a in M.en_attente(m, cid, ("article_ajouter",)):
        nom = plain(a["charge"]["entree"]["name"])
        if not q or any(w in nom for w in q):
            return a
    return None


def _vendre(e, args):
    prix = montant(args.get("prix_vente"), "Le prix de vente")
    if prix is None:
        raise Refus("À quel prix l’article a-t-il été vendu ?")
    e.update(sale_price=prix, status="vendu", sold_at=_date(args.get("date_vente") or args.get("date"), carnet.today()))
    if args.get("frais_vente") is not None:
        e["fees"] = montant(args["frais_vente"], "Les frais")
    boost = montant(args.get("boost"), "Le boost")
    if boost is not None:
        e.update(boost_mode="reel" if boost else "aucun", boost_paid=boost or None)


def preparer_vente(con, cfg, m, cid, args):
    attente = _ajout_en_attente(m, cid, args.get("article"))
    if attente:
        e = dict(attente["charge"]["entree"])
        _vendre(e, args)
        return _proposer_ajout(m, cid, e, remplace=attente["id"])
    i = article(con, args.get("article"), "stock")
    e = _entree(i)
    _vendre(e, args)
    carnet_ok(e)
    vue = apercu(f"Enregistrer la vente de « {i['name']} »", _lignes_vente(e),
                 [] if carnet.boost_cost(dict(e, status="vendu")) else ["Aucun boost compté. Dis-moi si tu en as payé un."],
                 "Enregistrer la vente")
    return M.proposer(m, cid, "article_vendre", dict(id=i["id"], maj=i["updated_at"], entree=e, nom=i["name"]), vue), vue


def preparer_modif_article(con, cfg, m, cid, args):
    attente = _ajout_en_attente(m, cid, args.get("article"))
    if attente:
        e, i, avant = dict(attente["charge"]["entree"]), None, None
    else:
        i = article(con, args.get("article"))
        e = _entree(i)
        avant = dict(e)
    if args.get("nouveau_nom"):
        e["name"] = str(args["nouveau_nom"]).strip()[:200]
    if args.get("prix_achat") is not None:
        e.update(buy_price=round(montant(args["prix_achat"], "Le prix d’achat") + (montant(args.get("livraison")) or 0), 2), buy_unknown="")
    elif args.get("livraison") is not None:
        e.update(buy_price=round((e["buy_price"] or 0) + montant(args["livraison"]), 2))
    if args.get("statut"):
        s = {"en ligne": "en_ligne", "a publier": "a_publier", "publie": "en_ligne", "vendu": "vendu"}.get(plain(str(args["statut"])).replace("_", " "))
        if not s:
            raise Refus("Statut possible : à publier ou en ligne. Pour une vente, donne le prix.")
        if s == "vendu" and e["sale_price"] is None and args.get("prix_vente") is None:
            raise Refus("À quel prix l’article a-t-il été vendu ?")
        if s != "vendu":
            e.update(status=s, sale_price=None, sold_at=None)
    if args.get("prix_vente") is not None:
        _vendre(e, args)
    for cle, champ in (("date_achat", "added_at"), ("date_vente", "sold_at")):
        if args.get(cle) and (cle != "date_vente" or e["sale_price"] is not None):
            e[champ] = _date(args[cle])
    if args.get("frais_vente") is not None:
        e["fees"] = montant(args["frais_vente"], "Les frais")
    if args.get("boost") is not None:
        b = montant(args["boost"], "Le boost")
        e.update(boost_mode="reel" if b else "aucun", boost_paid=b or None)
    for cle, champ in (("marque", "brand"), ("type", "category"), ("note", "note")):
        if args.get(cle) is not None:
            e[champ] = str(args[cle]).strip() or None
    carnet_ok(e)
    if attente:
        return _proposer_ajout(m, cid, e, remplace=attente["id"])
    noms = dict(name="Nom", buy_price="Coût d’achat", sale_price="Prix de vente", status="Statut", added_at="Date d’achat",
                sold_at="Date de vente", fees="Frais", boost_paid="Boost payé", boost_mode="Boost", note="Note", brand="Marque", category="Type")
    def lire(k, v):
        if v in (None, ""):
            return "aucun"
        return euro(v) if k in ("buy_price", "sale_price", "fees", "boost_paid") else carnet.STATUSES.get(v, str(v))
    lignes = [[noms[k], lire(k, avant[k]), lire(k, e[k])] for k in noms if avant[k] != e[k]]
    if not lignes:
        raise Refus(f"« {i['name']} » contient déjà ces informations. Que faut-il changer ?")
    g0, g1 = _gain(avant), _gain(e)
    if g0 != g1:
        lignes.append(["Bénéfice", euro(g0, True) if g0 is not None else "aucun", euro(g1, True) if g1 is not None else "aucun"])
    vue = apercu(f"Modifier « {i['name']} »", lignes, bouton="Appliquer")
    return M.proposer(m, cid, "article_modifier", dict(id=i["id"], maj=i["updated_at"], entree=e, nom=i["name"]), vue), vue


def preparer_suppression_article(con, cfg, m, cid, args):
    attente = _ajout_en_attente(m, cid, args.get("article"))
    if attente and M.reserver(m, attente["id"], "attente", "annulee"):
        raise Refus("La proposition d’ajout a été retirée. Rien n’avait été enregistré.")
    i = article(con, args.get("article"))
    vue = apercu(f"Supprimer « {i['name']} » du carnet", [["Coût d’achat", euro(i["buy_price"])], ["Statut", carnet.STATUSES[i["status"]]]],
                 ["Une vente supprimée disparaît de tes bilans." if i["status"] == "vendu" else ""], "Supprimer", True)
    return M.proposer(m, cid, "article_supprimer", dict(id=i["id"], maj=i["updated_at"], nom=i["name"]), vue), vue


def preparer_virement(con, cfg, m, cid, args):
    somme = montant(args.get("montant"), "Le montant")
    if args.get("action") == "ajouter":
        if not somme:
            raise Refus("Quel est le montant du virement ?")
        d = _date(args.get("date"), carnet.today())
        recu = _date(args.get("recu_le")) if args.get("recu_le") else None
        vue = apercu("Ajouter un virement", [["Montant", euro(somme)], ["Date", d], ["Reçu", recu or "en attente"]],
                     ["Écriture dans ton carnet uniquement. Aucun argent n’est déplacé."], "Ajouter")
        return M.proposer(m, cid, "virement_ajouter", dict(data=dict(amount=somme, date=d, received_at=recu, note=args.get("note"))), vue), vue
    attente = [t for t in carnet.transfers(con) if not t["received_at"]]
    choix = [t for t in attente if not somme or abs(t["amount"] - somme) < .01]
    if len(choix) != 1:
        if not attente:
            raise Refus("Aucun virement en attente.")
        raise Refus("Quel virement ? En attente : " + " ; ".join(f"{euro(t['amount'])} du {t['date']}" for t in attente[:10]))
    t = choix[0]
    d = _date(args.get("recu_le") or args.get("date"), carnet.today())
    vue = apercu(f"Marquer reçu le virement de {euro(t['amount'])}", [["Demandé le", t["date"]], ["Reçu le", d]], bouton="Marquer reçu")
    return M.proposer(m, cid, "virement_recu", dict(id=t["id"], date=d, montant=t["amount"]), vue), vue


# ---------------------------------------------------------------- opportunités, réglages

def preparer_scan(con, cfg, m, cid, args):
    import scans as S
    c, _, notes, kind, sexe = criteres(con, args)
    regions = {"france": "france", "europe": "europe"}
    crit = {k: c[k] for k in ("search_text", "catalog", "brand", "status", "price_from", "price_to")}
    crit.update(domains=list(S.REGIONS[regions.get(plain(str(args.get("zone") or "")), "ouest")][1]), extra=[])
    erreurs = S.validate(crit)
    if erreurs:
        raise Refus(" ".join(erreurs))
    titre = str(args.get("nom") or "").strip() or S.default_title(con, crit)
    if not cfg.get("scans_actifs"):
        notes.append("La collecte des scans est arrêtée dans tes réglages : le scan sera enregistré et démarrera quand tu l’activeras.")
    vue = apercu(f"Lancer le scan « {titre} »", _decrire(con, c, {}) + [["Zone", S.region_of(crit["domains"])[1]]], notes, "Créer le scan")
    return M.proposer(m, cid, "scan_creer", dict(criteres=crit, titre=titre), vue), vue


def preparer_suivi_vendeur(con, cfg, m, cid, texte):
    import scans as S
    try:
        r = con.execute("SELECT id,login FROM mk_sellers WHERE login=? COLLATE NOCASE", (str(texte).lstrip("@"),)).fetchone()
        sid, login, domaine = (r["id"], r["login"], "www.vinted.fr") if r else S.parse_profile(str(texte), con)
    except ValueError as e:
        raise Refus(str(e)) from None
    vue = apercu(f"Suivre le vendeur {login or sid}", [["Suivi", "nouvelles annonces et baisses de prix"]],
                 ["" if cfg.get("scans_actifs") else "La collecte des scans et des vendeurs suivis est arrêtée dans tes réglages."], "Suivre")
    return M.proposer(m, cid, "vendeur_suivre", dict(id=sid, login=login, domaine=domaine), vue), vue


def preparer_favori(con, cfg, m, cid, args):
    import scans as S
    nom = str(args.get("nom") or "").strip()
    if not nom:
        raise Refus("Que faut-il mettre en favori ?")
    existants = [f for f in S.fav_list(con) if plain(nom) in plain(f["label"])]
    if args.get("action") == "retirer":
        if len(existants) != 1:
            raise Refus("Quel favori ? " + (", ".join(f["label"] for f in existants[:8]) or "Aucun ne correspond."))
        f = existants[0]
        vue = apercu(f"Retirer « {f['label']} » des favoris", bouton="Retirer")
        return M.proposer(m, cid, "favori", dict(retirer=dict(f)), vue), vue
    r = con.execute("SELECT id,login FROM mk_sellers WHERE login=? COLLATE NOCASE", (nom.lstrip("@"),)).fetchone()
    if r:
        charge = dict(kind="vendeur", key=str(r["id"]), label=r["login"], data={})
    else:
        ligne = next((x for x in D.marche(con, cfg) if plain(x["nom"]) == plain(nom) or plain(x["marque"]) == plain(nom)), None)
        libelle = ligne["nom"] if ligne else nom
        charge = dict(kind="niche", key="copilote|" + plain(libelle), label=libelle,
                      data=dict(sub=f"{ligne['ventes']} ventes détectées sur 30 jours" if ligne else "Ajouté par le Copilote",
                                brand=ligne["marque"] if ligne else nom))
    charge["folder"] = str(args.get("dossier") or "").strip()[:40]
    vue = apercu(f"Ajouter « {charge['label']} » aux favoris", [["Dossier", charge["folder"]]] if charge["folder"] else [], bouton="Ajouter")
    return M.proposer(m, cid, "favori", dict(ajouter=charge), vue), vue


# clé : (libellé, type, minimum, maximum)
REGLAGES = {
    "notifications": ("Notifications", bool, 0, 1),
    "notif_mac": ("Annonces notifiées", ("toutes", "affaires", "aucune"), 0, 0),
    "niche_livraison_eur": ("Livraison estimée (€)", float, 0, 100),
    "frais_protection_pct": ("Protection acheteur (%)", float, 0, 100),
    "frais_protection_fixe": ("Protection fixe (€)", float, 0, 100),
    "alerte_marge_min_eur": ("Marge minimum (€)", float, 15, 10000),
    "alerte_marge_min_pct": ("Rendement minimum (%)", float, 25, 100),
    "opportunite_prix_min": ("Prix minimum des opportunités (€)", float, 0, 1000),
    "scans_actifs": ("Collecte des scans et vendeurs suivis", bool, 0, 1),
}


def preparer_reglage(con, cfg, m, cid, cle, valeur):
    if cle not in REGLAGES:
        raise Refus("Réglages modifiables ici : " + ", ".join(f"{k} ({v[0]})" for k, v in REGLAGES.items()) + ". Le reste se change dans la page Réglages.")
    nom, type_, lo, hi = REGLAGES[cle]
    if type_ is bool:
        v = valeur if isinstance(valeur, bool) else plain(str(valeur)) in ("oui", "true", "1", "actif", "active", "activer", "activees", "on")
        lire = lambda x: "activé" if x else "coupé"
    elif isinstance(type_, tuple):
        v = plain(str(valeur))
        if v not in type_:
            raise Refus(f"Valeurs possibles : {', '.join(type_)}.")
        lire = str
    else:
        v = montant(valeur, nom)
        if v is None or not lo <= v <= hi:
            raise Refus(f"{nom} doit être entre {lo} et {hi}.")
        lire = D.nombre
    ancien = cfg.get(cle, T.DEFAULT_CONFIG.get(cle, False if type_ is bool else type_[0] if isinstance(type_, tuple) else 0))
    if ancien == v:
        raise Refus(f"{nom} : déjà réglé sur {lire(v)}.")
    alertes = ["Le flux direct continue de tourner."] if cle == "notifications" and not v else []
    if cle == "scans_actifs" and v:
        alertes = ["Cela ajoute des requêtes régulières vers Vinted."]
    vue = apercu(f"Changer le réglage « {nom} »", [[nom, lire(ancien), lire(v)]], alertes, "Appliquer")
    return M.proposer(m, cid, "reglages", dict(valeurs={cle: v}, avant={cle: ancien}, nom=nom), vue), vue


def preparer_avis_marque(con, cfg, m, cid, marque, avis):
    import pepites as P
    r = con.execute("SELECT key,name FROM pep_brands WHERE key=?", (P.norm(marque),)).fetchone()
    if not r:
        raise Refus(f"« {marque} » n’est pas dans les marques étudiées.")
    exclure = avis == "exclure"
    vue = apercu(("Exclure « " if exclure else "Prendre en référence « ") + r["name"] + " »", [],
                 ["Elle ne sera plus proposée et ses vendeurs compteront moins." if exclure else
                  "Ses vendeurs serviront à découvrir d’autres marques."], "Exclure" if exclure else "Ajouter")
    return M.proposer(m, cid, "marque_avis", dict(cle=r["key"], nom=r["name"], avis=avis), vue), vue


# ---------------------------------------------------------------- exécution

def _photo_filtre(con, nom):
    r = F.get(con, nom)
    return dict(r) if r else None


def _executer(con, cfg, genre, c):
    """(message, retour arrière). Lève Refus si l'état a changé depuis l'aperçu."""
    if genre == "filtre_creer":
        data = c["data"]
        erreurs = F.validate(con, data)
        if erreurs:
            raise Refus(" ".join(erreurs))
        if data["active"] and cfg.get("purchase_enabled"):
            data = dict(data, active=False)
        nom = F.save(con, data)
        _reveiller()
        return f"Filtre « {nom} » créé" + ("." if data["active"] else ", en pause."), dict(genre=genre, nom=nom, rev=1)
    if genre == "filtre_modifier":
        avant = _photo_filtre(con, c["nom"])
        if not avant or (avant["rev"] or 1) != c["rev"]:
            raise Refus("Ce filtre a changé depuis l’aperçu. Redemande la modification.")
        erreurs = F.validate(con, c["data"], c["nom"])
        if erreurs:
            raise Refus(" ".join(erreurs))
        nom = F.save(con, c["data"], c["nom"])
        _reveiller()
        return f"Filtre « {nom} » modifié.", dict(genre=genre, nom=nom, rev=F.get(con, nom)["rev"], avant=avant)
    if genre == "filtre_etat":
        if c["actif"] and cfg.get("purchase_enabled"):
            raise Refus("L’achat automatique est activé. Vérifie les règles avant de réactiver un filtre.")
        faits = []
        for nom, rev in c["filtres"]:
            n = con.execute("""UPDATE trackers SET active=?,rev=coalesce(rev,1)+1,updated_at=? WHERE name=?
                AND coalesce(rev,1)=? AND coalesce(active,1)<>?""", (int(c["actif"]), T.iso(T.now()), nom, rev, int(c["actif"]))).rowcount
            if n:
                faits.append([nom, rev + 1])
        con.commit()
        if not faits:
            raise Refus("Ces filtres ont changé depuis l’aperçu.")
        _reveiller()
        return ", ".join(n for n, _ in faits) + (" : surveillance activée." if c["actif"] else " : surveillance en pause."), \
            dict(genre=genre, actif=not c["actif"], filtres=faits)
    if genre == "filtre_dupliquer":
        r = F.get(con, c["nom"])
        if not r or F.get(con, c["nouveau"]):
            raise Refus("Le filtre d’origine a changé ou la copie existe déjà.")
        F.save(con, dict(name=c["nouveau"], folder=r["folder"] or "", criteria=F.criteria_from_url(r["url"]), active=False,
                         live=bool(r["live"]), bot_vtools=bool(r["bot_vtools"]), bot_kops=bool(r["bot_kops"]), meta=F.meta_of(r)))
        return f"Copie « {c['nouveau']} » créée, en pause.", dict(genre="filtre_creer", nom=c["nouveau"], rev=1)
    if genre == "filtre_supprimer":
        for nom in c["noms"]:
            if F.get(con, nom):
                F.delete(con, nom)
        return "Supprimé : " + ", ".join(c["noms"]) + ".", None
    if genre == "article_ajouter":
        carnet_ok(c["entree"])
        iid = carnet.save_item(con, c["entree"])
        i = _article_id(con, iid)
        gain = carnet.profit(i)
        return f"« {i['name']} » ajouté" + (f", vendu avec {euro(gain)} de bénéfice." if gain is not None else " au stock."), \
            dict(genre=genre, id=iid, maj=i["updated_at"])
    if genre in ("article_modifier", "article_vendre"):
        avant = _article_id(con, c["id"])
        if not avant or avant["updated_at"] != c["maj"]:
            raise Refus("Cet article a changé depuis l’aperçu. Redemande la modification.")
        carnet.save_item(con, c["entree"], c["id"])
        i = _article_id(con, c["id"])
        gain = carnet.profit(i)
        texte = f"Vente enregistrée : {euro(i['sale_price'])}" + (f", {euro(gain)} de bénéfice." if gain is not None else ".") \
            if genre == "article_vendre" else f"« {i['name']} » modifié."
        return texte, dict(genre=genre, id=c["id"], maj=i["updated_at"], avant=avant)
    if genre == "article_supprimer":
        avant = _article_id(con, c["id"])
        if not avant or avant["updated_at"] != c["maj"]:
            raise Refus("Cet article a changé depuis l’aperçu.")
        carnet.delete_item(con, c["id"])
        return f"« {c['nom']} » supprimé du carnet.", dict(genre=genre, avant=avant)
    if genre == "virement_ajouter":
        connus = {t["id"] for t in carnet.transfers(con)}
        carnet.save_transfer(con, c["data"])
        nouveau = next(t["id"] for t in carnet.transfers(con) if t["id"] not in connus)
        return f"Virement de {euro(c['data']['amount'])} ajouté au carnet.", dict(genre=genre, id=nouveau)
    if genre == "virement_recu":
        n = con.execute("UPDATE carnet_transfers SET received_at=? WHERE id=? AND received_at IS NULL", (c["date"], c["id"])).rowcount
        con.commit()
        if not n:
            raise Refus("Ce virement est déjà marqué reçu.")
        return f"Virement de {euro(c['montant'])} marqué reçu.", dict(genre=genre, id=c["id"])
    if genre == "scan_creer":
        import scans as S
        nom = S.create(con, c["criteres"], c["titre"])
        return f"Scan « {c['titre']} » créé.", dict(genre=genre, nom=nom)
    if genre == "vendeur_suivre":
        import scans as S
        nom, cree = S.create_trace(con, c["id"], c["login"], c["domaine"])
        return f"Vendeur {c['login'] or c['id']} suivi." if cree else "Ce vendeur est déjà suivi.", dict(genre="scan_creer", nom=nom) if cree else None
    if genre == "favori":
        import scans as S
        if c.get("retirer"):
            S.fav_delete(con, c["retirer"]["id"])
            return f"« {c['retirer']['label']} » retiré des favoris.", None
        f = c["ajouter"]
        if f["key"] in S.fav_keys(con, f["kind"]):
            raise Refus("Déjà dans tes favoris.")
        if f["folder"]:
            S.folder_create(con, f["folder"])
        S.fav_toggle(con, f["kind"], f["key"], f["label"], f["data"], f["folder"])
        return f"« {f['label']} » ajouté aux favoris.", dict(genre=genre, kind=f["kind"], key=f["key"])
    if genre == "reglages":
        valeurs = dict(c["valeurs"])
        if valeurs.get("notifications") and cfg.get("notif_mac") == "aucune":
            valeurs["notif_mac"] = "toutes"
        T.save_config(valeurs)
        return f"Réglage « {c['nom']} » enregistré.", dict(genre=genre, valeurs=c["avant"], apres=c["valeurs"])
    if genre == "marque_avis":
        import pepites as P
        nom = (P.reject if c["avis"] == "exclure" else P.add_reference)(con, c["cle"])
        if not nom:
            raise Refus("Marque introuvable.")
        return f"« {nom} » " + ("exclue des suggestions." if c["avis"] == "exclure" else "ajoutée aux références."), None
    raise Refus("Action inconnue.")


def _article_id(con, iid):
    r = con.execute("SELECT * FROM carnet_items WHERE id=?", (iid,)).fetchone()
    return dict(r) if r else None


def _reveiller():
    import sys
    for nom in ("server", "__main__"):
        reveil = getattr(sys.modules.get(nom), "WAKE", None)
        if reveil is not None:
            reveil.set()


def confirmer(con, cfg, m, aid):
    a = M.action(m, aid)
    if not a:
        return dict(ok=False, etat="inconnue", message="Proposition introuvable.")
    if a["etat"] == "faite":
        return dict(ok=True, etat="faite", message=a["resultat"], annulable=bool(a["retour"]))
    if not M.reserver(m, aid, "attente", "encours"):
        return dict(ok=False, etat=a["etat"], message="Cette proposition n’est plus d’actualité.")
    try:
        message, retour = _executer(con, cfg, a["genre"], a["charge"])
    except (Refus, ValueError) as e:
        con.rollback()
        M.conclure(m, aid, "perimee", str(e))
        return dict(ok=False, etat="perimee", message=str(e))
    except Exception:
        con.rollback()
        M.conclure(m, aid, "perimee", "Échec de l’enregistrement.")
        T.log("Copilote : échec de l’action " + a["genre"])
        return dict(ok=False, etat="perimee", message="L’enregistrement a échoué. Vérifie l’élément puis redemande.")
    D.vider()
    M.conclure(m, aid, "faite", message, retour)
    T.log("Copilote · " + message)
    return dict(ok=True, etat="faite", message=message, annulable=bool(retour))


def annuler(m, aid):
    ok = M.reserver(m, aid, "attente", "annulee")
    return dict(ok=ok, etat="annulee" if ok else (M.action(m, aid) or {}).get("etat", "inconnue"),
                message="Proposition abandonnée. Rien n’a changé." if ok else "Cette proposition n’est plus en attente.")


def _colonnes(con, table, avant, cle, valeur):
    champs = [k for k in avant if k != cle]
    con.execute(f"UPDATE {table} SET " + ",".join(k + "=?" for k in champs) + f" WHERE {cle}=?", [avant[k] for k in champs] + [valeur])


def defaire(con, cfg, m, aid):
    a = M.action(m, aid)
    r = a and a["retour"]
    if not r or not M.reserver(m, aid, "faite", "encours"):
        return dict(ok=False, etat=(a or {}).get("etat", "inconnue"), message="Cette action ne peut plus être annulée.")
    genre = r["genre"]
    change = "L’élément a été modifié depuis. Je n’annule pas, pour ne rien écraser."
    try:
        if genre in ("filtre_creer", "filtre_modifier"):
            row = F.get(con, r["nom"])
            if not row or (row["rev"] or 1) != r["rev"]:
                raise Refus(change)
            if genre == "filtre_creer":
                F.delete(con, r["nom"])
            else:
                av = r["avant"]
                if av["name"] != r["nom"]:
                    if F.get(con, av["name"]):
                        raise Refus(change)
                    for t in ("items", "bot_hits", "bot_sync"):
                        con.execute(f"UPDATE {t} SET tracker=? WHERE tracker=?", (av["name"], r["nom"]))
                    con.execute("UPDATE trackers SET name=? WHERE name=?", (av["name"], r["nom"]))
                _colonnes(con, "trackers", dict(av, rev=r["rev"] + 1), "name", av["name"])
        elif genre == "filtre_etat":
            if r["actif"] and cfg.get("purchase_enabled"):
                raise Refus("L’achat automatique est activé. Réactive le filtre depuis sa fiche.")
            for nom, rev in r["filtres"]:
                con.execute("UPDATE trackers SET active=?,rev=rev+1,updated_at=? WHERE name=? AND rev=?", (int(r["actif"]), T.iso(T.now()), nom, rev))
        elif genre == "article_ajouter":
            i = _article_id(con, r["id"])
            if not i or i["updated_at"] != r["maj"]:
                raise Refus(change)
            carnet.delete_item(con, r["id"])
        elif genre in ("article_modifier", "article_vendre"):
            i = _article_id(con, r["id"])
            if not i or i["updated_at"] != r["maj"]:
                raise Refus(change)
            _colonnes(con, "carnet_items", r["avant"], "id", r["id"])
        elif genre == "article_supprimer":
            av = r["avant"]
            con.execute(f"INSERT INTO carnet_items ({','.join(av)}) VALUES ({','.join('?' * len(av))})", list(av.values()))
        elif genre == "virement_ajouter":
            carnet.delete_transfer(con, r["id"])
        elif genre == "virement_recu":
            con.execute("UPDATE carnet_transfers SET received_at=NULL WHERE id=?", (r["id"],))
        elif genre == "scan_creer":
            import scans as S
            S.delete(con, r["nom"])
        elif genre == "favori":
            con.execute("DELETE FROM favorites WHERE kind=? AND key=?", (r["kind"], r["key"]))
        elif genre == "reglages":
            if any(cfg.get(k) != v for k, v in r["apres"].items()):
                raise Refus(change)
            T.save_config(r["valeurs"])
        con.commit()
    except (Refus, ValueError) as e:
        con.rollback()
        M.reserver(m, aid, "encours", "faite")
        return dict(ok=False, etat="faite", message=str(e))
    except Exception:
        con.rollback()
        M.reserver(m, aid, "encours", "faite")
        return dict(ok=False, etat="faite", message="L’annulation a échoué. Rien n’a été modifié.")
    D.vider()
    _reveiller()
    M.conclure(m, aid, "defaite", a["resultat"])
    T.log("Copilote · annulé : " + (a["resultat"] or ""))
    return dict(ok=True, etat="defaite", message="Annulé. L’état précédent est rétabli.")


def lien_fiche(nom):
    return "/t?name=" + quote(nom)
