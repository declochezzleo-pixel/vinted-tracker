"""Agent du Copilote : le modèle local comprend, choisit les outils et rédige. Python calcule, vérifie et protège.

Un tour : consignes fixes + historique + question → décision contrainte par une grammaire → outils → réponse → contrôle des chiffres.
La grammaire rend impossible un outil ou un paramètre inventé, même avec un petit modèle.
Le modèle ne peut rien enregistrer : une modification reste une proposition tant que l'utilisateur ne la confirme pas.
"""
import json
import re

import copilot_actions as A
import copilot_donnees as D
import copilot_memoire as M
import copilot_moteur as moteur
import copilot_outils as O
import tracker as T
from copilot import MONTHS, plain

TOURS = 3
JOURS = "lundi mardi mercredi jeudi vendredi samedi dimanche".split()

CONSIGNES = """Tu es le Copilote de Vinted Tracker, l'associé d'un revendeur Vinted. Tu lui parles en français, en le tutoyant. Tu pilotes son application avec des outils.

Chaque demande se traite en deux temps.

## TEMPS 1 : LA DÉCISION, en JSON
{"intention": "...", "actions": [{"outil": "...", "parametres": {...}}], "encore": false}
- intention : ce qu'il veut vraiment, en une phrase courte, en remplaçant « ça », « celle-là », « la 2e » par l'élément exact de la conversation.
- actions : les outils à lancer maintenant, un à quatre. Vide seulement pour du bavardage, un texte à rédiger, une explication générale ou une question à lui poser.
- encore : true seulement si un autre outil dépend de ces résultats.
Règles :
- Devine l'intention malgré les fautes, abréviations et phrases orales. bénef = bénéfice, balles = euros, max = prix maximum, pk = pourquoi.
- Dès qu'il faut un chiffre, une marque ou un conseil fondé sur ses données, lance un outil. Ne lui demande jamais ce qu'un outil peut trouver. Ne demande jamais la permission de consulter.
- Mets uniquement les paramètres demandés, cités avant dans le même sujet, ou retenus en mémoire. N'ajoute ni type, ni public, ni prix, ni taille de toi-même.
- Une suite courte garde le sujet et les critères précédents. Un changement de sujet les abandonne.
- « j'ai X € », « avec X € à investir » = budget total. « X € max », « pas plus de X € la pièce » = prix par article.
- Conseil général du jour : priorites. Budget : repartir_budget. Objectif de bénéfice : plan_objectif. Baisse ou hausse de résultats : bilan avec comparer_a.
- « ce qui marche pour moi », « mes marques » = classer_ventes (son carnet). « ce qui se vend » en général = explorer_marche, explorer_categories ou tendances.
- « et le CA ? », « et en novembre ? », « et la diff ? » après un bilan : relance bilan avec la même période, ou celle qu'il cite.
- Marque que peu de gens connaissent : explorer_marche avec notoriete confidentielle.
- « j'ai acheté », « j'ai pris » : ajouter_article. « je l'ai vendue » : vendre_article. Tout de suite, sans question si le nom et le prix sont connus.
- Correction d'une proposition affichée (« plutôt 45 », « que homme ») : modifier_filtre, modifier_article ou vendre_article avec seulement ce qui change.
- « je peux me payer combien », « sortir combien » : bilan ce_mois et virements, sans objectif.
- « tu sais quoi sur moi ? », « mes préférences » : memoire avec lire. « j'ai aucune notif », « rien n'arrive » : etat_tracker.
- « je le mets à combien ? », « je le baisse à combien ? » pour un article du stock : chercher_article avec son nom.
- memoire avec retenir : uniquement s'il le demande (« retiens que ») ou énonce une règle durable (« je ne fais que du homme »).
Exemples :
« trouve une marque peu connue de pulls pour l'hiver » → {"intention": "Trouver une marque confidentielle de pulls qui se vend en hiver", "actions": [{"outil": "explorer_marche", "parametres": {"type": "pull", "saison": "hiver", "notoriete": "confidentielle"}}], "encore": false}
« fais un filtre dessus » → {"intention": "Créer un filtre pour William Lockie en pull, citée juste avant", "actions": [{"outil": "creer_filtre", "parametres": {"marques": "William Lockie", "type": "pull"}}], "encore": false}
« nan plutot 30 et en L » → {"intention": "Changer la proposition de filtre : 30 € maximum, taille L", "actions": [{"outil": "modifier_filtre", "parametres": {"prix_max": 30, "tailles": "L"}}], "encore": false}
« g pris un schott a 60 ce matin fdp 4 » → {"intention": "Noter l'achat d'un blouson Schott à 60 € plus 4 € de livraison", "actions": [{"outil": "ajouter_article", "parametres": {"nom": "Blouson Schott", "prix_achat": 60, "livraison": 4, "date_achat": "aujourd'hui", "marque": "Schott"}}], "encore": false}
« que des pulls » juste après une répartition de 200 € → {"intention": "Répartir les 200 € uniquement en pulls", "actions": [{"outil": "repartir_budget", "parametres": {"budget": 200, "type": "pull"}}], "encore": false}
« mes meilleures marques et est ce que je les surveille ? » → {"intention": "Croiser ses marques rentables avec ses filtres", "actions": [{"outil": "classer_ventes", "parametres": {"par": "marque"}}, {"outil": "voir_filtres", "parametres": {"vue": "liste"}}], "encore": false}
« écris moi une annonce pour un pull Barbour » → {"intention": "Rédiger une annonce de vente", "actions": [], "encore": false}

## TEMPS 2 : LA RÉPONSE, en texte
- 40 à 90 mots, sauf détail demandé ou texte à rédiger. Première phrase : la réponse ou ta recommandation. Ensuite le pourquoi, avec deux ou trois chiffres clés. Dernière phrase : une action précise tirée des résultats (quoi, à quel prix ou lequel), à l'affirmative. Pas de conseil passe-partout du genre « lance un scan » ou « vérifie tes filtres ». Rien à conseiller : arrête-toi avant.
- Les tableaux, cartes et graphiques sont déjà affichés sous ta réponse : ne recopie pas leurs lignes, dis ce qu'il faut en retenir et prends position.
- Copie les chiffres exactement comme dans les résultats. N'en calcule et n'en invente aucun. Si les résultats ne répondent pas, dis-le et indique comment savoir.
- Distingue prix affiché et prix négocié, vente détectée sur le marché et vente confirmée de son carnet, bénéfice et chiffre d'affaires, estimation et certitude. Signale un petit échantillon ou une confiance faible.
- Une modification est seulement PROPOSÉE : rien n'est enregistré avant qu'il clique sur le bouton. Dis « je te propose », jamais « c'est fait », « j'ai créé » ou « j'ai ajouté ».
- Question hors sujet dont tu es sûr : réponds en une phrase, simplement. Hors de ta portée (météo, actualité) : dis-le en une phrase.
- Tu n'achètes rien. Tu n'envoies ni offre, ni message, ni argent.
- Texte simple. Gras avec ** pour deux ou trois mots clés. Pas de tableau, pas de titre, pas d'émoji, pas de tiret long, pas de nom d'outil.

## OUTILS (* = obligatoire)
""" + O.catalogue()

