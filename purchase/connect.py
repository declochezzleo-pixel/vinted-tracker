"""Connexion guidée Vinted sans collecter le mot de passe."""
from __future__ import annotations

import threading
from datetime import datetime, timezone

from .crypto import encrypt_json
from .db import insert, now_iso, update

try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None

SESSIONS = {}
LOCK = threading.Lock()


def start(con, client_id):
    if sync_playwright is None:
        raise RuntimeError("Playwright n'est pas installé")
    with LOCK:
        current = SESSIONS.get(client_id)
        if current and current.get("status") == "waiting":
            return current
        state = {"status": "waiting", "message": "Connecte-toi dans la fenêtre Vinted, puis clique sur « J'ai terminé ».", "finish": False}
        SESSIONS[client_id] = state
    threading.Thread(target=_run, args=(client_id,), daemon=True).start()
    return state


def status(client_id):
    with LOCK:
        return dict(SESSIONS.get(client_id, {"status": "idle"}))


def _run(client_id):
    try:
        with sync_playwright() as pw:
            try:   # le vrai Google Chrome installé plutôt que le Chromium de test
                browser = pw.chromium.launch(headless=False, channel="chrome")
            except Exception:
                browser = pw.chromium.launch(headless=False)
            context = browser.new_context()
            page = context.new_page()
            page.goto("https://www.vinted.fr/", wait_until="domcontentloaded", timeout=60000)
            with LOCK:
                SESSIONS[client_id] = {"status": "waiting", "message": "Fenêtre Vinted ouverte : connecte-toi puis clique sur « J'ai terminé ».", "finish": False}
            for _ in range(600):
                with LOCK:
                    done = bool(SESSIONS.get(client_id, {}).get("finish"))
                if done:
                    state = context.storage_state()
                    with LOCK:
                        SESSIONS[client_id] = {"status": "ready", "message": "Session Vinted détectée.", "storage_state": state}
                    return
                page.wait_for_timeout(1000)
            with LOCK:
                SESSIONS[client_id] = {"status": "timeout", "message": "Connexion non détectée."}
    except Exception as exc:
        with LOCK:
            SESSIONS[client_id] = {"status": "error", "message": str(exc)[:240]}


def consume(client_id):
    with LOCK:
        s = SESSIONS.get(client_id)
        if not s or s.get("status") != "ready":
            return None
        return s.get("storage_state")


def finish(client_id):
    with LOCK:
        s = SESSIONS.get(client_id)
        if not s or s.get("status") != "waiting":
            return False
        s["finish"] = True
        s["message"] = "Enregistrement de la session…"
        return True


def save_session(con, client_id, storage_state):
    blob = encrypt_json(storage_state)
    update(con, "purchase_clients", "id", client_id, {"session_state": blob, "session_updated_at": now_iso(), "updated_at": now_iso()})
    insert(con, "purchase_audit", {"id": "pa_connect_" + client_id, "job_id": None, "client_id": client_id, "rule_id": None, "item_id": None, "item_url": None, "price_eur": None, "status": "session_connected", "reason": "guided_playwright", "screenshot_path": None, "metadata_json": None, "created_at": now_iso()})
    con.commit()

