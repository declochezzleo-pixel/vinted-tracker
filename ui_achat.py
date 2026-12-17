import html
from purchase.db import fetch_all
from purchase.limits import spend_snapshot


def esc(x):
    return html.escape(str(x)) if x is not None else ""


def eur(x):
    if x is None:
        return "—"
    try:
        return f"{float(x):.2f} €".replace(".", ",")
    except Exception:
        return esc(x)


def page_purchase(con, cfg, q=None):
    import centre
    import filtres
    from purchase.safety import trusted
    source = (q or {}).get("filtre","")
    f = filtres.get(con,source) if source else None
    criteria = filtres.criteria_from_url(f["url"]) if f else {}
    def one(key):
        ids = criteria.get(key) or []
        if len(ids)!=1:
            return ""
        if key=="catalog":
            return str(ids[0])
        labels = dict(filtres.ETATS) if key=="status" else filtres.labels(con,key)
        return labels.get(str(ids[0]),"")
    state,info,pending = centre.status(con,cfg)
    running = cfg.get("purchase_enabled") is True
    
    clients = fetch_all(con, "SELECT * FROM purchase_clients ORDER BY created_at DESC")
    rules = fetch_all(con, "SELECT r.*, c.name AS client_name FROM purchase_rules r JOIN purchase_clients c ON c.id=r.client_id ORDER BY r.created_at DESC LIMIT 200")
    jobs = fetch_all(con, "SELECT j.*, c.name AS client_name, r.name AS rule_name FROM purchase_jobs j JOIN purchase_clients c ON c.id=j.client_id JOIN purchase_rules r ON r.id=j.rule_id ORDER BY j.created_at DESC LIMIT 100")
    audit = fetch_all(con, "SELECT a.*, c.name AS client_name FROM purchase_audit a LEFT JOIN purchase_clients c ON c.id=a.client_id ORDER BY a.created_at DESC LIMIT 100")
    counts = {}
    for r in con.execute("SELECT status, COUNT(*) n FROM purchase_jobs GROUP BY status"):
        counts[r["status"]] = r["n"]

    rows_rules = []
    modes = {"auto":"Autorisation requise","manual":"Examen manuel","dry_run":"Simulation"}
    for r in rules:
        tags = " · ".join(str(r[k]) for k in ("brand","keywords","size","condition","category") if r.get(k))
        rows_rules.append(f"""<tr><td><b>{esc(r['name'])}</b><small>{esc(r['client_name'])} · {esc(tags)}</small></td>
            <td>{esc(modes.get(r["mode"],"Inconnu"))}</td><td>{eur(r["max_price_eur"])}</td>
            <td>{r['purchased_quantity']} / {r['max_quantity']}</td>
            <td><button class="btn" type="button" data-rule="{esc(r['id'])}" data-active="{int(r['active'])}">
            {'Suspendre' if r['active'] else 'Activer'}</button></td></tr>""")
    rows_jobs = []
    for j in jobs:
        link = esc(j.get("title") or j["item_id"])
        if trusted(j["item_url"],j["item_id"]):
            link = f'<a class="lk" href="{esc(j["item_url"])}" target="_blank" rel="noopener noreferrer">{link} ↗</a>'
        msg = j.get("error_message") or ""
        if j["status"]=="awaiting_manual_confirmation":
            msg = "Examiner sur Vinted · aucun paiement lancé"
        if j.get("payment_started_at") and not j.get("payment_confirmed_at"):
            msg = "Vérifier sur Vinted avant toute autre tentative"
        rows_jobs.append(f"<tr><td>{esc(j['created_at'])}</td><td>{link}<small>{esc(j['rule_name'])}</small></td>"
                         f"<td>{esc(j['status'])}</td><td>{esc(msg[:144])}</td></tr>")
    rows_audit = []
    for a in audit:
        rows_audit.append(
            f"<tr><td>{esc(a['created_at'])}</td><td>{esc(a.get('client_name') or a.get('client_id') or '—')}</td><td>{esc(a.get('status') or '')}</td>"
            f"<td>{esc(str(a.get('item_id') or ''))}</td><td>{eur(a.get('price_eur'))}</td><td>{esc((a.get('reason') or '')[:160])}</td></tr>"
        )

    def opt(v, l):
        return f'<option value="{v}">{l}</option>'

    STATUTS = {"queued": "En file", "running": "En cours", "paid": "Acheté", "awaiting_manual_confirmation": "À examiner",
               "action_requise": "Action requise", "dry_run_ok": "Simulation réussie", "failed": "Échec",
               "skipped": "Ignoré", "cancelled": "Annulé"}
    stopped = bool(cfg.get("purchase_global_kill_switch"))
    main = clients[0] if clients else None
    linked = bool(main and main.get("session_state"))
    consent = bool(main and main.get("consent_accepted_at"))
    caps = spend_snapshot(con, main) if main else None
    to_confirm = counts.get('action_requise', 0) + counts.get('awaiting_manual_confirmation', 0)
    jobs_fr = "".join(r.replace(f"<td>{esc(st)}", f"<td>{esc(STATUTS.get(st, st))}") for r, st in zip(rows_jobs, [j["status"] for j in jobs]))
    caps_html = (f"""<div class="dbmini"><div><b>{eur(caps['daily_spent_eur'])}</b><span>sur 24 h, plafond {eur(caps['daily_limit_eur'])}</span></div>
      <div><b>{eur(caps['weekly_spent_eur'])}</b><span>sur 7 jours, plafond {eur(caps['weekly_limit_eur'])}</span></div>
      <div><b>{eur(caps['monthly_spent_eur'])}</b><span>sur 30 jours, plafond {eur(caps['monthly_limit_eur'])}</span></div>
      <div><b>{eur(main.get('per_purchase_limit_eur'))}</b><span>maximum par achat</span></div></div>""" if caps else "")
    return f"""
<div class="top"><div><h1>Auto Buy</h1><p class="sub">Surveillance des règles · {'active' if running and not stopped else 'arrêtée'}</p></div>
<div class="tactions"><a class="btn" href="/securite">Sécurité</a>
<form method="post" action="/purchase/toggle"><button class="btn">{'Suspendre' if running else 'Démarrer'} la surveillance</button></form>
<button class="btn dan" onclick="toggleGlobalKS({'false' if stopped else 'true'})">{'Lever l’arrêt général' if stopped else 'Tout arrêter'}</button></div></div>
<section class="work-flags"><b>{esc(state)}</b> · {esc(info)}
<p>Simulation et examen manuel restent locaux. Pour une proposition manuelle, examine l’annonce sur Vinted.</p></section>
<section class="card"><div class="work-row"><h2>Mes règles</h2><a href="#creation" class="btn pri" onclick="document.getElementById('creation').open=true">Préparer une règle</a></div>
<div class="table-scroll"><table class="ctab"><thead><tr><th>Recherche</th><th>Mode</th><th>Total max.</th><th>Achats</th><th>État</th></tr></thead>
<tbody>{''.join(rows_rules) or '<tr><td colspan="5">Aucune règle. Commence par une simulation depuis Mes filtres.</td></tr>'}</tbody></table></div></section>
<details id="creation" class="card" {'open' if f or not rules else ''}><summary>Préparer une règle ou ajuster les plafonds</summary>
<div class="two">
  <div class="card form">
    <h2>Ton compte et tes plafonds</h2>
    <p class="h2s">{esc(main['name']) if main else 'Aucun profil pour l’instant'}. {'Session Vinted reliée.' if linked else 'Relie d’abord ton compte Vinted dans Réglages.'}</p>
    {caps_html}
    <input type="hidden" id="s_client" value="{esc(main['id']) if main else ''}">
    <label class="pick" style="margin-top:14px"><input type="checkbox" id="s_consent" {'checked disabled' if consent else ''}>
      J’autorise l’achat automatique avec mon compte Vinted et je reste responsable des achats effectués.</label>
    {'' if consent else '<div class="formact"><button class="btn pri" onclick="saveConsent()">Enregistrer mon accord</button></div>'}
    <details class="adv"><summary>Créer un autre profil avec d’autres plafonds</summary>
      <label>Nom</label><input id="c_name" placeholder="Mon compte Vinted">
      <div class="filter-form-grid">
        <div><label>Maximum par achat (€)</label><input id="c_per" type="number" step="0.01" value="50"></div>
        <div><label>Plafond par jour (€)</label><input id="c_day" type="number" step="0.01" value="100"></div>
        <div><label>Plafond par semaine (€)</label><input id="c_week" type="number" step="0.01" value="300"></div>
        <div><label>Plafond par mois (€)</label><input id="c_month" type="number" step="0.01" value="800"></div>
      </div>
      <label>Livraison préférée</label><input id="c_ship" placeholder="Mondial Relay, Colissimo…">
            <button class="btn" onclick="createClient()">Créer le profil</button></details>
  </div>

  <div class="card form">
    <h2>Nouvelle règle d’achat</h2>
    <p class="h2s">{'Copie de '+esc(source)+'. Les critères multiples et avancés ne sont pas repris. Vérifie chaque champ.' if f else 'Commence par une simulation. Un plafond doit couvrir la protection et la livraison.'}</p>
    <input type="hidden" id="r_client" value="{esc(main['id']) if main else ''}">
    <div class="filter-form-grid">
      <div><label>Nom de la règle</label><input id="r_name" value="{esc(source)}" placeholder="Carhartt M jusqu’à 45 €"></div>
      <div><label>Coût total maximum (€)</label><input id="r_price" type="number" step="0.01" placeholder="45"></div>
      <div><label>Mots-clés, séparés par des virgules</label><input id="r_keywords" value="{esc(criteria.get('search_text'))}" placeholder="carhartt, detroit"></div>
      <div><label>Marque</label><input id="r_brand" value="{esc(one('brand'))}" placeholder="Carhartt"></div>
      <div><label>Taille</label><input id="r_size" value="{esc(one('size'))}" placeholder="M"></div>
      <div><label>État</label><input id="r_condition" value="{esc(one('status'))}" placeholder="Très bon état"></div>
      <div><label>Catégorie</label><input id="r_category" value="{esc(one('catalog'))}" placeholder="Vestes"></div>
      <div><label>Nombre d’achats maximum</label><input id="r_qty" type="number" step="1" value="1"></div>
      <div><label>Pays du vendeur</label><input id="r_country" placeholder="fr"></div>
      <div><label>Note du vendeur minimum</label><input id="r_rating" type="number" step="0.1" placeholder="4,5"></div>
    </div>
    <label>Quand une annonce correspond</label><select id="r_mode">
      <option value="dry_run" selected>Simulation locale</option><option value="manual">Examiner sur Vinted</option>
      <option value="auto" {'disabled' if f else ''}>Automatique sous autorisation locale</option></select>
    <div class="formact"><button class="btn pri" onclick="createRule()" {'disabled title="Crée ou relie d’abord ton compte"' if not main else ''}>Créer la règle</button></div>
  </div>
</div>

</details>
<div class="card"><h2>Décisions récentes</h2>
<p class="h2s">Les simulations et les propositions sont sans débit. Les paiements incertains restent bloqués.</p>
<div class="table-scroll"><table class="ctab"><thead><tr><th>Date UTC</th><th>Article</th><th>État</th><th>Motif</th></tr></thead><tbody>
{jobs_fr or '<tr><td colspan="4">Aucune décision.</td></tr>'}</tbody></table></div></div>
<details class="card logcard"><summary><h2>Journal détaillé</h2><span class="h2s">Chaque décision de l’outil, pour vérifier après coup</span></summary>
  <div class="table-scroll"><table><thead><tr><th>Date</th><th>Profil</th><th>Événement</th><th>Annonce</th><th class="n">Prix</th><th>Raison</th></tr></thead>
  <tbody>{''.join(rows_audit) or '<tr><td colspan="6"><div class="empty">Rien pour l’instant.</div></td></tr>'}</tbody></table></div>
</details>

<style>.adv{{margin-top:14px;border-top:1px solid var(--line);padding-top:12px}}.adv>summary{{cursor:pointer;color:var(--acc);font-weight:560}}
.adv[open]>summary{{margin-bottom:10px}}.adv textarea{{width:100%;font:12px ui-monospace,Menlo,monospace}}
.pick{{display:flex;gap:8px;align-items:flex-start;font-weight:500}}</style>

<script>
async function post(url, body) {{
  const r = await fetch(url, {{method:'POST', headers:{{'Content-Type':'application/json'}}, body: JSON.stringify(body||{{}})}});
  const t = await r.text(); let j; try{{j=JSON.parse(t)}}catch(_){{j={{raw:t}}}}
  if(!r.ok) throw new Error(j.error || t || ('HTTP '+r.status));
  return j;
}}
async function createClient() {{
  try {{
    await post('/api/purchase/clients', {{
      name: document.getElementById('c_name').value,
      per_purchase_limit_eur: parseFloat(document.getElementById('c_per').value||'0'),
      daily_limit_eur: parseFloat(document.getElementById('c_day').value||'0'),
      weekly_limit_eur: parseFloat(document.getElementById('c_week').value||'0'),
      monthly_limit_eur: parseFloat(document.getElementById('c_month').value||'0'),
      default_shipping_mode: document.getElementById('c_ship').value
    }});
    location.reload();
  }} catch(e) {{ alert(e.message); }}
}}
async function saveConsent() {{
  const id = document.getElementById('s_client').value; if(!id) return alert('Relie d’abord ton compte Vinted dans Réglages.');
  if(!document.getElementById('s_consent').checked) return alert('Coche la case pour donner ton accord.');
  try {{ await post(`/api/purchase/clients/${{id}}/consent`, {{accepted:true, version:'v1'}}); location.reload(); }} catch(e) {{ alert(e.message); }}
}}
document.querySelectorAll('[data-rule]').forEach(b=>b.onclick=()=>toggleRule(encodeURIComponent(b.dataset.rule),b.dataset.active!=='1'));
async function createRule() {{
  const client_id = document.getElementById('r_client').value; if(!client_id) return alert('Relie d’abord ton compte Vinted dans Réglages.');
  try {{
    const price=Number(document.getElementById('r_price').value),qty=Number(document.getElementById('r_qty').value);
    if(!(Number.isFinite(price)&&price>0&&Number.isInteger(qty)&&qty>0))return alert('Indique un plafond positif et une quantité entière.');
    if(!['r_keywords','r_brand','r_category'].some(k=>document.getElementById(k).value.trim()))return alert('Précise une marque, des mots-clés ou une catégorie.');
    if(document.getElementById('r_mode').value==='auto'&&!confirm('Créer une règle réelle ? Une autorisation locale reste nécessaire.'))return;
    await post(`/api/purchase/clients/${{client_id}}/rules`, {{
      name: document.getElementById('r_name').value,
      keywords: document.getElementById('r_keywords').value,
      brand: document.getElementById('r_brand').value,
      size: document.getElementById('r_size').value,
      condition: document.getElementById('r_condition').value,
      category: document.getElementById('r_category').value,
      max_price_eur: parseFloat(document.getElementById('r_price').value||'0'),
      max_quantity: parseInt(document.getElementById('r_qty').value||'1'),
      seller_country: document.getElementById('r_country').value,
      min_seller_rating: document.getElementById('r_rating').value ? parseFloat(document.getElementById('r_rating').value) : null,
      mode: document.getElementById('r_mode').value,
      active: true
    }});
    location.reload();
  }} catch(e) {{ alert(e.message); }}
}}
async function toggleKill(id, enabled) {{ try {{ await post(`/api/purchase/clients/${{id}}/kill-switch`, {{enabled: !!enabled}}); location.reload(); }} catch(e) {{ alert(e.message); }} }}
async function toggleGlobalKS(enabled) {{ try {{ await post('/api/purchase/kill-switch', {{enabled: !!enabled}}); location.reload(); }} catch(e) {{ alert(e.message); }} }}
async function toggleRule(id, active) {{ try {{ await post(`/api/purchase/rules/${{id}}/toggle`, {{active: !!active}}); location.reload(); }} catch(e) {{ alert(e.message); }} }}
</script>
"""
