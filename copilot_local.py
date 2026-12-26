"""Pont local vers Foundation Models. Aucune dépendance réseau, aucune action du modèle."""
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import tempfile
import threading

SOURCE = Path(__file__).with_name("CopiloteLocal.swift")
_LOCK = threading.Lock()
_ROUTES = {
    "pistes": "choisir concrètement des pièces à acheter pour les revendre, définir une stratégie de sourcing, investir son budget, obtenir un plafond par pièce",
    "vendeurs": "repérer les profils de vendeurs à étudier dans le tracker",
    "pilotage": "comprendre les possibilités du Copilote et les actions dans le tracker",
    "simulation": "calcul hypothétique pour une pièce, achat et revente, seuil ou marge selon les prix fournis",
    "objectif": "atteindre une somme, objectif de revenu ou de bénéfice",
    "bilan": "résultats du carnet, revenus passés, ventes personnelles, frais",
    "marques_marche": "marque à privilégier pour vendre ou acheter maintenant, recommandation non personnelle",
    "categories": "type de vêtement qui se revend le mieux, demande du marché par catégorie ou saison",
    "marques": "classement des marques déjà vendues dans mon carnet",
    "niches": "découvrir les pièces et marques qui se revendent sur le marché",
    "tendances": "marques en progression sur le marché",
    "stock": "vêtements à publier, invendus, capital immobilisé",
    "attente": "virements en attente",
    "flux": "trouver des annonces en ligne ou des bonnes affaires dans mon budget",
    "article": "évaluer une annonce sélectionnée ou simuler une offre",
    "notifications": "état du flux, délai, absence de notifications",
    "filtres": "performances de mes filtres",
    "priorites": "tâches à faire aujourd'hui",
    "securite": "état de l'achat automatique et incidents",
    "conseil": "conseil libre, explication, stratégie, discussion ou autre demande"
}


def binary():
    folder = Path.home() / "Library" / "Caches" / "VintedTracker" / "copilot"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = folder / hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:20]
    if not target.is_file():
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            path = Path(temp) / "model"
            subprocess.run(["/usr/bin/swiftc", "-parse-as-library", str(SOURCE), "-o", str(path)],
                           check=True, timeout=16, capture_output=True)
            path.replace(target)
    return target


def generate(instructions, prompt, routing=False):
    if platform.system() != "Darwin" or not _LOCK.acquire(timeout=1):
        return ""
    try:
        payload = dict(instructions=instructions, prompt=prompt, routes=list(_ROUTES) if routing else [], planning=routing=="plan")
        res = subprocess.run([str(binary())], input=json.dumps(payload), text=True, capture_output=True,
                             timeout=8 if routing is True else 16, check=True)
        return res.stdout.strip().replace("**", "")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""
    finally:
        _LOCK.release()


def route(prompt):
    choice = generate("Choisis un sujet pour la dernière question. L'historique sert seulement à comprendre les relances.\n"
                      + "\n".join(f"{k} = {v}" for k,v in _ROUTES.items()), prompt, True)
    return choice if choice in _ROUTES else ""


def plan(prompt):
    """Traduire une question libre en outil(s) autorisé(s), jamais en code exécutable."""
    instructions = """Tu prépares un plan de recherche dans un logiciel de revente de vêtements.
Interprète les fautes, le langage oral et les relances. Ne réponds pas à la question.
Les demandes de classement utilisent les données marché, sauf si l'utilisateur parle de ses propres ventes.
Choisis seulement les sources nécessaires. Si la question est ambiguë même avec le contexte, choisis preciser.
Une demande d’achat pour revendre relève de pistes. Une recherche d’annonces déjà disponibles relève de flux.
Distingue dépenses futures (pistes) et bénéfice à atteindre (objectif). Une question sur les bénéfices passés relève de bilan.
Utilise conseil uniquement pour une technique de vente ou de rédaction, jamais pour inventer des tendances.
Exemples :
Où est bloqué mon argent et combien ai-je vendu ? → stock + bilan.
Dans quoi placer mes cinquante balles cette semaine ? → pistes.
Quelles sont les fringues à dénicher maintenant ? → pistes.
Quel est mon meilleur mois ? → bilan.
Outils disponibles :
""" + "\n".join(f"{key} = {value}" for key,value in _ROUTES.items())
    raw=generate(instructions,prompt,"plan")
    try:
        data=json.loads(raw)
    except (ValueError,TypeError):
        return {}
    if not isinstance(data,dict):
        return {}
    result={k:v for k,v in data.items() if isinstance(v,str)}
    if result.get("source") not in _ROUTES:
        return {}
    if result.get("complement") not in _ROUTES or result["complement"]==result["source"]:
        result.pop("complement",None)
    if result.get("angle") not in {"sourcing","rotation","petit_budget","forte_marge","capital_immobilise","meilleur_mois","pertes","plan_objectif","autre_piste","expliquer_piste"}:
        result.pop("angle",None)
    return result
