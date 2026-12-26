"""Moteur de langage local du Copilote (Ollama privé, port 11435). Rien ne sort du Mac.

Le binaire et les modèles vivent dans ~/Library/Application Support/VintedTracker/ollama, hors du dépôt.
Le moteur démarre à la première question et libère la mémoire après dix minutes d'inactivité.
"""
import atexit
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

DOSSIER = Path.home() / "Library" / "Application Support" / "VintedTracker" / "ollama"
HOTE, PORT = "127.0.0.1", int(os.environ.get("VT_IA_PORT", "11435"))
# Comparé sur ce projet, Mac M5 16 Go en économie d'énergie (evaluation_copilote.py, décembre 2026) :
# gemma4 E4B répond en 11 s environ. gemma4 12B met 30 s sans mieux choisir et sature la mémoire.
# qwen3.5 4B et 9B relisent toutes les consignes à chaque appel (10 à 22 s), ministral-3 8B aussi dès la 2e question.
MODELES = ("gemma4:e4b-it-qat",)
CONTEXTE = 16384
GARDE = "10m"
_processus = None
_verrou = threading.Lock()
_generation = threading.Lock()


class Indisponible(RuntimeError):
    """Le moteur ne peut pas répondre. Le message est destiné à l'utilisateur."""


def binaire():
    for chemin in (DOSSIER / "bin" / "ollama", shutil.which("ollama"),
                   "/Applications/Ollama.app/Contents/Resources/ollama"):
        if chemin and Path(chemin).is_file():
            return str(chemin)
    return None


def _requete(methode, chemin, corps=None, delai=5):
    con = http.client.HTTPConnection(HOTE, PORT, timeout=delai)
    try:
        con.request(methode, chemin, json.dumps(corps) if corps is not None else None,
                    {"Content-Type": "application/json"})
        rep = con.getresponse()
        texte = rep.read()
        if rep.status != 200:
            raise Indisponible("Le moteur local a refusé la demande.")
        return json.loads(texte or b"{}")
    finally:
        con.close()


def en_marche():
    try:
        _requete("GET", "/api/version", delai=1)
        return True
    except (OSError, ValueError, Indisponible, http.client.HTTPException):
        return False


def _arreter():
    if _processus and _processus.poll() is None:
        _processus.terminate()


def demarrer():
    """Lancer le serveur privé une seule fois. Il s'arrête avec le tracker."""
    global _processus
    if en_marche():
        return
    with _verrou:
        if en_marche():
            return
        exe = binaire()
        if not exe:
            raise Indisponible("Le moteur d’IA local n’est pas installé. Lance Installer_IA.command une fois.")
        env = dict(os.environ, OLLAMA_HOST=f"{HOTE}:{PORT}", OLLAMA_MODELS=str(DOSSIER / "models"),
                   OLLAMA_NO_CLOUD="1", OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1",
                   OLLAMA_KEEP_ALIVE=GARDE, OLLAMA_FLASH_ATTENTION="1", OLLAMA_KV_CACHE_TYPE="q8_0")
        DOSSIER.mkdir(parents=True, exist_ok=True)
        with open(DOSSIER / "ollama.log", "ab") as journal:
            _processus = subprocess.Popen([exe, "serve"], env=env, stdout=journal, stderr=journal,
                                          stdin=subprocess.DEVNULL)
        atexit.register(_arreter)
        for _ in range(60):
            if en_marche():
                return
            if _processus.poll() is not None:
                break
            time.sleep(.25)
        raise Indisponible("Le moteur d’IA local n’a pas démarré.")


def installes():
    try:
        return [m["name"] for m in _requete("GET", "/api/tags").get("models", [])]
    except (OSError, ValueError, Indisponible, http.client.HTTPException):
        return []


def modele(cfg=None):
    presents = installes()
    voulu = (cfg or {}).get("copilote_modele")
    for nom in ((voulu,) if voulu else ()) + MODELES:
        if nom in presents:
            return nom
    return None


def statut(cfg=None):
    if not binaire():
        return dict(etat="absent", texte="Moteur d’IA à installer", modele=None)
    if not en_marche():
        return dict(etat="veille", texte="IA locale en veille", modele=None)
    nom = modele(cfg)
    if not nom:
        return dict(etat="absent", texte="Modèle à télécharger", modele=None)
    return dict(etat="pret", texte="IA locale prête", modele=nom)


def discuter(messages, outils=None, cfg=None, sur_texte=None, arret=None, nom=None, temperature=.2,
             max_jetons=900, schema=None, delai=150):
    """Un tour de génération. Renvoie {"content", "tool_calls", "mesures"}.

    `sur_texte` reçoit les morceaux au fil de l'eau, `arret` est un threading.Event consulté entre deux morceaux.
    """
    demarrer()
    nom = nom or modele(cfg)
    if not nom:
        raise Indisponible("Aucun modèle local n’est installé. Lance Installer_IA.command une fois.")
    corps = dict(model=nom, messages=messages, stream=True, think=False, keep_alive=GARDE,
                 options=dict(temperature=temperature, num_ctx=CONTEXTE, num_predict=max_jetons, seed=7))
    if outils:
        corps["tools"] = outils
    if schema:
        corps["format"] = schema
    if not _generation.acquire(timeout=delai):
        raise Indisponible("Une autre analyse est en cours. Réessaie dans un instant.")
    con = http.client.HTTPConnection(HOTE, PORT, timeout=delai)
    texte, appels, mesures = [], [], {}
    try:
        con.request("POST", "/api/chat", json.dumps(corps), {"Content-Type": "application/json"})
        rep = con.getresponse()
        if rep.status != 200:
            raise Indisponible("Le modèle local n’a pas pu répondre (" + rep.read(200).decode("utf-8", "replace") + ").")
        for ligne in rep:
            if arret is not None and arret.is_set():
                break
            if not ligne.strip():
                continue
            bout = json.loads(ligne)
            if bout.get("error"):
                raise Indisponible("Le modèle local s’est interrompu.")
            msg = bout.get("message") or {}
            if msg.get("content"):
                texte.append(msg["content"])
                if sur_texte:
                    sur_texte(msg["content"])
            appels.extend(msg.get("tool_calls") or [])
            if bout.get("done"):
                mesures = {k: bout.get(k) for k in ("prompt_eval_count", "prompt_eval_duration", "eval_count",
                                                     "eval_duration", "load_duration", "total_duration", "done_reason")}
                break
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise Indisponible("Le modèle local n’a pas répondu à temps.") from e
    finally:
        con.close()
        _generation.release()
    return dict(content="".join(texte).strip(), tool_calls=appels, mesures=mesures)


def prechauffer(messages, outils, cfg=None):
    """Charger le modèle et mettre en cache les consignes, pour que la première question soit rapide."""
    try:
        discuter(messages, outils, cfg, max_jetons=1)
    except Indisponible:
        pass
