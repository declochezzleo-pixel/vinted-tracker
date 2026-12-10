"""Liaison du compte Vinted par l'extension Chrome : la session vient du vrai Chrome de l'utilisateur.

Vinted refuse la connexion dans un navigateur piloté (Playwright) : on ne s'y connecte donc plus.
L'utilisateur se connecte normalement sur vinted.fr dans Chrome ; l'extension envoie les cookies de
vinted.fr au tracker local, authentifiée par le code de liaison (jeton du profil). Aucun mot de passe.
"""
from __future__ import annotations

import io
import os
import secrets
import zipfile

from .crypto import encrypt_json
from .db import fetch_one, insert, now_iso, update

LOGGED = {"refresh_token_web", "v_uid"}
SAMESITE = {"no_restriction": "None", "lax": "Lax", "strict": "Strict"}
EXT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "extension-vinted")


def ensure_columns(con):
    cols = {r[1] for r in con.execute("PRAGMA table_info(purchase_clients)")}
    if "user_agent" not in cols:
        con.execute("ALTER TABLE purchase_clients ADD COLUMN user_agent TEXT")
        con.commit()


def code_for(con, client_id):
    """Code de liaison = jeton du profil ; créé s'il manque."""
    row = fetch_one(con, "SELECT api_token FROM purchase_clients WHERE id=?", (client_id,))
    if not row:
        return None
    if not row.get("api_token"):
        tok = secrets.token_urlsafe(24)
        update(con, "purchase_clients", "id", client_id, {"api_token": tok, "updated_at": now_iso()})
        con.commit()
        return tok
    return row["api_token"]


def default_code(con):
    """Code du profil principal ; crée le profil s'il n'existe pas encore."""
    ensure_columns(con)
    row = fetch_one(con, "SELECT id FROM purchase_clients ORDER BY created_at LIMIT 1")
    if not row:
        cid = "pc_" + secrets.token_hex(8)
        insert(con, "purchase_clients", {"id": cid, "name": "Mon compte Vinted", "api_token": secrets.token_urlsafe(24),
                                         "daily_limit_eur": 0, "weekly_limit_eur": 0, "monthly_limit_eur": 0,
                                         "per_purchase_limit_eur": 0, "kill_switch": 0,
                                         "created_at": now_iso(), "updated_at": now_iso()})
        con.commit()
        return code_for(con, cid)
    return code_for(con, row["id"])


def client_for_code(con, code):
    code = (code or "").strip()
    if len(code) < 16:
        return None
    for c in con.execute("SELECT id, name, api_token FROM purchase_clients WHERE api_token IS NOT NULL").fetchall():
        if secrets.compare_digest(str(c[2]), code):
            return {"id": c[0], "name": c[1]}
    return None


def to_storage_state(cookies):
    """Cookies chrome.cookies → storage_state Playwright. Ne garde que vinted.fr."""
    out = []
    for c in cookies or []:
        if not isinstance(c, dict) or not c.get("name") or not str(c.get("domain", "")).endswith("vinted.fr"):
            continue
        out.append({"name": str(c["name"]), "value": str(c.get("value", "")), "domain": str(c["domain"]),
                    "path": str(c.get("path") or "/"),
                    "expires": float(c["expirationDate"]) if c.get("expirationDate") else -1,
                    "httpOnly": bool(c.get("httpOnly")), "secure": bool(c.get("secure")),
                    "sameSite": SAMESITE.get(str(c.get("sameSite", "")).lower(), "Lax")})
    return {"cookies": out, "origins": []}


def logged_in(state):
    return any(c["name"] in LOGGED for c in state["cookies"])


def save(con, client_id, cookies, user_agent=None):
    """Enregistre la session (chiffrée). Erreur explicite si Chrome n'est pas connecté à Vinted."""
    ensure_columns(con)
    state = to_storage_state(cookies)
    if not state["cookies"]:
        raise ValueError("aucun cookie vinted.fr reçu")
    if not logged_in(state):
        raise ValueError("Chrome n'est pas connecté à Vinted : connecte-toi sur vinted.fr puis relie à nouveau")
    fields = {"session_state": encrypt_json(state), "session_updated_at": now_iso(), "updated_at": now_iso()}
    if user_agent:
        fields["user_agent"] = str(user_agent)[:400]
    update(con, "purchase_clients", "id", client_id, fields)
    insert(con, "purchase_audit", {"id": "pa_link_" + secrets.token_hex(8), "job_id": None, "client_id": client_id,
                                   "rule_id": None, "item_id": None, "item_url": None, "price_eur": None,
                                   "status": "session_connected", "reason": "chrome_extension",
                                   "screenshot_path": None, "metadata_json": None, "created_at": now_iso()})
    con.commit()
    return len(state["cookies"])


def extension_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(EXT_DIR)):
            z.write(os.path.join(EXT_DIR, name), "vinted-tracker-liaison/" + name)
    return buf.getvalue()
