"""Autorisation locale à usage unique. Aucune route HTTP ne délivre de droit de paiement."""
import base64
import getpass
import hashlib
import hmac
import json
import os
import secrets
import stat
import sys
import time
from pathlib import Path
from datetime import datetime, timezone

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from .db import fetch_one

KEY = Path.home() / ".vinted-tracker" / "autorisation.key"


def ensure(con):
    con.execute("""CREATE TABLE IF NOT EXISTS vt_guard (
        id INTEGER PRIMARY KEY CHECK(id=1), rule_id TEXT, fingerprint TEXT,
        issued INTEGER, expires INTEGER, ceiling INTEGER, used TEXT, epoch INTEGER,
        failures INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0)""")
    con.execute("""CREATE TABLE IF NOT EXISTS vt_guard_log (
        ts INTEGER NOT NULL, event TEXT NOT NULL, ref TEXT)""")


def event(con, name, ref=""):
    con.execute("INSERT INTO vt_guard_log VALUES (?,?,?)", (int(time.time()), name, ref))


def state(con):
    ensure(con)
    return fetch_one(con, "SELECT * FROM vt_guard WHERE id=1") or {}


def stop(con):
    ensure(con)
    with con:
        con.execute("UPDATE vt_guard SET expires=0, fingerprint=NULL WHERE id=1")
        event(con, "Arrêt demandé")


def read_key():
    with os.fdopen(os.open(KEY, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Permissions de clé non sûres")
        key = f.read(33)
    if len(key) != 32:
        raise ValueError("Clé locale invalide")
    return key


def otp(key, now):
    return TOTP(key, 6, hashes.SHA1(), 30).generate(now).decode("ascii")


def signature(key, client, rule, start, end, cap):
    # La clé de signature est distincte du secret inscrit dans le téléphone.
    payload = json.dumps([client, rule, start, end, cap], sort_keys=True, allow_nan=False,
                         default=lambda b: hashlib.sha256(b).hexdigest()).encode()
    return hmac.digest(key, payload, "sha256").hex()


def seed(key):
    return hmac.digest(key, b"tracker-local-otp-v1", "sha256")[:20]


def authorize(con, client, rule, code, cap, seconds):
    from .safety import cents
    if not 60 <= seconds <= 86400 or not isinstance(cap, int) or cap <= 0:
        raise ValueError("Plafond horaire ou durée invalide")
    if (rule["mode"] != "auto" or rule["active"] != 1 or rule["client_id"] != client["id"]
            or client["kill_switch"] or not client["consent_accepted_at"]):
        raise ValueError("Règle ou compte non autorisé")
    cents(rule["max_price_eur"])
    cents(client["per_purchase_limit_eur"])
    if cap > cents(client["daily_limit_eur"]):
        raise ValueError("Le plafond horaire dépasse le plafond journalier")
    key = read_key()
    ensure(con)
    with con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("INSERT OR IGNORE INTO vt_guard(id) VALUES(1)")
        row = state(con)
        now = int(time.time())
        if now < row["blocked"] or (row["epoch"] or 0) >= now // 30:
            return False
        if not hmac.compare_digest(code.encode(), otp(seed(key), now).encode()):
            count = row["failures"] + 1
            con.execute("UPDATE vt_guard SET failures=?,blocked=? WHERE id=1",
                        (count, now+900 if count >= 5 else 0))
            event(con, "Code refusé")
            return False
        if con.execute("""SELECT 1 FROM purchase_jobs WHERE client_id=? AND payment_started_at
                IS NOT NULL AND payment_confirmed_at IS NULL""", (client["id"],)).fetchone():
            raise ValueError("Vérifiez le paiement en attente")
        end = now + seconds
        sig = signature(key, client, rule, now, end, cap)
        con.execute("""UPDATE vt_guard SET rule_id=?,fingerprint=?,issued=?,expires=?,ceiling=?,
            used=NULL,epoch=?,failures=0,blocked=0 WHERE id=1""", (rule["id"],sig,now,end,cap,now//30))
        event(con, "Autorisation unique", rule["id"])
    return True


def allowed(con, job, client, rule, amount=0, final=False):
    row = state(con)
    now = int(time.time())
    if (not row.get("fingerprint") or row["rule_id"] != rule["id"]
            or not row["issued"] <= now < row["expires"]
            or row["used"] != (job["id"] if final else None)):
        return False
    try:
        sig = signature(read_key(), client, rule, row["issued"], row["expires"], row["ceiling"])
        if not hmac.compare_digest(sig, row["fingerprint"]):
            return False
        created = int(datetime.strptime(job["created_at"], "%Y-%m-%dT%H:%M:%SZ")
                      .replace(tzinfo=timezone.utc).timestamp())
        if created < row["issued"] or not 0 <= now-created <= 300:
            return False
        since = datetime.fromtimestamp(now-3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        from .safety import cents
        spent = sum(cents(r[0]) for r in con.execute(
            "SELECT amount_eur FROM purchase_spend WHERE client_id=? AND spent_at>=?", (client["id"],since)))
        if spent + amount > row["ceiling"]:
            return False
        errors = con.execute("""SELECT COUNT(*) FROM purchase_jobs WHERE client_id=?
            AND status IN ('failed','action_requise') AND updated_at>=? AND id<>?
            AND COALESCE(error_code,'') <> 'guard_locked'""",
            (client["id"], datetime.fromtimestamp(now-900, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), job["id"])).fetchone()[0]
        return errors < 3
    except (OSError, TypeError, ValueError, OverflowError):
        return False


def consume(con, job):
    if con.execute("UPDATE vt_guard SET used=? WHERE id=1 AND used IS NULL AND expires>?",
                   (job["id"], int(time.time()))).rowcount != 1:
        return False
    event(con, "Tentative réservée", job["id"])
    return True


def main():
    import tracker
    from .safety import cents
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("Terminal interactif local requis")
    if sys.argv[1:] == ["init"]:
        KEY.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        secret = secrets.token_bytes(32)
        with os.fdopen(os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(secret)
        print("Inscrivez ce secret dans votre application d’authentification personnelle. Ne le partagez pas.")
        print(base64.b32encode(seed(secret)).decode())
        return
    con = tracker.db()
    try:
        if sys.argv[1:] == ["stop"]:
            stop(con)
            return
        if len(sys.argv) != 3 or sys.argv[1] != "autoriser":
            raise SystemExit("Usage : python3 -m purchase.protection init | stop | autoriser ID_REGLE")
        rule = fetch_one(con, "SELECT * FROM purchase_rules WHERE id=?", (sys.argv[2],))
        if not rule:
            raise SystemExit("Règle absente")
        client = fetch_one(con, "SELECT * FROM purchase_clients WHERE id=?", (rule["client_id"],))
        if not client:
            raise SystemExit("Compte absent")
        print("Une seule tentative, frais inclus. Vérifiez le compte, les critères et les plafonds.")
        print(ascii(client["name"]), ascii(rule))
        print("Par achat / jour / semaine / mois en euros", [client[k+"_limit_eur"] for k in ("per_purchase","daily","weekly","monthly")])
        cap = cents(input("Plafond sur une heure en euros : ").replace(",", "."))
        duration = int(input("Durée en minutes (1 à 1440) : ")) * 60
        code = getpass.getpass("Code à six chiffres : ")
        if not authorize(con, client, rule, code, cap, duration):
            raise SystemExit("Autorisation refusée ou temporairement verrouillée")
        print("Autorisation enregistrée. Les interrupteurs du tracker restent inchangés.")
    finally:
        con.close()


if __name__ == "__main__":
    main()
