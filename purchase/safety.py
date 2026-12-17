"""Barrières de paiement. Aucun accès réseau, aucun clic."""
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
from .db import fetch_one, now_iso
from .limits import check_limits
from . import protection, analysis


def cents(value):
    try:
        n = Decimal(str(value))
        if n.is_finite() and 0 < n <= 99999999 and n * 100 == int(n * 100):
            return int(n * 100)
    except (ValueError, InvalidOperation, OverflowError):
        pass
    raise ValueError("montant invalide")


def trusted(url, item=None):
    if not isinstance(url, str) or any(c.isspace() or c in "\\\x00" for c in url):
        return False
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    if u.scheme != "https" or u.netloc not in ("www.vinted.fr", "vinted.fr"):
        return False
    if item is None:
        return True
    return bool(re.fullmatch(r"/items/[1-9][0-9]*(?:-[^/]*)?/?", u.path)
                and u.path.split("/")[2].split("-")[0] == str(item))


def valid(job, client, rule, cfg):
    return bool(cfg.get("purchase_enabled") is True
                and cfg.get("purchase_global_kill_switch", False) is False
                and client and rule and client["id"] == job["client_id"] == rule["client_id"]
                and rule["id"] == job["rule_id"] and rule["active"] == 1
                and rule["mode"] in ("dry_run", "manual", "auto")
                and client["kill_switch"] == 0 and client["consent_accepted_at"]
                and job["currency"] == "EUR" and not job["payment_started_at"]
                and not job["payment_confirmed_at"] and trusted(job["item_url"], job["item_id"]))


def reserve(con, job, client, rule, total, load_config):
    """Sérialise les contrôles et réserve une seule tentative avant toute soumission."""
    if con.in_transaction:
        return False
    try:
        if not protection.allowed(con, job, client, rule, cents(total)):
            return False
        reason = analysis.veto(con, job, rule, cents(total))
        if reason:
            with con:
                protection.event(con, reason, job["id"])
            return False
    except (ValueError, KeyError, TypeError):
        return False
    con.execute("BEGIN IMMEDIATE")
    try:
        current = fetch_one(con, "SELECT * FROM purchase_jobs WHERE id=?", (job["id"],))
        account = fetch_one(con, "SELECT * FROM purchase_clients WHERE id=?", (job["client_id"],))
        policy = fetch_one(con, "SELECT * FROM purchase_rules WHERE id=?", (job["rule_id"],))
        if not current or account != client or policy != rule or policy["mode"] != "auto":
            return False
        for key in ("client_id", "rule_id", "item_id", "item_url", "price_eur", "currency",
                    "attempt", "locked_at", "locked_by", "created_at", "brand", "title", "size",
                    "seller_rating", "seller_country", "condition"):
            if current[key] != job[key]:
                return False
        if not current["locked_by"] or current["status"] != "running" or not valid(current, account, policy, load_config()):
            return False
        if policy["purchased_quantity"] >= policy["max_quantity"]:
            return False
        amount = cents(total)
        if not cents(current["price_eur"]) <= amount <= cents(policy["max_price_eur"]):
            return False
        for key in ("per_purchase_limit_eur", "daily_limit_eur", "weekly_limit_eur", "monthly_limit_eur"):
            if key in ("per_purchase_limit_eur", "daily_limit_eur") or account[key] != 0:
                cents(account[key])
        if not protection.allowed(con, current, account, policy, amount):
            return False
        if not check_limits(con, account, amount / 100)[0]:
            return False
        if con.execute("""SELECT 1 FROM purchase_jobs WHERE payment_started_at IS NOT NULL
            AND (item_id=? OR (client_id=? AND payment_confirmed_at IS NULL)) LIMIT 1""",
            (current["item_id"], account["id"])).fetchone():
            return False
        stamp = now_iso()
        changed = con.execute("""UPDATE purchase_jobs SET payment_started_at=?,updated_at=?,
            error_code='payment_uncertain',error_message='Vérifier la commande sur Vinted'
            WHERE id=? AND payment_started_at IS NULL AND status='running'""",
            (stamp, stamp, job["id"])).rowcount
        if changed != 1 or not protection.consume(con, current):
            return False
        con.commit()
        job["payment_started_at"] = stamp
        return True
    except (KeyError, ValueError, TypeError):
        return False
    finally:
        if con.in_transaction:
            con.rollback()

def still_authorized(con, job, client, rule, load_config):
    cfg = load_config()
    return (protection.allowed(con, job, client, rule, final=True)
            and cfg.get("purchase_enabled") is True
            and cfg.get("purchase_global_kill_switch", False) is False
            and fetch_one(con, "SELECT * FROM purchase_clients WHERE id=?", (client["id"],)) == client
            and fetch_one(con, "SELECT * FROM purchase_rules WHERE id=?", (rule["id"],)) == rule
            and bool(con.execute("""SELECT 1 FROM purchase_jobs WHERE id=? AND status='running'
                AND payment_started_at=? AND locked_by=?""",
                (job["id"], job["payment_started_at"], job["locked_by"])).fetchone()))
