"""Routes du Copilote (/copilote et /api/copilote/…). Réponses diffusées ligne par ligne en JSON."""
import json
import threading
from urllib.parse import parse_qs, urlsplit

import copilot_actions as A
import copilot_agent as agent
import copilot_memoire as M
import copilot_moteur as moteur
import copilot_outils as O
import tracker as T
from copilot_controls import VIEWS

MAX_QUESTION = 1500
PAGES = {v[0] for v in VIEWS.values()} | {"/copilote"}
_arrets = {}
_verrou = threading.Lock()
_chauffe = threading.Lock()

ACCUEIL = {
    "/": ["Si tu étais à ma place, tu ferais quoi aujourd’hui ?", "J’ai 300 € à investir, comment les répartir ?", "Pourquoi je gagne moins que le mois dernier ?", "Trouve-moi une marque peu connue qui se vend bien"],
    "/feed": ["Quelles sont les meilleures affaires du flux ?", "Montre-moi les annonces à moins de 40 €", "Combien je gagne si j’achète 35 € et revends 90 € ?"],
    "/filters": ["Quels filtres sont inutiles ?", "Quels prix maximum dois-je ajuster ?", "Propose-moi de nouveaux filtres", "Crée un filtre Barbour homme à 45 €"],
    "/dashboard": ["Quels types de pièces me rapportent le plus ?", "Combien d’argent est immobilisé dans mon stock ?", "J’ai acheté une veste 38 € hier avec 5 € de livraison", "Je veux gagner 2 000 € le mois prochain"],
    "/settings": ["Vérifie que le tracker fonctionne", "Quels réglages peux-tu changer ?", "Exporte mes données"],
    "/opportunities": ["Quelles marques montent en ce moment ?", "Quelles pièces se vendent le plus vite ?", "Compare Barbour et Schott", "Trouve une niche pour l’hiver"],
}


def accueil(page):
    cle = "/opportunities" if page.startswith("/opportunities") else "/filters" if page.startswith(("/filters", "/t")) else "/dashboard" if page.startswith("/dashboard") else page
    return ACCUEIL.get(cle, ACCUEIL["/"])


def suites(r):
    """Questions suivantes tirées de ce qui vient d'être montré."""
    noms = [f["nom"] for f in r["outils"] if not f["erreur"]]
    cartes = [c for b in r["blocs"] if b["type"] == "cartes" for c in b["cartes"]]
    out = []
    if any(b["type"] == "action" for b in r["blocs"]):
        return []
    if "explorer_marche" in noms and cartes:
        out += [f"Crée un filtre pour {cartes[0]['titre']}"]
        if len(cartes) > 1:
            out.append(f"Compare {cartes[0]['titre']} et {cartes[1]['titre']}")
        out.append("Combien j’en ai vendu, moi ?")
    if "analyser_marques" in noms:
        out += ["Crée un filtre pour celle-là", "Quelles marques proches regarder ?"]
    if "bilan" in noms:
        out += ["Quels types me rapportent le plus ?", "Que faire pour remonter ?"]
    if "classer_ventes" in noms:
        out += ["Lequel dois-je acheter en priorité ?", "Et uniquement le mois dernier ?"]
    if "voir_stock" in noms:
        out += ["Qu’est-ce que je publie en premier ?", "Que faire des plus anciens ?"]
    if "repartir_budget" in noms:
        out += ["Et avec deux fois plus ?", "Pourquoi ce choix ?"]
    if "plan_objectif" in noms:
        out += ["Avec quel budget d’achat ?", "Quel objectif serait réaliste ?"]
    if "voir_flux" in noms:
        out += ["Laquelle tu prendrais, et pourquoi ?", "Combien proposer au vendeur ?"]
    if "voir_filtres" in noms:
        out += ["Lesquels mettre en pause ?", "Quels prix maximum ajuster ?"]
    if "tendances" in noms or "explorer_categories" in noms:
        out += ["Quelles marques viser dans ce type ?", "Et pour l’homme ?"]
    if "priorites" in noms:
        out += ["Par quoi je commence ?", "Et si j’ai seulement 100 € ?"]
    return list(dict.fromkeys(out))[:3]