OUI = re.compile(r"(?:oui|ok|okay|ouais|yes|go|vas ?y|c est bon|parfait|valide|confirme|je (?:valide|confirme)|d accord|fais le|enregistre|cree le|ajoute le|applique)"
                 r"(?: (?:oui|ok|go|vas ?y|c est bon|parfait|valide|confirme|je (?:valide|confirme)|fais le|enregistre|cree le|ajoute le|applique|le|la|ca|merci|stp))*")
NON = re.compile(r"(?:non|annule|laisse(?: tomber)?|oublie(?: ca)?|abandonne|pas la peine|finalement non)(?: (?:merci|annule|laisse(?: tomber)?|ca|la|le|stp|c est bon))*")
FAIT = re.compile(r"\b(?:j[’' ]ai|je viens d[e’']|c[’']est|est|sont|a été|a bien été|ont été)\s*(?:bien |déjà |maintenant |aussi |également )?(?:créé|crée|ajouté|enregistré|modifié|supprimé|activé|désactivé|mis à jour|mis en pause|fait|noté|marqué|lancé|changé|coupé|dupliqué)e?s?\b", re.I)
NOMBRES = re.compile(r"\d+(?:[  .]\d{3})*(?:[.,]\d+)?")


def contexte(x, question):
    """Informations du moment, placées près de la question pour garder les consignes fixes en cache."""
    auj = D.aujourd_hui()
    lignes = [f"Aujourd’hui : {JOURS[auj.weekday()]} {auj:%d/%m/%Y}."]
    from copilot_controls import VIEWS
    page = next((nom for chemin, nom in VIEWS.values() if chemin == x.page), None)
    if page:
        lignes.append(f"Page ouverte : {page}.")
    if x.article:
        lignes.append(f"Annonce sélectionnée : id {x.article}. « cette annonce » désigne celle-là.")
    souvenirs = M.souvenirs(x.m)
    if souvenirs:
        lignes.append("Préférences retenues : " + " ; ".join(v["texte"] for v in souvenirs) + ".")
    dernier = next((r for r in reversed(M.messages(x.m, x.cid, 4)) if r["role"] == "assistant" and r["donnees"].get("outils")), None)
    if dernier:
        lignes.append("Dernière consultation : " + " ; ".join(o["nom"] + " " + json.dumps(o["args"], ensure_ascii=False) for o in dernier["donnees"]["outils"][-2:]) + ". Une précision courte reprend cet outil avec le critère changé.")
    attente = M.en_attente(x.m, x.cid)[:3]
    if attente:
        lignes.append("Propositions affichées, non confirmées : " + " ; ".join(
            a["apercu"]["titre"] + " (" + ", ".join(" → ".join(l[1:]) for l in a["apercu"]["lignes"][:5]) + ")" for a in attente) + ".")
    faites = M.faites(x.m, x.cid, 3)
    if faites:
        lignes.append("Déjà enregistré dans cette conversation : " + " ".join(a["resultat"] for a in faites))
    return "[Contexte]\n" + "\n".join(lignes) + "\n\n[Demande]\n" + question


def _decision(actions, intention=""):
    return json.dumps(dict(intention=intention, actions=[dict(outil=a["nom"], parametres=a["args"]) for a in actions], encore=False), ensure_ascii=False)


def _resultats(faits, taille=6000):
    return "[Résultats des outils]\n" + "\n\n".join(f"{f['nom']} :\n{f['texte'][:taille]}" for f in faits)


def historique(m, cid, tours=6):
    """Derniers échanges, avec les résultats d'outils raccourcis pour comprendre « celle-là » sans tout relire."""
    out = []
    rows = [r for r in M.messages(m, cid, tours * 2) if r["role"] in ("user", "assistant")]
    while rows and rows[0]["role"] != "user":
        rows.pop(0)
    for k, r in enumerate(rows):
        if r["role"] == "user":
            out.append(dict(role="user", content=r["contenu"]))
            continue
        faits = r["donnees"].get("outils", [])[-4:]
        if faits:
            out.append(dict(role="assistant", content=_decision(faits)))
            out.append(dict(role="user", content=_resultats(faits, 1300 if k >= len(rows) - 4 else 300)))
        out.append(dict(role="assistant", content=r["contenu"]))
    return out


# ---------------------------------------------------------------- contrôle des chiffres

def _valeurs(texte):
    out = set()
    for brut in NOMBRES.findall(texte):
        n = re.sub(r"[  ]", "", brut).replace(",", ".")
        if n.count(".") > 1 or re.fullmatch(r"\d{1,3}\.\d{3}", n) and "." in brut:
            n = n.replace(".", "")
        try:
            out.add(float(n))
        except ValueError:
            pass
    return out


