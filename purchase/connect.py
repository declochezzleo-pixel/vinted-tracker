"""Connexion Vinted en un bouton, dans une vraie fenêtre Google Chrome.

Vinted bloque la connexion dans un navigateur piloté (Chromium de Playwright). On ouvre donc le vrai Chrome,
avec un profil séparé réservé au tracker (.chrome-vinted, jamais publié) : l'utilisateur s'y connecte
lui-même. Le tracker ne lit que les cookies de vinted.fr, par le port de débogage local, et détecte seul
la connexion. Le profil garde la session : les fois suivantes, la fenêtre est déjà connectée.
Aucun mot de passe n'est lu ni enregistré.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time

from .db import insert, now_iso

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE = os.path.join(BASE, ".chrome-vinted")
PORT = 9333
LOGGED = {"refresh_token_web", "v_uid"}
CHROME_PATHS = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))

SESSIONS = {}
LOCK = threading.Lock()


def chrome_path():
    for p in CHROME_PATHS:
        if os.path.exists(p):
            return p
    return shutil.which("google-chrome") or shutil.which("google-chrome-stable") or shutil.which("chromium")


def _set(client_id, **state):
    with LOCK:
        SESSIONS[client_id] = state


def start(con, client_id):
    with LOCK:
        cur = SESSIONS.get(client_id)
        if cur and cur.get("status") == "waiting":
            return dict(cur)
    exe = chrome_path()
    if not exe:
        _set(client_id, status="error", message="Google Chrome est introuvable sur ce Mac : installe-le, puis réessaie.")
        return status(client_id)
    _set(client_id, status="waiting", message="Fenêtre Chrome ouverte : connecte-toi à Vinted, la liaison se fera toute seule.")
    threading.Thread(target=_run, args=(client_id, exe), daemon=True).start()
    return status(client_id)


def status(client_id):
    with LOCK:
        s = dict(SESSIONS.get(client_id, {"status": "idle"}))
    s.pop("storage_state", None)
    return s


def _cookies(page_ctx):
    return page_ctx.cookies(["https://www.vinted.fr"])


def _run(client_id, exe, timeout_s=900, launcher=None, connector=None):
    """Ouvre Chrome, attend la connexion à Vinted (cookie de session), enregistre la session."""
    proc = None
    try:
        os.makedirs(PROFILE, exist_ok=True)
        args = [exe, f"--user-data-dir={PROFILE}", f"--remote-debugging-port={PORT}", "--no-first-run",
                "--no-default-browser-check", "https://www.vinted.fr/"]
        proc = (launcher or (lambda a: subprocess.Popen(a, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)))(args)
        if connector is None:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                browser = None
                for _ in range(30):                      # Chrome met quelques secondes à ouvrir son port
                    try:
                        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
                        break
                    except Exception:
                        time.sleep(1)
                if browser is None:
                    raise RuntimeError("Chrome ne répond pas. Ferme toutes les fenêtres Chrome du tracker et réessaie.")
                _wait(client_id, lambda: _cookies(browser.contexts[0]), timeout_s)
        else:
            _wait(client_id, connector, timeout_s)
    except Exception as exc:
        _set(client_id, status="error", message=str(exc)[:240])
    finally:
        if proc is not None:
            try:
                proc.terminate()   # referme la fenêtre du tracker ; le profil garde la session pour la prochaine fois
            except Exception:
                pass


def _wait(client_id, read_cookies, timeout_s):
    end = time.time() + timeout_s
    while time.time() < end:
        with LOCK:
            if SESSIONS.get(client_id, {}).get("status") != "waiting":
                return                                   # annulé
        cookies = [c for c in read_cookies() if str(c.get("domain", "")).endswith("vinted.fr")]
        if any(c["name"] in LOGGED for c in cookies):
            time.sleep(2)                                # laisse Vinted poser le reste de la session
            cookies = [c for c in read_cookies() if str(c.get("domain", "")).endswith("vinted.fr")]
            _set(client_id, status="ready", message="Connexion détectée, enregistrement…",
                 storage_state={"cookies": cookies, "origins": []})
            _save_ready(client_id)
            return
        time.sleep(2)
    _set(client_id, status="timeout", message="Pas de connexion détectée en 15 minutes. Réessaie.")


# Enregistrement automatique : le serveur branche ici sa fonction (base de données).
ON_READY = None


def _save_ready(client_id):
    state = consume(client_id)
    if state and ON_READY:
        ON_READY(client_id, state)
        _set(client_id, status="linked", message="Compte Vinted relié. Tu peux fermer la fenêtre Chrome.")


def consume(client_id):
    with LOCK:
        s = SESSIONS.get(client_id)
        if not s or s.get("status") != "ready":
            return None
        return s.get("storage_state")


def finish(client_id):
    """Compatibilité : la détection est automatique, « J'ai terminé » n'est plus nécessaire."""
    with LOCK:
        return bool(SESSIONS.get(client_id))


def save_session(con, client_id, storage_state):
    from .crypto import encrypt_json
    from .db import update
    update(con, "purchase_clients", "id", client_id, {"session_state": encrypt_json(storage_state),
                                                       "session_updated_at": now_iso(), "updated_at": now_iso()})
    insert(con, "purchase_audit", {"id": "pa_connect_" + client_id + "_" + str(int(time.time())), "job_id": None,
                                   "client_id": client_id, "rule_id": None, "item_id": None, "item_url": None,
                                   "price_eur": None, "status": "session_connected", "reason": "chrome_window",
                                   "screenshot_path": None, "metadata_json": None, "created_at": now_iso()})
    con.commit()