def hydrater(m, blocs):
    """Compléter les propositions avec leur état actuel : une ancienne conversation reste exacte."""
    out = []
    for b in blocs:
        if b.get("type") != "action":
            out.append(b)
            continue
        a = M.action(m, b["id"])
        if a and a["etat"] != "remplacee":
            out.append(dict(b, etat=a["etat"], apercu=a["apercu"], resultat=a["resultat"] or "", annulable=a["etat"] == "faite" and bool(a["retour"])))
    return out


def _secours(con, cfg, question, page):
    """Sans moteur d'IA : ancien calcul local, limité mais exact."""
    import coach
    r = coach.respond(con, cfg, dict(question=question[:300], topic="", period="", context={}, history=[], page=page))
    blocs = [O.cartes([dict(titre=c["name"], sous=c.get("evidence", ""), etiquette="", ton="moyen", mesures=[["Achat max.", c["price"]], ["Revente", c["floor"]], ["Marge", c["margin"]]],
                            actions=[dict(libelle="Préparer ce filtre", href=c["draft"])] if str(c.get("draft", "")).startswith("/filters/new?") else []) for c in r["cards"]])] if r.get("cards") else []
    lien = r.get("navigate") or r.get("path")
    if lien in PAGES:
        blocs.append(O.liens(("Ouvrir la page", lien)))
    return dict(texte=r.get("message") or "Je n’ai pas compris.", blocs=blocs, outils=[], navigation=r.get("navigate"), mesures=[])


def get(h, chemin):
    """Traite un GET. Renvoie False si la route n'est pas la nôtre."""
    p = urlsplit(chemin)
    q = {k: v[0] for k, v in parse_qs(p.query).items()}
    if not p.path.startswith("/api/copilote/"):
        return False
    m = M.ouvrir()
    try:
        nom = p.path.rsplit("/", 1)[1]
        if nom == "etat":
            h.send_json(dict(moteur=moteur.statut(T.load_config()), suggestions=accueil(q.get("page", "/"))))
        elif nom == "conversations":
            h.send_json(dict(conversations=M.liste(m)))
        elif nom == "conversation":
            cid = q.get("id", "")
            if not M.existe(m, cid):
                h.send_json(dict(erreur="Conversation introuvable"), 404)
            else:
                h.send_json(dict(id=cid, messages=[dict(role=r["role"], texte=r["contenu"], blocs=hydrater(m, r["donnees"].get("blocs", []))) for r in M.messages(m, cid)]))
        elif nom == "memoire":
            h.send_json(dict(souvenirs=M.souvenirs(m), maximum=M.MAX_SOUVENIRS))
        else:
            h.send_json(dict(erreur="Route inconnue"), 404)
    finally:
        m.close()
    return True


def _corps(h):
    n = int(h.headers.get("Content-Length", "0"))
    if not 0 < n <= 16384 or h.headers.get_content_type() != "application/json":
        raise ValueError()
    d = json.loads(h.rfile.read(n))
    if not isinstance(d, dict):
        raise ValueError()
    return d


def post(h, chemin):
    """Traite un POST. L'origine locale est déjà contrôlée par l'appelant."""
    if not chemin.startswith("/api/copilote/"):
        return False
    try:
        d = _corps(h)
    except (ValueError, TypeError, RecursionError, UnicodeDecodeError):
        h.send_json(dict(erreur="Demande invalide"), 400)
        return True
    nom = chemin.rsplit("/", 1)[1]
    if nom == "message":
        _message(h, d)
        return True
    if nom == "arret":
        with _verrou:
            e = _arrets.get(str(d.get("conversation")))
        if e:
            e.set()
        h.send_json(dict(ok=bool(e)))
        return True
    if nom == "prechauffer":
        threading.Thread(target=_prechauffer, daemon=True).start()
        h.send_json(dict(ok=True))
        return True
    m = M.ouvrir()
    try:
        if nom == "action":
            _action(h, m, d)
        elif nom == "conversation":
            cid = d.get("id")
            if not M.existe(m, cid):
                h.send_json(dict(erreur="Conversation introuvable"), 404)
            elif d.get("operation") == "supprimer":
                M.supprimer(m, cid)
                h.send_json(dict(ok=True))
            elif d.get("operation") == "renommer" and str(d.get("titre") or "").strip():
                M.renommer(m, cid, str(d["titre"]))
                h.send_json(dict(ok=True))
            else:
                h.send_json(dict(erreur="Opération inconnue"), 400)
        elif nom == "memoire":
            try:
                if d.get("operation") == "ajouter":
                    M.retenir(m, d.get("texte") or "")
                elif d.get("operation") == "oublier":
                    M.oublier(m, int(d.get("id")))
                else:
                    raise ValueError("Opération inconnue.")
                h.send_json(dict(souvenirs=M.souvenirs(m)))
            except (ValueError, TypeError) as e:
                h.send_json(dict(erreur=str(e)), 400)
        else:
            h.send_json(dict(erreur="Route inconnue"), 404)
    finally:
        m.close()
    return True


