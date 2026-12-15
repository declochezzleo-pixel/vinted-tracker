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


def page_purchase(con, cfg):
    clients = fetch_all(con, "SELECT * FROM purchase_clients ORDER BY created_at DESC")
    rules = fetch_all(con, "SELECT r.*, c.name AS client_name FROM purchase_rules r JOIN purchase_clients c ON c.id=r.client_id ORDER BY r.created_at DESC LIMIT 200")
    jobs = fetch_all(con, "SELECT j.*, c.name AS client_name, r.name AS rule_name FROM purchase_jobs j JOIN purchase_clients c ON c.id=j.client_id JOIN purchase_rules r ON r.id=j.rule_id ORDER BY j.created_at DESC LIMIT 100")
    audit = fetch_all(con, "SELECT a.*, c.name AS client_name FROM purchase_audit a LEFT JOIN purchase_clients c ON c.id=a.client_id ORDER BY a.created_at DESC LIMIT 100")
    counts = {}
    for r in con.execute("SELECT status, COUNT(*) n FROM purchase_jobs GROUP BY status"):
        counts[r["status"]] = r["n"]

    rows_clients = []
    for c in clients:
        snap = spend_snapshot(con, c)
        rows_clients.append(
            f"<tr><td><b>{esc(c['name'])}</b><div class='sub'>{esc(c['id'])}</div></td>"
            f"<td>{'oui' if c.get('consent_accepted_at') else 'non'}</td>"
            f"<td>{'oui' if c.get('session_state') else 'non'}</td>"
            f"<td>{'ON' if c.get('kill_switch') else 'off'}</td>"
            f"<td>{eur(snap['daily_spent_eur'])} / {eur(snap['daily_limit_eur'])}<br><span class='sub'>sem. {eur(snap['weekly_spent_eur'])} / {eur(snap['weekly_limit_eur'])} · mois {eur(snap['monthly_spent_eur'])} / {eur(snap['monthly_limit_eur'])}</span></td>"
            f"<td>{esc(c.get('default_shipping_mode') or '—')}</td>"
            f"<td>{esc(c.get('proxy_url') or '—')}</td>"
            f"<td><button class='btn' onclick=\"toggleKill('{esc(c['id'])}', {0 if c.get('kill_switch') else 1})\">{'Réactiver' if c.get('kill_switch') else 'Arrêter ce profil'}</button></td></tr>"
        )
    rows_rules = []
    for r in rules:
        rows_rules.append(
            f"<tr><td>{esc(r['client_name'])}</td><td><b>{esc(r['name'])}</b><div class='sub'>{esc(r['id'])}</div></td>"
            f"<td>{'actif' if r['active'] else 'inactif'}</td><td>{esc(r.get('keywords') or '—')}</td><td>{esc(r.get('brand') or '—')}</td>"
            f"<td>{esc(r.get('size') or '—')}</td><td>{esc(r.get('condition') or '—')}</td><td>{eur(r.get('max_price_eur'))}</td>"
            f"<td>{int(r.get('purchased_quantity') or 0)}/{int(r.get('max_quantity') or 0)}</td><td>{esc(r.get('mode') or 'auto')}</td>"
            f"<td><button class='btn' onclick=\"toggleRule('{esc(r['id'])}', {0 if r.get('active') else 1})\">{'Désactiver' if r.get('active') else 'Activer'}</button></td></tr>"
        )
    rows_jobs = []
    for j in jobs:
        confirm = ""
        if j["status"] == "awaiting_manual_confirmation":
            confirm = f" <button class='btn' onclick=\"confirmJob('{esc(j['id'])}')\">Confirmer</button>"
        rows_jobs.append(
            f"<tr><td>{esc(j['created_at'])}</td><td>{esc(j['client_name'])}</td><td>{esc(j['rule_name'])}</td>"
            f"<td><a class='lk' href='{esc(j.get('item_url') or '#')}' target='_blank' rel='noopener'>{esc((j.get('title') or str(j.get('item_id')))[:60])}</a></td>"
            f"<td>{eur(j.get('price_eur'))}</td><td>{esc(j['status'])}{confirm}</td><td>{esc(j.get('error_code') or '')}</td><td>{esc((j.get('error_message') or '')[:120])}</td></tr>"
        )
    rows_audit = []
    for a in audit:
        rows_audit.append(
            f"<tr><td>{esc(a['created_at'])}</td><td>{esc(a.get('client_name') or a.get('client_id') or '—')}</td><td>{esc(a.get('status') or '')}</td>"
            f"<td>{esc(str(a.get('item_id') or ''))}</td><td>{eur(a.get('price_eur'))}</td><td>{esc((a.get('reason') or '')[:160])}</td></tr>"
        )

    def opt(v, l):
        return f'<option value="{v}">{l}</option>'

    STATUTS = {"queued": "En file", "running": "En cours", "paid": "Acheté", "awaiting_manual_confirmation": "À confirmer",
               "action_requise": "Action requise", "dry_run_ok": "Simulation réussie", "failed": "Échec",
               "skipped": "Ignoré", "cancelled": "Annulé"}
    stopped = bool(cfg.get("purchase_global_kill_switch"))
    main = clients[0] if clients else None
    linked = bool(main and main.get("session_state"))
    consent = bool(main and main.get("consent_accepted_at"))
    caps = spend_snapshot(con, main) if main else None
    to_confirm = counts.get('action_requise', 0) + counts.get('awaiting_manual_confirmation', 0)
    jobs_fr = "".join(r.replace(f"<td>{esc(st)}", f"<td>{esc(STATUTS.get(st, st))}") for r, st in zip(rows_jobs, [j["status"] for j in jobs]))
    caps_html = (f"""<div class="dbmini"><div><b>{eur(caps['daily_spent_eur'])}</b><span>dépensé aujourd’hui, plafond {eur(caps['daily_limit_eur'])}</span></div>
      <div><b>{eur(caps['weekly_spent_eur'])}</b><span>cette semaine, plafond {eur(caps['weekly_limit_eur'])}</span></div>
      <div><b>{eur(caps['monthly_spent_eur'])}</b><span>ce mois-ci, plafond {eur(caps['monthly_limit_eur'])}</span></div>
      <div><b>{eur(main.get('per_purchase_limit_eur'))}</b><span>maximum par achat</span></div></div>""" if caps else "")
    return f"""
<div class="top"><div><h1>Achat automatique</h1>
<p class="sub">Le tracker achète pour toi les annonces qui respectent tes règles, avec le moyen de paiement déjà enregistré
sur ton compte Vinted. Il s’arrête tout seul en cas de captcha, de session expirée ou de plafond atteint.</p></div>
<div class="tactions">
  <button class="btn {'pri' if stopped else 'dan'}" onclick="toggleGlobalKS({'false' if stopped else 'true'})">{'Reprendre les achats' if stopped else 'Tout arrêter'}</button>
</div></div>
<div class="kpis">
  <div class="kpi {'hl' if not stopped else ''}"><span>État</span><b>{'Arrêté' if stopped else 'En marche'}</b><small>{'aucun achat ne part' if stopped else 'selon tes règles actives'}</small></div>
  <div class="kpi"><span>Compte Vinted</span><b>{'Relié' if linked else 'Pas relié'}</b><small><a href="/settings">{'gérer dans Réglages' if linked else 'relier dans Réglages'}</a></small></div>
  <div class="kpi"><span>Règles actives</span><b>{sum(1 for r in rules if r['active'])}</b><small>{len(rules)} au total</small></div>
  <div class="kpi"><span>À confirmer</span><b>{to_confirm}</b><small>achats en attente de ton accord</small></div>
  <div class="kpi"><span>Achats faits</span><b>{counts.get('paid', 0)}</b><small>{counts.get('queued', 0)} en file</small></div>
</div>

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
      <label>Proxy (facultatif)</label><input id="c_proxy" placeholder="http://utilisateur:motdepasse@hote:port">
      <button class="btn" onclick="createClient()">Créer le profil</button></details>
    <details class="adv"><summary>Importer une session à la main (avancé)</summary>
      <p class="h2s">Seulement si la connexion depuis Réglages ne fonctionne pas : colle un export de session au format JSON.</p>
      <textarea id="s_state" rows="6" placeholder='{{"cookies":[...],"origins":[]}}'></textarea>
      <button class="btn" onclick="saveSession()">Importer la session</button>
      <p class="h2s" id="connect_status"></p></details>
  </div>

  <div class="card form">
    <h2>Nouvelle règle d’achat</h2>
    <p class="h2s">Une règle s’applique aux nouvelles annonces du flux direct. Une annonce n’est jamais achetée deux fois.</p>
    <input type="hidden" id="r_client" value="{esc(main['id']) if main else ''}">
    <div class="filter-form-grid">
      <div><label>Nom de la règle</label><input id="r_name" placeholder="Carhartt M jusqu’à 45 €"></div>
      <div><label>Prix maximum (€)</label><input id="r_price" type="number" step="0.01" placeholder="45"></div>
      <div><label>Mots-clés, séparés par des virgules</label><input id="r_keywords" placeholder="carhartt, detroit"></div>
      <div><label>Marque</label><input id="r_brand" placeholder="Carhartt"></div>
      <div><label>Taille</label><input id="r_size" placeholder="M"></div>
      <div><label>État</label><input id="r_condition" placeholder="Très bon état"></div>
      <div><label>Catégorie</label><input id="r_category" placeholder="Vestes"></div>
      <div><label>Nombre d’achats maximum</label><input id="r_qty" type="number" step="1" value="1"></div>
      <div><label>Pays du vendeur</label><input id="r_country" placeholder="fr"></div>
      <div><label>Note du vendeur minimum</label><input id="r_rating" type="number" step="0.1" placeholder="4,5"></div>
    </div>
    <label>Quand une annonce correspond</label><select id="r_mode">
      <option value="manual">Me demander avant de payer</option><option value="auto">Acheter tout de suite</option>
      <option value="dry_run">Simuler sans payer (pour tester)</option></select>
    <div class="formact"><button class="btn pri" onclick="createRule()" {'disabled title="Crée ou relie d’abord ton compte"' if not main else ''}>Créer la règle</button></div>
  </div>
</div>

<div class="card">
  <h2>Tes règles</h2>
  <div class="table-scroll"><table><thead><tr><th>Profil</th><th>Règle</th><th>État</th><th>Mots-clés</th><th>Marque</th><th>Taille</th><th>État de l’article</th><th class="n">Prix max</th><th class="n">Achetés</th><th>Mode</th><th></th></tr></thead>
  <tbody>{''.join(rows_rules).replace('<td>auto</td>', '<td>Achat direct</td>').replace('<td>manual</td>', '<td>Sur confirmation</td>').replace('<td>dry_run</td>', '<td>Simulation</td>') or '<tr><td colspan="11"><div class="empty">Aucune règle. Crée-en une ci-dessus.</div></td></tr>'}</tbody></table></div>
</div>

<div class="card">
  <h2>Historique des achats</h2>
  <div class="table-scroll"><table><thead><tr><th>Date</th><th>Profil</th><th>Règle</th><th>Annonce</th><th class="n">Prix</th><th>État</th><th>Code</th><th>Détail</th></tr></thead>
  <tbody>{jobs_fr or '<tr><td colspan="8"><div class="empty">Aucun achat pour l’instant.</div></td></tr>'}</tbody></table></div>
</div>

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
      default_shipping_mode: document.getElementById('c_ship').value,
      proxy_url: document.getElementById('c_proxy').value
    }});
    location.reload();
  }} catch(e) {{ alert(e.message); }}
}}
async function saveConsent() {{
  const id = document.getElementById('s_client').value; if(!id) return alert('Relie d’abord ton compte Vinted dans Réglages.');
  if(!document.getElementById('s_consent').checked) return alert('Coche la case pour donner ton accord.');
  try {{ await post(`/api/purchase/clients/${{id}}/consent`, {{accepted:true, version:'v1'}}); location.reload(); }} catch(e) {{ alert(e.message); }}
}}
async function saveSession() {{
  const id = document.getElementById('s_client').value; if(!id) return alert('Relie d’abord ton compte Vinted dans Réglages.');
  let st = document.getElementById('s_state').value;
  try {{ st = JSON.parse(st); }} catch(e) {{ return alert('JSON session invalide'); }}
  try {{ await post(`/api/purchase/clients/${{id}}/session`, {{storage_state: st}}); location.reload(); }} catch(e) {{ alert(e.message); }}
}}
async function connectVinted() {{
  const id=document.getElementById('s_client').value; if(!id) return alert('Relie d’abord ton compte Vinted dans Réglages.');
  const out=document.getElementById('connect_status'); out.textContent='Ouverture de Vinted…';
  try {{
    await post('/api/purchase/connect/start', {{client_id:id}});
    out.textContent='Connecte-toi dans la fenêtre Vinted…';
    const poll=async()=>{{try{{
      const response=await fetch('/api/purchase/connect/status?client_id='+encodeURIComponent(id)+'&_='+Date.now(),{{signal:AbortSignal.timeout(15000)}});
      if(!response.ok)throw Error('Connexion non confirmée');
      const s=await response.json();
      out.textContent=s.message||s.status;
      if(s.status==='ready'){{ await post('/api/purchase/connect/finish', {{client_id:id}}); out.textContent='Vinted connecté et session chiffrée.'; setTimeout(()=>location.reload(),600); }}
      else if(['error','timeout'].includes(s.status)) throw new Error(s.message||'Connexion échouée');
      else if(s.status==='linked')location.reload();else setTimeout(poll,1500);
    }}catch(e){{out.textContent='Erreur : '+e.message;}}}}; poll();
  }} catch(e) {{ out.textContent='Erreur : '+e.message; }}
}}
async function createRule() {{
  const client_id = document.getElementById('r_client').value; if(!client_id) return alert('Relie d’abord ton compte Vinted dans Réglages.');
  try {{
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
async function confirmJob(id) {{
  const token = prompt('Code de confirmation (dans la notification ou le journal détaillé) :');
  if(!token) return;
  try {{ await post(`/api/purchase/jobs/${{id}}/confirm?token=${{encodeURIComponent(token)}}`, {{token}}); location.reload(); }} catch(e) {{ alert(e.message); }}
}}
</script>
"""