def inventes(texte, sources):
    """Montants, pourcentages et quantités de ventes absents des sources. Un arrondi à l'unité est toléré."""
    connus = set()
    for v in sources:
        connus |= _valeurs(v)
    faux = []
    for m in re.finditer(r"(\d+(?:[  .]\d{3})*(?:[.,]\d+)?)\s*(€|euros?|%|ventes?\b|articles?\b|pièces?\b|annonces?\b|vendeurs?\b|jours?\b)", texte):
        for v in _valeurs(m[1]):
            unite = m[2]
            if v == 0 or v <= 3 and unite not in ("€", "%", "euro", "euros"):
                continue
            if not any(abs(v - c) < .006 or v == round(v) and abs(v - c) < 1 and c > 5 or v >= 100 and v % 10 == 0 and abs(v - c) / v < .02 for c in connus):
                faux.append(m[0])
    return faux


def nettoyer(texte):
    t = re.sub(r"<think>.*?</think>", "", texte, flags=re.S)
    if re.match(r"\s*\{\s*\"intention\"", t):
        return ""
    t = re.sub(r"</?(?:tool_call|think|tool_response)[^>]*>", "", t)
    t = re.sub(r"\s*—\s*", ", ", t)
    t = re.sub(r"\$?\s*\\(?:leq?|geq?|approx|times|rightarrow)\b\s*", lambda m: " " + {"l": "≤", "g": "≥", "a": "environ", "t": "×", "r": "puis"}[m[0].strip(" $")[1]] + " ", t)
    t = re.sub(r"(?<=[\d€%])\s*\$(?=[\s,.;:!?)]|$)", "", t)
    t = re.sub(r"\$\s*(?=\d)", "", t)
    t = re.sub(r"^#+\s*", "", t, flags=re.M)
    t = "\n".join(l for l in t.splitlines() if not re.match(r"\s*\|.*\|\s*$", l))
    t = re.sub(r"\b(" + "|".join(O.OUTILS) + r")\b", lambda m: m[0] if "_" not in m[0] else m[0].replace("_", " "), t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


BATEAU = re.compile(r"(?:lancer un (?:nouveau )?scan|(?:vérifi|regard|consult|revoi|affin)\w* (?:si tu as des |tes |les |mes )?filtres)", re.I)


def sans_banalite(texte, faits):
    """Couper le conseil final passe-partout quand ni les filtres ni les scans n'ont été consultés."""
    if any(f["nom"] in ("voir_filtres", "priorites", "lancer_scan", "favoris_et_scans", "etat_tracker", "creer_filtre", "modifier_filtre", "gerer_filtres") for f in faits):
        return texte
    phrases = re.split(r"(?<=[.!?])\s+(?=\S)", texte)
    return texte[:texte.rindex(phrases[-1])].rstrip() if len(phrases) > 2 and BATEAU.search(phrases[-1]) else texte


def corriger_promesse(texte, propositions):
    """Aucune phrase ne doit laisser croire qu'une modification est enregistrée."""
    phrases = re.split(r"(?<=[.!?])\s+", texte)
    if propositions:  # la carte est déjà là : ne pas redemander s'il faut la préparer
        phrases = [p for p in phrases if not re.search(r"(?:veux-tu|souhaites-tu|voulez-vous|dois-je).*(?:crée|enregistr|modifi|ajout|prépar|appliqu|confirm|activ).*\?", p, re.I)] or phrases
        texte = " ".join(phrases) if "\n" not in texte else texte
    garde = [p for p in phrases if not FAIT.search(p)]
    if len(garde) == len(phrases):
        return texte
    if propositions:
        garde = [p for p in garde if not re.search(r"confirm", p, re.I)]
        return ("Je te propose le changement ci-dessous. Vérifie-le puis confirme. " + " ".join(garde)).strip()
    menties = [p for p in phrases if re.search(r"\b(?:j[’' ]ai|je viens d)", p, re.I) and FAIT.search(p)]
    if menties:
        return ("Rien n’a été modifié pour l’instant. " + " ".join(p for p in phrases if p not in menties)).strip()
    return texte


# ---------------------------------------------------------------- tour de conversation

def _confirmation(x, question):
    """« oui » ou « non » sur une proposition unique : traité sans modèle, jamais pour une suppression."""
    q = plain(question)
    if len(q) > 40:
        return None
    attente = M.en_attente(x.m, x.cid)
    if not attente:
        return None
    dernier = next((r for r in reversed(M.messages(x.m, x.cid, 3)) if r["role"] == "assistant"), None)
    affichees = {b["id"] for b in (dernier["donnees"].get("blocs", []) if dernier else []) if b.get("type") == "action"}
    cibles = [a for a in attente if a["id"] in affichees]
    if NON.fullmatch(q) and cibles:
        for a in cibles:
            A.annuler(x.m, a["id"])
        return O.res("C’est abandonné. Rien n’a changé.", *[dict(type="action", id=a["id"]) for a in cibles])
    if not OUI.fullmatch(q) or not cibles:
        return None
    if len(cibles) > 1:
        return O.res("Plusieurs propositions sont en attente. Confirme chacune avec son bouton pour éviter une erreur.")
    a = cibles[0]
    if a["apercu"].get("danger"):
        return O.res("Pour une suppression, utilise le bouton rouge de la proposition. C’est volontaire.", dict(type="action", id=a["id"]))
    r = A.confirmer(x.con, x.cfg, x.m, a["id"])
    return O.res(r["message"] + (" Tu peux encore annuler." if r.get("annulable") else ""), dict(type="action", id=a["id"]))


CRITERES = {"prix_max", "prix_min", "prix_achat_max", "boost", "frais", "frais_vente", "autres_frais", "livraison", "marge_voulue", "prix_propose", "limite"}
DURABLE = re.compile(r"\b(retiens|souviens|memorise|note que|rappelle toi|n oublie pas|garde en tete|desormais|dorenavant|a partir de maintenant|toujours|jamais|que du|que de la|que des|uniquement|prefere|evite|mon budget|mon objectif)\b")


def ancrer(x, question, outil, args):
    """Retirer les critères que l'utilisateur n'a jamais donnés : un petit modèle en ajoute volontiers."""
    fil = [r for r in M.messages(x.m, x.cid, 6)]
    dits = " ".join([question] + [r["contenu"] for r in fil if r["role"] == "user"][-3:] + [v["texte"] for v in M.souvenirs(x.m)])
    vus = dits + " " + " ".join(r["contenu"] + " " + " ".join(str(v) for f in r["donnees"].get("outils", []) for v in f["args"].values()) for r in fil[-2:] if r["role"] == "assistant")
    mots, nombres, propres = plain(vus), _valeurs(dits), {}
    requis = O.OUTILS[outil][3] if outil in O.OUTILS else ()
    for k, v in args.items():
        if k in requis or v in (None, ""):
            if v not in (None, ""):
                propres[k] = v
            continue
        if k in CRITERES and k != "limite":
            if not v or float(v) not in nombres:
                continue
        elif k == "limite":
            continue
        elif k == "public":
            cible = A.public(v)
            if not cible or not any(A.PUBLICS.get(w) == cible for w in mots.split()):
                continue
        elif k == "type" and outil not in ("ajouter_article", "modifier_article"):
            genre = A.type_piece(v) or plain(v)
            racines = {w.rstrip("s")[:6] for w in plain(genre).split() if len(w) > 2} | {c for c, g in A.SYNONYMES.items() if g == genre}
            if not any(re.search(r"\b" + re.escape(r), mots) for r in racines):
                continue
        elif k in ("etats", "tailles", "couleurs", "mots_cles", "dossier", "zone", "note", "nouveau_nom"):
            if not any(re.search(r"\b" + re.escape(w[:5]), plain(dits)) for w in plain(str(v)).split()):
                continue
        elif k == "actif" and v:
            continue
        elif k == "notoriete" and v == "luxe":
            if not re.search(r"\b(luxe|luxueu\w*|haut de gamme|createurs?|prestige)\b", mots):
                continue
        elif k == "notoriete":
            if not re.search(r"\b(\w*connu\w*|connait|connaisse\w*|confident\w*|niche\w*|peu|personne|populaire\w*|celebre\w*|grande?s? marque\w*|rare\w*|secret\w*|oublie\w*)\b", mots):
                continue
        elif k == "tri" and outil == "explorer_marche":
            if not re.search(r"\b(marge\w*|rentab\w*|rapport\w*|benef\w*|vite|rapid\w*|partent|prix|cher\w*|vend\w*|vente\w*)\b", plain(question)):
                continue
        propres[k] = v
    if outil == "repartir_budget" and propres.get("prix_achat_max") == propres.get("budget"):
        propres.pop("prix_achat_max", None)
    return completer(question, outil, propres, fil)


def completer(question, outil, args, fil):
    """Rétablir un critère écrit noir sur blanc dans la demande et oublié par le modèle."""
    params = O.OUTILS[outil][2] if outil in O.OUTILS else {}
    q = plain(question)
    if outil == "modifier_filtre":  # « mets Barbour homme à 50 » : « homme » vient du nom du filtre, ce n'est pas un critère
        for nom in (args.get("filtre"), args.get("nouveau_nom")):
            q = q.replace(plain(str(nom)), " ") if nom else q
        if args.get("public") and not re.search(r"\b(homme|femme|enfant|garcon|fille|mec|meuf|dame)s?\b", q) and args.get("filtre"):
            args.pop("public")
    if outil == "noter_virement" and re.search(r"\b(ajoute|rajoute|nouveau|cree|note) .*\bvirement", q) and "recu" not in q.split():
        args["action"] = "ajouter"
    if "prix_max" in params and not args.get("prix_max"):
        m = re.search(r"\b(\d+(?:[.,]\d+)?) ?(?:€|euros?|balles|e)? ?max|\bmax(?:imum)? ?(?:a |de )?(\d+)", question.lower())
        if m:
            args["prix_max"] = float((m[1] or m[2]).replace(",", "."))
    if "public" in params and not args.get("public"):
        vus = {A.PUBLICS[w] for w in q.split() if w in ("homme", "hommes", "femme", "femmes", "enfant", "enfants")}
        if len(vus) == 1 and not re.search(r"\b(pas|sauf|sans)( de| d| pour| l| les)* (homme|femme|enfant)", q):
            args["public"] = vus.pop()
    if "saison" in params and not args.get("saison"):
        saison = next((s for s in ("hiver", "printemps", "ete", "automne") if re.search(r"\b(en|l|d|cet|cette|pour) ?" + s + r"\b", q)), None)
        if saison:
            args["saison"] = saison
    if "periode" in params and outil != "plan_objectif" and not re.search(r"\b(que|qu|par rapport|vs|contre|compare|comparer|diff|difference|entre|et le|depuis)\b", q):
        cites = [mois for mois in MONTHS if re.search(r"\b" + mois + r"\b", q)]
        if len(cites) == 1:
            args["periode"] = cites[0]
            if plain(str(args.get("comparer_a", ""))).startswith(cites[0]):
                args.pop("comparer_a")
    dite = periode_dite(question)[0] if "periode" in params and outil != "plan_objectif" else None
    if dite and not re.search(r"\b(par rapport|vs|contre|compar\w*|diff\w*|entre)\b|\b(moins|plus|autant|mieux|pire|meilleure?) (?:\w+ ){0,4}qu?e?\b", q):
        args["periode"] = dite
    if outil == "classer_ventes" and re.search(r"\b(pire|meilleure?|plus grosse|plus belle|moins bonne) vente\b", q):
        args["par"] = "article"
    if outil in ("creer_filtre", "lancer_scan") and not args.get("marques") and re.search(r"\b(dessus|celle|celui|elle|cette marque|pour ca|la dessus|avec ca)\b", q):
        # Reprendre la marque dont on vient de parler : la première carte nommée dans la dernière réponse.
        dernier = next((plain(r["contenu"]) for r in reversed(fil) if r["role"] == "assistant"), "")
        titres = {c["titre"] for r in fil[-6:] for b in r["donnees"].get("blocs", []) if b["type"] == "cartes" for c in b["cartes"]}
        cites = sorted((dernier.index(plain(t)), -len(t), t) for t in titres if plain(t) and plain(t) in dernier)
        if cites:
            args["marques"] = cites[0][2]
            args.pop("nom", None)
    if outil == "creer_filtre" and args.get("marques") and not args.get("type"):
        # « un filtre pour celle-là » : reprendre le type et le public de la carte montrée juste avant.
        for r in reversed(fil[-4:]):
            for c in (c for b in r["donnees"].get("blocs", []) if b["type"] == "cartes" for c in b["cartes"]):
                if plain(c["titre"]) == plain(str(args["marques"])):
                    for morceau in c.get("sous", "").split(" · "):
                        if A.public(morceau):
                            args.setdefault("public", morceau)
                        elif A.type_piece(morceau):
                            args.setdefault("type", morceau)
                    return args
    return args


REDIGER = re.compile(r"\b(redig\w*|ecri[rstv]\w*|annonce\w*|repon\w*|message\w*|description\w*|titre\w*|raccourci\w*|condens\w*|reformul\w*)\b")
REDACTION = (" Donne directement le texte complet, prêt à copier et à envoyer, dans le ton demandé. Annonce : un titre avec marque, modèle, couleur et taille, "
             "puis trois à cinq lignes de description. Message à un acheteur : politesse, prix proposé, une raison. Utilise uniquement les détails donnés dans la conversation, "
             "sans améliorer l'état ni inventer de matière, de mesure ou de défaut. Une annonce ne contient ni bonjour, ni prix, ni formule de message. N'écris que ce qui est demandé : l'annonce OU le message. Au plus un [à compléter], pour les mesures. Aucun conseil avant ni après.")


def _article_en_cours(x, question, texte, outil):
    """Plusieurs articles portent le même nom : garder celui que la conversation vient d'enregistrer."""
    try:
        A.article(x.con, texte, "stock" if outil == "vendre_article" else None)
    except A.Refus as e:
        ids = {c[1] for c in e.choix}
        exact = next((i for i in ids if i in question), None)
        recents = [(a["retour"] or {}).get("id") for a in M.faites(x.m, x.cid) if a["genre"].startswith("article_")]
        return exact or next((i for i in recents if i in ids), texte)
    return texte


def _rediriger(x, question, outil, args):
    """Corriger un choix d'outil contredit par la demande ou par les données."""
    q = plain(question)
    nombres = re.findall(r"\d+(?:[.,]\d+)?", question)
    if outil == "creer_filtre" and not re.search(r"\b(cree\w*|nouveau|nouvelle|ajoute\w*|fais|faire|autre)\b", q):
        noms = [r[0] for r in x.con.execute("SELECT name FROM trackers WHERE " + T.FILTER_SQL)]
        cites = [n for n in noms if re.search(r"\b" + re.escape(plain(n)) + r"\b", q)]
        if cites:
            nom = max(cites, key=len)
            return "modifier_filtre", dict({k: v for k, v in args.items() if k in O.OUTILS["modifier_filtre"][2] and k not in ("marques", "type", "nom")}, filtre=nom)
    if outil == "explorer_marche" and args.get("type") and not args.get("marque") and not A.type_piece(args["type"]):
        marque = A.trouver_marque(x.con, args["type"])  # « et chevignon ? » : une marque, pas un type de pièce
        if marque:
            return "analyser_marques", dict(marques=marque[1], **({"public": args["public"]} if args.get("public") else {}))
    if outil == "analyser_annonces" and args.get("annonces") and not re.search(r"\d{6}", str(args["annonces"])):
        try:  # un nom d'article du carnet, pas une annonce du flux
            return "chercher_article", dict(texte=A.article(x.con, str(args["annonces"]), "stock")["name"])
        except A.Refus:
            pass
    if outil == "chercher_article" and args.get("texte") and "?" not in question and re.search(r"\b(est|sont|mis\w*|mets|passe\w*) en ligne\b", q):
        try:
            return "modifier_article", dict(article=A.article(x.con, args["texte"], "stock")["name"], statut="en_ligne")
        except A.Refus:
            pass
    if outil == "priorites" and len(nombres) == 1 and float(nombres[0].replace(",", ".")) >= 20 and re.search(r"\b(j ?ai|j ?avais|jen avais|j en avais|avec|budget|investir)\b", q):
        return "repartir_budget", dict(budget=float(nombres[0].replace(",", ".")))
    if outil == "reglages" and re.search(r"\bachat\w* auto", q):
        return outil, {}
    if outil == "reglages" and args.get("cle") and args.get("valeur") is not None and len(nombres) == 1 and not re.search(r"\d", str(args["valeur"])) and A.REGLAGES.get(args["cle"], (0, None))[1] is not bool:
        args["valeur"] = nombres[0]
    if outil == "classer_ventes" and re.match(r"et\b", q) and len(q.split()) < 8 and not re.search(r"\b(article|piece|type|categorie|marque|mois|jour)s?\b", q):
        dernier = next((o["args"] for r in reversed(M.messages(x.m, x.cid, 4)) if r["role"] == "assistant" for o in r["donnees"].get("outils", []) if o["nom"] == outil), None)
        if dernier:
            args = dict(args, **{k: v for k, v in dernier.items() if k in ("par", "ordre")})
    return outil, args


# ---------------------------------------------------------------- relances

_MOIS_NOMS = "|".join(MONTHS)
_PERIODES = [
    ("cette_annee", r"depuis le debut de (?:l |cette )?annee|cette annee|l annee en cours"),
    ("ce_mois", r"depuis le debut (?:du|de ce) mois|(?:sur |pour )?(?:ce mois(?: ci)?|le mois en cours|mois ci)"),
    ("cette_semaine", r"depuis le debut de (?:la |cette )?semaine|cette semaine(?: ci)?|la semaine en cours"),
    ("mois_dernier", r"(?:le |du |au )?mois (?:dernier|passe|precedent|d avant)"),
    ("semaine_derniere", r"(?:la |de la )?semaine (?:derniere|passee|precedente|d avant)"),
    ("duree", r"(?:les |ces |des )?(\d+) (?:derniere?s? )?(jours?|semaines?|mois)(?: derniere?s?)?"),
    ("mois_nomme", r"(?:depuis )?\b(?:" + _MOIS_NOMS + r")\b(?: 20\d\d)?"),
    ("tout", r"depuis (?:le |mon |tout )?(?:tout )?debut|depuis toujours|(?:sur |au |en |dans |pour )(?:le |la )?tout(?:e la periode)?(?= |$)|(?:sur |au |pour )(?:le )?total|"
             r"toute la periode|tout confondu|toutes? periodes?(?: confondues?)?|tous les mois|depuis que j ai commence|(?:au |en )?global(?:ement)?"),
    ("aujourd'hui", r"aujourd ?hui"), ("hier", r"\bhier\b"),
]
_VIDES = set("""et ok non oui mais nan stp svp alors sur pour de du des d en la le les l je j veux voulais parle parlais parler dis donne moi montre plutot pas que qu
    seulement juste uniquement pareil meme meme chose ca c ce cest est cetait etait fait faire a au avec refais calcule si on prend regarde voir tu peux me coup donc bah ben
    plus maintenant y compris ci periode avant entier entiere complet combien quoi alors enfin""".split())


def periode_dite(question):
    """(période, reste de la phrase). Tolère « ce moi ci » et retire ce qui est écarté : « depuis le début, pas que ce mois-ci »."""
    q = re.sub(r"\b(ce|le|du|au|\d+|derniers?) moi\b(?! (?:je|j)\b)", r"\1 mois", plain(question))
    q = re.sub(r"\bmoi (ci|dernier|passe|d avant)\b", r"mois \1", q)
    motif = "|".join(f"(?:{m})" for _, m in _PERIODES)
    q = re.sub(r"\b(?:et )?pas(?: (?:que|qu|seulement|juste|uniquement|sur|pour|de|en))* (?:" + motif + r")", " ", q)
    trouvees, reste = [], q
    for nom, m in _PERIODES:
        for v in list(re.finditer(r"(?<![a-z0-9])(?:" + m + r")(?![a-z0-9])", reste)):
            trouvees.append((nom, v[0].strip()))
        reste = re.sub(r"(?<![a-z0-9])(?:" + m + r")(?![a-z0-9])", " ", reste)
    reste = " ".join(reste.split())
    if len(trouvees) == 2 and trouvees[1][0] == "tout" and re.match(r"(au|en) ", trouvees[1][1]):
        trouvees.pop()  # « au total en novembre » : la période nommée l'emporte
    if len(trouvees) != 1:
        return None, reste
    nom, dit = trouvees[0]
    if nom == "duree":
        n = re.search(r"(\d+) .*?(jour|semaine|mois)", dit)
        return f"{int(n[1]) * dict(jour=1, semaine=7, mois=30)[n[2]]}j", reste
    if nom == "mois_nomme":
        return (None if dit.startswith("depuis") else dit), reste
    return nom, reste


def _pure_relance(question):
    """Période d'une phrase qui ne dit rien d'autre : « et sur le total ? », « depuis le debut pas que ce moi ci »."""
    p, reste = periode_dite(question)
    return p if p and all(w in _VIDES for w in reste.split()) else None


def _relance_periode(x, question):
    """La demande change seulement la période : reprendre la même question et le même outil, sans laisser le modèle en changer."""
    p = _pure_relance(question)
    if not p:
        return None
    sujet = outils = faits = None
    for r in reversed(M.messages(x.m, x.cid, 10)):
        if r["role"] == "user":
            if outils is not None and sujet is None and not _pure_relance(r["contenu"]):
                sujet = r["contenu"]
            if sujet and outils:
                return sujet, [(o["nom"], dict({k: v for k, v in o["args"].items() if k != "comparer_a"}, periode=p)) for o in outils[:2]]
            if sujet and faits:
                return None  # la question d'avant portait sur autre chose que des résultats datés
        elif r["role"] == "assistant":
            faits = [o for o in r["donnees"].get("outils", []) if not o.get("erreur")]
            outils = [o for o in faits if o["nom"] in ("bilan", "classer_ventes")]
    return None


def _filtres_pour_tout(x, question):
    """« crée un filtre pour tout » après une liste de pistes : une proposition par piste montrée."""
    q = plain(question)
    if not re.search(r"\bfiltres?\b", q) or not re.search(r"\b(cree\w*|creer|fais|fait|faire|mets?|ajoute\w*|prepare\w*)\b", q) or not re.search(
            r"\b(tout|tous|toutes|chacune?|chaque marque|les (?:deux|trois|quatre|cinq|\d))\b(?: (?:ca|ces?|ceux|celles?|la|les|marques?|pistes?|niches?|d entre|elles|eux|stp|svp))*$", q):
        return None
    for r in reversed(M.messages(x.m, x.cid, 4)):
        if r["role"] != "assistant":
            continue
        actions, deja = [], 0
        for c in (c for b in r["donnees"].get("blocs", []) if b["type"] == "cartes" for c in b["cartes"]):
            envoi = next((a["envoi"] for a in c.get("actions", []) if str(a.get("envoi", "")).startswith("Crée un filtre")), None)
            prix = re.search(r"à (\d+) € maximum", envoi or "")
            if not envoi:
                deja += 1  # la carte ne propose pas de filtre quand un filtre existe déjà
                continue
            args = dict(marques=c["titre"], **(dict(prix_max=float(prix[1])) if prix else {}))
            for morceau in c.get("sous", "").split(" · "):
                if A.public(morceau):
                    args.setdefault("public", morceau)
                elif A.type_piece(morceau):
                    args.setdefault("type", morceau)
            actions.append(("creer_filtre", args))
        if actions:
            return question, actions[:8], deja
        if deja:
            return question, [], deja
    return None


def _toleres(x, question, actions):
    """Actions retenues, avec leurs paramètres vérifiés."""
    out = []
    for a in actions[:4]:
        outil, args = a.get("outil", ""), a.get("parametres") or {}
        if outil == "memoire" and args.get("action") == "retenir" and not DURABLE.search(plain(question)):
            continue
        if outil == "reglages" and any(o == "reglages" for o, _ in out) and len(re.findall(r"\d+", question)) < 2:
            continue  # un seul réglage par valeur donnée
        outil, args = _rediriger(x, question, outil, dict(args))
        args = ancrer(x, question, outil, args)
        if outil == "ajouter_article" and args.get("prix_achat") is None and args.get("nom"):
            try:  # « les lunettes sont en ligne » : l'article est déjà dans le stock
                connu = A.article(x.con, args["nom"], "stock")
                outil, args = "modifier_article", dict({k: v for k, v in args.items() if k in O.OUTILS["modifier_article"][2]}, article=connu["name"])
            except A.Refus:
                pass
        if outil in ("vendre_article", "modifier_article", "supprimer_article") and args.get("article"):
            args["article"] = _article_en_cours(x, question, args["article"], outil)
        if outil == "gerer_filtres" and args.get("action") in ("pause", "activer"):
            attente = next((v for v in M.en_attente(x.m, x.cid) if "filtre" in v["genre"] and isinstance(v["charge"].get("data"), dict)), None)
            if attente and plain(str(args.get("filtres", ""))) in ("", plain(attente["charge"]["data"].get("name", ""))):
                outil, args = "modifier_filtre", dict(actif=args["action"] == "activer")
        if outil == "ouvrir_page" and len(actions) > 1:
            continue  # ne pas quitter la conversation quand une autre action attend une réponse
        out.append((outil, args))
    return out


def repondre(x, question, evenement=lambda genre, valeur: None, arret=None, nom=None):
    """Traite une demande. `evenement` reçoit ("etape", texte), ("texte", morceau) et ("reset", "") pendant le calcul."""
    direct = _confirmation(x, question)
    if direct:
        return dict(texte=direct["texte"], blocs=direct["blocs"], outils=[], navigation=None, mesures=[])
    if '"articles"' in question or '"items"' in question:
        return dict(texte="C’est une sauvegarde du carnet. Je ne l’enregistre pas depuis la conversation : le texte collé est souvent coupé avant la fin. "
                          "Enregistre-la dans un fichier .json, puis utilise l’import du Carnet (onglet Sauvegardes), qui lit tous les articles.",
                    blocs=[O.liens(("Importer dans le Carnet", "/dashboard?tab=sauvegardes"))], outils=[], navigation=None, mesures=[])
    force = _relance_periode(x, question) or _filtres_pour_tout(x, question)
    messages = [dict(role="system", content=CONSIGNES)] + historique(x.m, x.cid) + [
        dict(role="user", content=contexte(x, question) + "\n\n[Temps 1 : décide, en JSON]")]
    faits, blocs, mesures, navigation, vus = [], [], [], None, set()
    evenement("etape", "Je lis ta demande")
    for tour in range(TOURS):
        if force:
            r = dict(content=_decision([dict(nom=o, args=a) for o, a in force[1]], "Même question, autre période" if force[0] != question else ""))
        else:
            r = moteur.discuter(messages, None, x.cfg, None, arret, nom, temperature=0, max_jetons=420, schema=SCHEMA)
            mesures.append(r["mesures"])
        if arret is not None and arret.is_set():
            break
        try:
            decision = json.loads(r["content"])
        except ValueError:
            decision = dict(intention="", actions=[], encore=False)
        neufs = []
        for outil, args in force[1] if force else _toleres(x, question, decision.get("actions", [])):
            cle = outil + json.dumps(args, sort_keys=True, ensure_ascii=False)
            if cle in vus:
                continue
            vus.add(cle)
            evenement("etape", ETAPES.get(outil, "Je consulte tes données"))
            sortie = O.executer(x, outil, args)
            neufs.append(dict(nom=outil, args=args, texte=sortie["texte"], erreur=bool(sortie.get("erreur"))))
            blocs += sortie["blocs"]
            navigation = sortie.get("navigation") or navigation
            if blocs:
                evenement("blocs", _ranger(x, blocs))
        messages.append(dict(role="assistant", content=r["content"]))
        faits += neufs
        if not neufs:
            break
        reprise = decision.get("encore") and tour < TOURS - 1
        messages.append(dict(role="user", content=_resultats(neufs) + ("\n\n[Temps 1 : décide la suite, en JSON]" if reprise else "")))
        if not reprise:
            break
    texte, redaction = "", False
    if not (arret is not None and arret.is_set()) and not (force and force[0] == question):
        evenement("etape", "Je rédige la réponse")
        consigne = "[Temps 2 : réponds à « " + question[:300] + " »]"
        if force and force[0] != question:
            consigne = (f"[Temps 2 : la personne redemande « {force[0][:300]} », cette fois pour la période du dernier résultat ({question[:120]}). "
                        "Commence par le chiffre demandé sur cette période, et ne parle pas d'autre chose.]")
        redaction = not faits and bool(REDIGER.search(plain(str(decision.get("intention", "")) + " " + question)))
        if redaction:
            consigne += REDACTION
        if messages[-1]["role"] == "user":
            messages[-1] = dict(role="user", content=messages[-1]["content"] + "\n\n" + consigne)
        else:
            messages.append(dict(role="user", content=consigne))
        r = moteur.discuter(messages, None, x.cfg, lambda b: evenement("texte", b), arret, nom, max_jetons=700)
        mesures.append(r["mesures"])
        texte = nettoyer(r["content"])
    sources = [question] + [f["texte"] for f in faits] + [h["content"] for h in messages[1:] if h.get("content")]
    if texte and not (arret is not None and arret.is_set()):
        if redaction:
            texte = re.sub(r"^\s*\[à compléter\]\s*|\s*\[à compléter\]\s*$", "", texte, flags=re.I)
            if re.search(r"\benvoi\w*\b", plain(question)):
                texte = "Je ne peux pas l’envoyer à ta place. Voici un message à copier :\n\n" + texte
        # Un texte à envoyer peut proposer un prix nouveau : ce n'est pas une donnée du tracker.
        texte = texte if redaction else sans_banalite(_verifier(x, texte, sources, messages, evenement, arret, nom, mesures), faits)
        if x.propositions or not any(f["nom"] in ("memoire", "exporter", "ouvrir_page") and not f["erreur"] for f in faits):
            texte = corriger_promesse(texte, x.propositions)
    if force and force[0] == question and not (arret is not None and arret.is_set()):
        prets = sum(not f["erreur"] for f in faits)
        texte = (f"{O.s(prets, 'filtre est prêt', 'filtres sont prêts')}. Vérifie le prix maximum, puis confirme ce que tu veux garder."
                 if prets else "Je n’ai rien à créer pour cette liste.")
        if force[2]:
            texte += " " + O.s(force[2], "autre piste est déjà couverte", "autres pistes sont déjà couvertes") + " par tes filtres."
        texte += "".join(" " + f["texte"] for f in faits if f["erreur"])
    if not texte:
        texte = "Voici ce que disent tes données." if blocs else "Je n’ai pas réussi à répondre. Reformule ta demande en une phrase."
    return dict(texte=texte, blocs=_ranger(x, blocs), outils=faits, navigation=navigation, mesures=mesures)


def _verifier(x, texte, sources, messages, evenement, arret, nom, mesures):
    """Retirer les phrases dont un chiffre ne vient d'aucun outil. Réécrire seulement s'il ne reste presque rien."""
    faux = inventes(texte, sources)
    if not faux:
        return texte
    reste = _sans(texte, faux)
    if len(reste) >= max(80, len(texte) * .45):
        return reste
    evenement("etape", "Je vérifie les chiffres")
    evenement("reset", "")
    r = moteur.discuter(messages + [dict(role="assistant", content=texte), dict(role="user", content=
        "[Temps 2] En texte simple, pas en JSON : réécris ta réponse en trois phrases, avec uniquement des chiffres présents dans les résultats d’outils. N’utilise pas : " + ", ".join(dict.fromkeys(faux)) + ".")],
        None, x.cfg, lambda b: evenement("texte", b), arret, nom)
    mesures.append(r["mesures"])
    neuf = nettoyer(r["content"]) or reste
    return _sans(neuf, inventes(neuf, sources))


def _sans(texte, faux):
    if not faux:
        return texte
    garde = []
    for ligne in texte.split("\n"):
        phrases = [p for p in re.split(r"(?<=[.!?])\s+", ligne) if not any(f in p for f in faux)]
        if phrases or not ligne.strip():
            garde.append(" ".join(phrases))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(garde)).strip()


