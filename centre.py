"""Centre de sécurité en lecture seule, sauf révocation de l’autorisation locale."""
from datetime import datetime, timezone
from html import escape
import time
from purchase import protection
from purchase.db import fetch_one
from purchase.limits import spend_snapshot


def money(n):
    return f"{n/100:,.2f} €".replace(",", " ").replace(".", ",")


def label(x):
    return escape(str(x if x is not None else "—"))


def status(con, cfg):
    row = protection.state(con)
    now = int(time.time())
    pending = list(con.execute("""SELECT id,item_id,payment_started_at FROM purchase_jobs
        WHERE payment_started_at IS NOT NULL AND payment_confirmed_at IS NULL
        ORDER BY payment_started_at DESC"""))
    if pending:
        return "Vérification requise", "Contrôle le débit et la commande sur Vinted avant toute autre tentative.", pending
    if cfg.get("purchase_global_kill_switch") or cfg.get("purchase_enabled") is not True:
        return "Achat auto arrêté", "Le tracker ne lance pas de nouvelles commandes.", pending
    if not row.get("fingerprint") or row["used"] or not row["issued"] <= now < row["expires"]:
        return "Paiement verrouillé", "Aucune autorisation locale disponible. Les simulations restent possibles.", pending
    rule = fetch_one(con, "SELECT * FROM purchase_rules WHERE id=?", (row["rule_id"],))
    client = fetch_one(con, "SELECT * FROM purchase_clients WHERE id=?", (rule["client_id"],)) if rule else None
    try:
        job = dict(id="", created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        if not client or not protection.allowed(con,job,client,rule):
            return "Paiement verrouillé", "Compte, règle ou seuil de sécurité à vérifier.", pending
    except (ValueError,TypeError,OSError):
        return "Paiement verrouillé", "Vérification locale impossible.", pending
    until = datetime.fromtimestamp(row["expires"]).strftime("%d/%m à %H:%M")
    return "Autorisation limitée", f"Une tentative au maximum pour la règle {rule['name']} jusqu’au {until}, sous réserve des contrôles.", pending


def page(con,cfg):
    heading, detail, pending = status(con,cfg)
    guard = protection.state(con)
    cards = []
    for c in con.execute("SELECT id,name,daily_limit_eur,weekly_limit_eur,monthly_limit_eur,per_purchase_limit_eur,kill_switch FROM purchase_clients"):
        client = dict(c)
        shot = spend_snapshot(con,client)
        limits = []
        for field,title in (("daily","24 heures"),("weekly","7 jours"),("monthly","30 jours")):
            cap = shot[field+"_limit_eur"]
            spent = shot[field+"_spent_eur"]
            budget = money(round(cap*100)) if cap>0 else "non défini"
            limits.append(f'<p>{title}<b>{money(round(spent*100))} / {budget}</b></p>')
        unit = money(round(client["per_purchase_limit_eur"]*100)) if client["per_purchase_limit_eur"]>0 else "non défini"
        cards.append(f'<article><h3>{label(client["name"])} {"· arrêté" if client["kill_switch"] else ""}</h3>'
                     f'<p>Par achat<b>{unit}</b></p>{"".join(limits)}</article>')
    rules = []
    for r in con.execute("""SELECT id,name,mode,max_price_eur,active FROM purchase_rules ORDER BY active DESC,name LIMIT 50"""):
        rules.append(f'<li><b>{label(r["name"])}</b> · {label(r["mode"]) if r["active"] else "inactive"} · '
                     f'{money(round(r["max_price_eur"]*100))}<br><code>{label(r["id"])}</code></li>')
    events = []
    for ts, action, ref in con.execute("SELECT ts,event,ref FROM vt_guard_log ORDER BY rowid DESC LIMIT 15"):
        events.append(f'<li>{datetime.fromtimestamp(ts):%d/%m %H:%M} · {label(action)} <small>{label(ref)}</small></li>')
    for job in con.execute("""SELECT id,error_code,updated_at FROM purchase_jobs WHERE error_code IS NOT NULL
            ORDER BY updated_at DESC LIMIT 8"""):
        events.append(f'<li>{label(job["updated_at"])} · {label(job["error_code"])} <small>{label(job["id"])}</small></li>')
    outstanding = "".join(f'<li>Article {label(j["item_id"])} · {label(j["payment_started_at"])}'
                          f'<br>Dossier <code>{label(j["id"])}</code></li>' for j in pending)
    review = ('<article><h3>Paiements à vérifier</h3><ul>'+outstanding+'</ul>'
              '<div>Après vérification sur Vinted et auprès de ta banque, utilise la commande locale '
              '<code>python3 -m purchase.reconcile ID_DOSSIER</code>. En cas de doute, garde le verrou.</div></article>') if pending else ""
    cap = money(guard["ceiling"]) if guard.get("ceiling") and guard.get("expires",0)>time.time() and not guard.get("used") else "—"
    return f"""
    <div class="top"><div><h1>Centre de sécurité</h1>
    <p class="sub">Verrou des paiements, budgets et règles d’achat automatique.</p></div></div>
    <style>
    #guard{{max-width:1060px;margin:auto;color:var(--ink);overflow-wrap:anywhere}}
    #guard article{{background:white;padding:20px;border:1px solid var(--line);border-radius:16px;margin:12px 0}}
    #guard .hero{{background:linear-gradient(115deg,#f1efff,#fff);border-color:#dcd8fa}}
    #guard h2{{font-size:23px;margin:8px 0;color:#403783}} #guard h3{{margin:0 0 12px}}
    #guard p{{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:8px 0}}
    #guard .columns{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,325px),1fr));gap:12px}}
    #guard li{{padding:8px 0;border-top:1px solid #eeedf4}}#guard ul{{list-style:none;padding:0;margin:6px 0}}
    #guard code,#guard small{{color:#514990}} #guard button{{padding:11px 15px;border:0;border-radius:10px;background:#a32b39;color:white;font:inherit;cursor:pointer;margin-top:14px}}
    </style>
    <div id="guard"><article class="hero"><small>PROTECTION DES ACHATS</small>
    <h2>{label(heading)}</h2>{label(detail)}
    <p>Plafond horaire de l’autorisation<b>{cap}</b></p>
    <form method="post" action="/securite/stop"><button>Verrouiller les paiements</button></form>
    <small>Effet sur les prochaines validations. Une transaction déjà envoyée ne peut pas être annulée ici.</small></article>
    {review}<h2>Budgets et dépenses confirmées</h2><div class="columns">{"".join(cards) or "<article>Aucun compte configuré.</article>"}</div>
    <div class="columns"><article><h3>Règles et plafonds</h3><ul>{"".join(rules) or "<li>Aucune règle.</li>"}</ul>
    <details><summary>Comment fonctionne le verrou ?</summary>
    <div>Un code d’authentification est nécessaire uniquement pour autoriser une tentative réelle depuis ton terminal.
    L’autorisation expire au bout de 24 h maximum. Tout changement de compte ou de règle impose une nouvelle validation.
    Trois incidents sur 15 minutes suspendent les tentatives. Les montants incluent les frais affichés.</div></details>
    <p><a href="/purchase">Voir les paramètres d’achat →</a></p></article>
    <article><h3>Journal de sécurité</h3><ul>{"".join(events) or "<li>Aucun événement enregistré.</li>"}</ul></article></div></div>"""
