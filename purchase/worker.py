from __future__ import annotations

import os
import re
from . import safety
import json
import time
import uuid
import random
import threading
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

from .db import fetch_one, fetch_all, insert, update, now_iso
from .crypto import encrypt_json, decrypt_json
from .limits import check_limits
from .notifications import notify

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    HAS_PLAYWRIGHT = True
except Exception:
    HAS_PLAYWRIGHT = False

WORKER_ID = f"pw-{uuid.uuid4().hex[:8]}"
_PROXY_LOCK = threading.Lock()
_PROXY_LAST = {}  # proxy_key -> [timestamps]


def _log(log, msg):
    log(f"[ACHAT][worker] {msg}")


def _jitter(a=0.4, b=1.2):
    time.sleep(random.uniform(a, b))


def _sleep_human(short=False):
    if short:
        time.sleep(random.uniform(0.2, 0.6))
    else:
        time.sleep(random.uniform(0.8, 2.2))


def _screenshot(page, job_id: str, label: str) -> str | None:
    # Ne pas archiver les adresses, sessions ou détails de paiement.
    return None


def _audit(con, *, job=None, client_id, rule_id=None, item_id=None, item_url=None, price_eur=None, status, reason=None, screenshot_path=None, meta=None):
    insert(con, "purchase_audit", {
        "id": "pa_" + uuid.uuid4().hex[:16],
        "job_id": (job or {}).get("id") if isinstance(job, dict) else job,
        "client_id": client_id,
        "rule_id": rule_id,
        "item_id": item_id,
        "item_url": item_url,
        "price_eur": price_eur,
        "status": status,
        "reason": (reason or "")[:500] if reason else None,
        "screenshot_path": screenshot_path,
        "metadata_json": json.dumps(meta, ensure_ascii=False) if meta else None,
        "created_at": now_iso(),
    })
    con.commit()


def _set_job(con, job_id, **fields):
    fields["updated_at"] = now_iso()
    keys = list(fields.keys())
    sql = f"UPDATE purchase_jobs SET {', '.join([k+'=?' for k in keys])} WHERE id=?"
    con.execute(sql, [fields[k] for k in keys] + [job_id])
    con.commit()


def _proxy_key(client):
    p = (client.get("proxy_url") or "").strip()
    return p or "__direct__"


def _proxy_allow(client) -> bool:
    limit = int(os.environ.get("PURCHASE_PROXY_RATE_PER_MINUTE", "6") or "6")
    if limit <= 0:
        return True
    key = _proxy_key(client)
    now = time.time()
    with _PROXY_LOCK:
        arr = [t for t in _PROXY_LAST.get(key, []) if now - t < 60]
        if len(arr) >= limit:
            _PROXY_LAST[key] = arr
            return False
        arr.append(now)
        _PROXY_LAST[key] = arr
        return True