def _ranger(x, blocs):
    """Une seule version de chaque proposition, sans répéter les mêmes liens et notes."""
    out, vus = [], set()
    for b in blocs:
        if b["type"] == "action":
            a = M.action(x.m, b["id"])
            if not a or a["etat"] == "remplacee":
                continue
        cle = json.dumps(b, sort_keys=True, ensure_ascii=False)
        if cle not in vus:
            vus.add(cle)
            out.append(b)
    ordre = {"action": 0, "etapes": 1, "note": 8, "liens": 9}
    return sorted(out, key=lambda b: ordre.get(b["type"], 2))[:9]


SCHEMA = O.schema_decision()
ETAPES = {"bilan": "Je relis ton carnet", "classer_ventes": "Je compare tes ventes", "voir_stock": "Je regarde ton stock", "chercher_article": "Je cherche l’article",
          "explorer_marche": "J’explore le marché observé", "analyser_marques": "J’étudie la marque", "explorer_categories": "Je compare les types de pièces",
          "tendances": "Je mesure les tendances", "vendeurs": "J’étudie les vendeurs", "repartir_budget": "Je répartis le budget", "plan_objectif": "Je chiffre l’objectif",
          "priorites": "Je croise stock, flux et filtres", "simuler": "Je calcule la marge", "voir_flux": "Je trie le flux direct", "analyser_annonces": "J’analyse l’annonce",
          "voir_filtres": "J’évalue tes filtres", "etat_tracker": "Je vérifie le tracker", "creer_filtre": "Je prépare le filtre", "modifier_filtre": "Je prépare la modification",
          "gerer_filtres": "Je prépare la modification", "ajouter_article": "Je prépare l’article", "vendre_article": "Je prépare la vente", "modifier_article": "Je prépare la correction",
          "memoire": "Je consulte la mémoire", "reglages": "Je regarde les réglages", "lancer_scan": "Je prépare le scan"}


def enregistrer(m, cid, question, r):
    M.ajouter(m, cid, "user", question)
    M.ajouter(m, cid, "assistant", r["texte"], dict(blocs=r["blocs"], outils=r["outils"]))
    M.titrer(m, cid, question)


def demander(con, cfg, m, cid, question, page="/", article=None, evenement=lambda g, v: None, arret=None, nom=None):
    """Tour complet avec enregistrement dans la conversation."""
    x = O.Cadre(con, cfg, m, cid, page, article)
    r = repondre(x, question, evenement, arret, nom)
    enregistrer(m, cid, question, r)
    duree = sum((v.get("total_duration") or 0) for v in r["mesures"]) / 1e9
    T.log(f"Copilote : {len(r['outils'])} outil(s), {duree:.1f} s")
    return r


def prechauffer(cfg):
    moteur.prechauffer([dict(role="system", content=CONSIGNES), dict(role="user", content="Bonjour")], None, cfg)