def _action(h, m, d):
    aid, operation = d.get("id"), d.get("operation")
    if not isinstance(aid, str) or operation not in ("confirmer", "annuler", "defaire"):
        h.send_json(dict(erreur="Opération inconnue"), 400)
        return
    con = T.db()
    try:
        cfg = T.load_config()
        r = A.confirmer(con, cfg, m, aid) if operation == "confirmer" else A.annuler(m, aid) if operation == "annuler" else A.defaire(con, cfg, m, aid)
        h.send_json(r)
    finally:
        con.close()


def _prechauffer():
    if moteur.binaire() and _chauffe.acquire(blocking=False):
        try:
            agent.prechauffer(T.load_config())
        finally:
            _chauffe.release()


def _message(h, d):
    question = " ".join(str(d.get("question") or "").split()) if len(str(d.get("question") or "")) <= MAX_QUESTION else ""
    if not question:
        h.send_json(dict(erreur=f"Écris une question de {MAX_QUESTION} caractères au maximum."), 400)
        return
    page = d.get("page") if isinstance(d.get("page"), str) and len(d["page"]) < 200 else "/"
    article = str(d.get("article") or "")
    article = article if article.isdigit() and len(article) <= 20 else None
    m, con, arret = M.ouvrir(), T.db(), threading.Event()
    cid = d.get("conversation")
    if not M.existe(m, cid):
        cid = M.creer(m)
    with _verrou:
        occupe = cid in _arrets
        if not occupe:
            _arrets[cid] = arret
    if occupe:
        m.close()
        con.close()
        h.send_json(dict(erreur="Une réponse est déjà en cours dans cette conversation."), 409)
        return
    h.send_response(200)
    h.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    h.send_header("Connection", "close")
    h.close_connection = True
    h.end_headers()

    def envoyer(genre, valeur=None, **plus):
        try:
            h.wfile.write((json.dumps(dict(t=genre, v=valeur, **plus), ensure_ascii=False) + "\n").encode())
            h.wfile.flush()
        except OSError:
            arret.set()

    def evenement(genre, valeur):
        envoyer(genre, hydrater(m, valeur) if genre == "blocs" else valeur)

    try:
        cfg = T.load_config()
        envoyer("debut", cid)
        limite = None
        if moteur.binaire() and (not moteur.en_marche() or moteur.modele(cfg)):
            try:
                r = agent.demander(con, cfg, m, cid, question, page, article, evenement, arret)
            except moteur.Indisponible as e:
                limite = str(e)
        else:
            limite = "L’IA locale n’est pas installée. Réponse limitée au calcul simple. Lance Installer_IA.command pour l’activer."
        if limite:
            envoyer("reset")
            r = _secours(con, cfg, question, page.split("?")[0])
            r["blocs"].append(O.note(limite))
            agent.enregistrer(m, cid, question, r)
        envoyer("fin", r["texte"], blocs=hydrater(m, r["blocs"]), navigation=r["navigation"] if r["navigation"] in PAGES or str(r["navigation"]).startswith("/t?name=") else None, suggestions=suites(r),
                etats=M.etats(m, cid))
    except Exception as e:
        T.log(f"Copilote : erreur {type(e).__name__}")
        envoyer("erreur", "La réponse a échoué. Rien n’a été modifié. Réessaie.")
    finally:
        with _verrou:
            _arrets.pop(cid, None)
        m.close()
        con.close()


def page():
    return """<div class="top"><div><h1>Copilote</h1><p class="sub">Pose ta question comme à un associé. Il lit ton carnet, tes filtres et le marché observé, sur ce Mac.</p></div></div>
<div id="copilote-page" class="cop-page"></div>"""


WIDGET = '<div id="vt-copilot"></div><script src="/copilote.js" defer></script>'