def _domain_for_url(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        return host or "www.vinted.fr"
    except Exception:
        return "www.vinted.fr"


def _load_storage_state(client: dict):
    blob = client.get("session_state")
    if not blob:
        return None
    try:
        return decrypt_json(blob)
    except Exception:
        return None


def _save_storage_state(con, client_id: str, state: dict):
    blob = encrypt_json(state)
    con.execute("UPDATE purchase_clients SET session_state=?, session_updated_at=?, updated_at=? WHERE id=?",
                (blob, now_iso(), now_iso(), client_id))
    con.commit()


def _is_captcha(page) -> bool:
    try:
        content = page.content().lower()
    except Exception:
        return False
    markers = ["captcha", "verify you are human", "unusual traffic", "challenge", "cloudflare", "hcaptcha", "recaptcha"]
    return any(m in content for m in markers)


def _is_login_page(page) -> bool:
    url = (page.url or "").lower()
    if "/member/login" in url or "/auth" in url:
        return True
    try:
        body = page.content().lower()
    except Exception:
        return False
    return "se connecter" in body and "mot de passe" in body


def _extract_price_eur(page) -> float | None:
    loc = page.locator('[data-testid="item-price"]:visible')
    if loc.count() != 1:
        return None
    match = re.fullmatch(r"([0-9]+(?:[,.][0-9]{1,2})?)\s*€", loc.inner_text().strip())
    return float(match[1].replace(",", ".")) if match else None


def _is_available(page) -> bool:
    try:
        body = page.content().lower()
    except Exception:
        return False
    sold_markers = ["cet article n'est plus disponible", "vendu", "sold", "article indisponible", "n’est plus disponible"]
    if any(m in body for m in sold_markers):
        # avoid false positive when page just contains "vendu" in unrelated area by checking buy button absence
        try:
            buy = page.get_by_role("button", name=lambda n: n and "acheter" in n.lower())
            if buy.count() == 0:
                return False
        except Exception:
            return False
    # buy button presence is strong signal
    for name in ("Acheter", "Buy", "Kaufen", "Comprar"):
        try:
            if page.get_by_role("button", name=name).count() > 0:
                return True
        except Exception:
            pass
    try:
        if page.locator('button[data-testid*="buy"], button[data-testid*="checkout"]').count() > 0:
            return True
    except Exception:
        pass
    # if no explicit sold marker and page loaded, assume available but uncertain
    return not any(m in body for m in ["cet article n'est plus disponible", "article indisponible"])


def _click_buy(page):
    loc = page.get_by_role("button", name="Acheter", exact=True)
    if loc.count() != 1 or not loc.is_enabled():
        return False
    loc.click(timeout=5000)
    return True


def _select_shipping(page, default_mode: str | None):
    if not default_mode:
        return True
    loc = page.get_by_role("radio", name=default_mode.strip(), exact=True)
    if loc.count() != 1:
        return False
    loc.check(timeout=3000)
    return loc.is_checked()


def _checkout(page, item_id):
    """Refuser les pages sans preuve de l'article et du total TTC en euros."""
    if not safety.trusted(page.url) or not re.fullmatch(r"/checkout(?:/[^/]*)*/?", urlparse(page.url).path):
        return None
    links = page.locator('a[href*="/items/"]:visible')
    if links.count() != 1 or not safety.trusted(links.evaluate("el => el.href"), item_id):
        return None
    buttons = page.get_by_role("button", name=re.compile(r"^Payer [0-9]+[,.][0-9]{2}\s*€$"))
    if buttons.count() != 1 or not buttons.is_enabled():
        return None
    label = buttons.inner_text().strip()
    match = re.fullmatch(r"Payer ([0-9]+[,.][0-9]{2})\s*€", label)
    if not match:
        return None
    return label, float(match[1].replace(",", "."))


def _classify_network_error(exc: Exception) -> bool:
    msg = (str(exc) or "").lower()
    markers = ["timeout", "net::", "network", "connection", "dns", "econn", "socket", "temporar", "navigation"]
    return any(m in msg for m in markers)


def process_job(con, log, job: dict) -> None:
    client = fetch_one(con, "SELECT * FROM purchase_clients WHERE id=?", (job["client_id"],))
    rule = fetch_one(con, "SELECT * FROM purchase_rules WHERE id=?", (job["rule_id"],))
    if not client or not rule:
        _set_job(con, job["id"], status="failed", error_code="missing_data", error_message="client_or_rule_missing", completed_at=now_iso())
        _audit(con, job=job, client_id=job["client_id"], rule_id=job.get("rule_id"), item_id=job.get("item_id"), item_url=job.get("item_url"), price_eur=job.get("price_eur"), status="failed", reason="client_or_rule_missing")
        return

    def fail(status, code, reason, shot=None, meta=None, notify_event=None):
        _set_job(con, job["id"], status=status, error_code=code, error_message=reason, completed_at=now_iso() if status in ("failed","action_requise","skipped","paid","dry_run_ok","manual_confirmation_required") else None)
        _audit(con, job=job, client_id=client["id"], rule_id=rule["id"], item_id=job["item_id"], item_url=job["item_url"], price_eur=job.get("price_eur"), status=status, reason=reason, screenshot_path=shot, meta=meta)
        if notify_event:
            notify(con, log, client["id"], notify_event, {"job_id": job["id"], "rule_id": rule["id"], "item_id": job["item_id"], "url": job["item_url"], "reason": reason, "status": status, "price_eur": job.get("price_eur")})

    if rule["mode"] == "auto" and not HAS_PLAYWRIGHT:
        fail("failed", "playwright_missing", "playwright_non_installe", notify_event="echec")
        return

    if int(client.get("kill_switch") or 0) == 1:
        fail("skipped", "kill_switch_client", "kill_switch_client_actif", notify_event="echec")
        return
    cfg = {}
    try:
        import tracker as T
        cfg = T.load_config()
    except Exception:
        cfg = {}
    if not safety.valid(job, client, rule, cfg):
        fail("action_requise", "unsafe_job", "verification_achat_requise")
        return
    if rule["mode"] == "auto" and not safety.protection.allowed(con, job, client, rule):
        fail("action_requise", "guard_locked", "Autorisation absente, expirée ou seuil de sécurité atteint")
        return
    if bool(cfg.get("purchase_global_kill_switch")):
        fail("skipped", "kill_switch_global", "kill_switch_global_actif", notify_event="echec")
        return
    if not client.get("consent_accepted_at"):
        fail("skipped", "consent_missing", "consentement_manquant", notify_event="action_requise")
        return
    # Les simulations et propositions manuelles ne lancent jamais de navigateur.
    if rule["mode"] in ("dry_run", "manual"):
        import pilotage
        try:
            item = fetch_one(con, "SELECT * FROM items WHERE id=? ORDER BY live_seq DESC LIMIT 1", (job["item_id"],))
            total = pilotage.cost(item, cfg) if item else None
            if total is None:
                raise ValueError()
            allowed, reason = check_limits(con, client, total/100)
            if not allowed or total > safety.cents(rule["max_price_eur"]) or rule["purchased_quantity"] >= rule["max_quantity"]:
                fail("skipped", "limit", "Plafond estimé ou quantité dépassés")
                return
            reason = safety.analysis.veto(con, job, rule, total)
            if reason:
                fail("skipped", "prudence", reason)
                return
            state = "dry_run_ok" if rule["mode"] == "dry_run" else "awaiting_manual_confirmation"
            fail(state, "local_review", "Coût estimé "+pilotage.money(total)+" · aucun paiement envoyé",
                 meta={"estimated_total": total}, notify_event="simulation" if state=="dry_run_ok" else "action_requise")
        except (ValueError,TypeError,ArithmeticError):
            fail("skipped", "unknown", "Coût impossible à vérifier")
        return
    if not _proxy_allow(client):
        _set_job(con, job["id"], status="queued", error_code="proxy_rate_limited", error_message="debit_proxy_limite", next_run_at=now_iso(), locked_at=None, locked_by=None)
        con.commit()
        return

    ok_limit, limit_reason = check_limits(con, client, job.get("price_eur"))
    if not ok_limit:
        fail("skipped", "spending_limit", limit_reason, notify_event="plafond_atteint")
        return

    if int(rule.get("purchased_quantity") or 0) >= int(rule.get("max_quantity") or 0):
        fail("skipped", "quantity_reached", "quantite_max_atteinte")
        return

    storage_state = _load_storage_state(client)
    if not storage_state:
        fail("action_requise", "session_missing", "session_expiree_reconnexion_requise", notify_event="action_requise")
        return

    dry_run = (rule.get("mode") == "dry_run")
    manual_confirm = (rule.get("mode") == "manual")
    headless = os.environ.get("PURCHASE_HEADLESS", "1") != "0"
    timeout_ms = int(os.environ.get("PURCHASE_BROWSER_TIMEOUT_MS", "45000") or "45000")
    proxy_url = (client.get("proxy_url") or "").strip() or None
    # Même navigateur annoncé que le Chrome d'où vient la session (extension de liaison), sinon une valeur par défaut.
    user_agent = (client.get("user_agent") or "").strip() or \
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

    shot = None
    browser = context = page = None
    try:
        with sync_playwright() as p:
            launch_args = {"headless": headless}
            if proxy_url:
                launch_args["proxy"] = {"server": proxy_url}
            browser = p.chromium.launch(**launch_args)
            context = browser.new_context(service_workers="block", storage_state=storage_state, user_agent=user_agent, locale="fr-FR")
            context.set_default_timeout(timeout_ms)
            context.route("**/*", lambda route: route.abort() if route.request.is_navigation_request()
                          and not safety.trusted(route.request.url) else route.continue_())
            page = context.new_page()
            _sleep_human()
            page.goto(job["item_url"], wait_until="domcontentloaded")
            _sleep_human()

            if _is_captcha(page):
                shot = _screenshot(page, job["id"], "captcha")
                fail("action_requise", "captcha", "captcha_ou_challenge_detecte", shot=shot, notify_event="action_requise")
                return
            if _is_login_page(page):
                shot = _screenshot(page, job["id"], "session_expiree")
                fail("action_requise", "session_expired", "session_expiree_reconnexion_requise", shot=shot, notify_event="action_requise")
                return

            if not _is_available(page):
                shot = _screenshot(page, job["id"], "indisponible")
                fail("skipped", "not_available", "annonce_indisponible", shot=shot, notify_event="echec")
                return

            live_price = _extract_price_eur(page)
            price_ref = live_price
            if price_ref is None:
                shot = _screenshot(page, job["id"], "prix_inconnu")
                fail("action_requise", "price_unknown", "prix_inconnu", shot=shot, notify_event="action_requise")
                return
            if float(price_ref) > float(rule["max_price_eur"]) + 1e-9:
                shot = _screenshot(page, job["id"], "prix_depasse")
                fail("skipped", "price_changed", "prix_superieur_au_max", shot=shot, meta={"live_price_eur": price_ref}, notify_event="echec")
                return

            # Recheck limits with live price before any payment action
            ok_limit2, limit_reason2 = check_limits(con, client, price_ref)
            if not ok_limit2:
                shot = _screenshot(page, job["id"], "plafond")
                fail("skipped", "spending_limit", limit_reason2, shot=shot, meta={"live_price_eur": price_ref}, notify_event="plafond_atteint")
                return

            _sleep_human()
            if not safety.trusted(page.url, job["item_id"]) or safety.cents(price_ref) != safety.cents(job["price_eur"]):
                fail("action_requise", "listing_changed", "annonce_ou_prix_modifie")
                return
            if not dry_run and not manual_confirm and not safety.protection.allowed(con, job, client, rule):
                fail("action_requise", "guard_locked", "Achat suspendu")
                return
            if not _click_buy(page):
                shot = _screenshot(page, job["id"], "buy_introuvable")
                fail("action_requise", "buy_button_missing", "bouton_acheter_introuvable", shot=shot, notify_event="action_requise")
                return
            _sleep_human()
            if _is_captcha(page):
                shot = _screenshot(page, job["id"], "captcha_checkout")
                fail("action_requise", "captcha", "captcha_ou_challenge_detecte", shot=shot, notify_event="action_requise")
                return

            if not safety.trusted(page.url) or not _select_shipping(page, client.get("default_shipping_mode")):
                fail("action_requise", "shipping", "livraison_non_verifiee")
                return
            if not dry_run and not manual_confirm:
                checkout = _checkout(page, job["item_id"])
                if not checkout or not safety.reserve(con, job, client, rule, checkout[1], T.load_config):
                    fail("action_requise", "payment_blocked", "total_plafond_ou_autorisation_non_verifie")
                    return
                label, total = checkout
                if _checkout(page, job["item_id"]) != checkout or not safety.still_authorized(con, job, client, rule, T.load_config):
                    fail("action_requise", "payment_uncertain", "commande_modifiee_apres_reservation")
                    return
                # Une seule tentative. Un clic ne confirme jamais un débit.
                page.get_by_role("button", name=label, exact=True).click(timeout=5000)
                fail("action_requise", "payment_uncertain", "soumission_a_verifier_sur_vinted",
                     meta={"total_eur": total}, notify_event="action_requise")
                return

            result_status, result_reason = (("dry_run_ok", "simulation_terminee_avant_paiement")
                                            if dry_run else ("manual_confirmation_required", "confirmation_manuelle_requise"))

            if result_status == "dry_run_ok":
                _set_job(con, job["id"], status="dry_run_ok", error_code=None, error_message=result_reason, completed_at=now_iso())
                _audit(con, job=job, client_id=client["id"], rule_id=rule["id"], item_id=job["item_id"], item_url=job["item_url"], price_eur=price_ref, status="dry_run_ok", reason=result_reason, screenshot_path=shot, meta={"live_price_eur": price_ref, "mode": rule.get("mode")})
                notify(con, log, client["id"], "simulation", {"job_id": job["id"], "rule_id": rule["id"], "item_id": job["item_id"], "url": job["item_url"], "price_eur": price_ref})
                return

            if result_status == "manual_confirmation_required":
                meta = {"live_price_eur": price_ref, "mode": rule.get("mode")}
                _set_job(con, job["id"], status="awaiting_manual_confirmation", error_code=None, error_message=result_reason)
                _audit(con, job=job, client_id=client["id"], rule_id=rule["id"], item_id=job["item_id"], item_url=job["item_url"], price_eur=price_ref, status="awaiting_manual_confirmation", reason=result_reason, screenshot_path=shot, meta=meta)
                notify(con, log, client["id"], "action_requise", {"job_id": job["id"], "rule_id": rule["id"], "item_id": job["item_id"], "url": job["item_url"], "price_eur": price_ref, "reason": result_reason})
                return

            fail("action_requise", "payment_not_confirmed", result_reason, shot=shot, meta={"live_price_eur": price_ref}, notify_event="action_requise")
            return
    except Exception as e:
        is_net = _classify_network_error(e)
        shot = None
        try:
            if page is not None:
                shot = _screenshot(page, job["id"], "erreur")
        except Exception:
            pass
        # No retry if payment may have started
        if job.get("payment_started_at"):
            fail("action_requise", "payment_uncertain", "verification_manuelle_requise", shot=shot, notify_event="action_requise")
            return
        if is_net and int(job.get("attempt") or 0) < int(job.get("max_attempts") or 2):
            _set_job(con, job["id"], status="queued", error_code="network_error", error_message=type(e).__name__, next_run_at=now_iso(), locked_at=None, locked_by=None)
            _audit(con, job=job, client_id=client["id"], rule_id=rule["id"], item_id=job["item_id"], item_url=job["item_url"], price_eur=job.get("price_eur"), status="retry_scheduled", reason=type(e).__name__, screenshot_path=shot, meta={"network": True})
            return
        fail("failed", "network_error" if is_net else "error", type(e).__name__, shot=shot, notify_event="echec")
        return
    finally:
        try:
            if context:
                context.close()
        except Exception:
            pass
        try:
            if browser:
                browser.close()
        except Exception:
            pass


def worker_loop(log, stop_event):
    import tracker as T
    _log(log, "démarré")
    next_cleanup = 0
    while not stop_event.is_set():
        con = None
        try:
            cfg = T.load_config()
            disabled = cfg.get("purchase_enabled") is not True
            if disabled and time.monotonic() < next_cleanup:
                stop_event.wait(2)
                continue
            next_cleanup = time.monotonic() + 30
            con = T.db()
            con.execute("""UPDATE purchase_jobs SET status='action_requise',error_code='payment_uncertain'
                           WHERE status='running' AND payment_started_at IS NOT NULL AND payment_confirmed_at IS NULL
                           AND payment_started_at <= ?""", ((datetime.now(timezone.utc)-timedelta(minutes=10)).strftime('%Y-%m-%dT%H:%M:%SZ'),))
            # release stale locks: jobs running > 10 min back to queued only if no payment started
            cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime('%Y-%m-%dT%H:%M:%SZ')
            con.execute("""UPDATE purchase_jobs SET status='queued', locked_at=NULL, locked_by=NULL, updated_at=?,
                                  error_code='stale_lock', error_message='lock_expire'
                           WHERE status='running' AND payment_started_at IS NULL
                             AND locked_at IS NOT NULL AND locked_at <= ?""", (now_iso(), cutoff))
            con.commit()

            if disabled or cfg.get("purchase_global_kill_switch"):
                stop_event.wait(2)
                continue

            from .queue import claim_next_job
            job = claim_next_job(con, WORKER_ID)
            if not job:
                stop_event.wait(max(1, int(cfg.get("purchase_poll_seconds", 2) or 2)))
                continue
            _log(log, f"job {job['id']} item={job['item_id']} client={job['client_id']}")
            process_job(con, log, job)
        except Exception as e:
            _log(log, f"erreur boucle: {type(e).__name__}")
            stop_event.wait(2)
        finally:
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass
