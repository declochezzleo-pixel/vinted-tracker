"""Page Tableau de bord : tes ventes, tes achats, ta marge."""
import html

import orders as O


def esc(x):
    return html.escape(str(x)) if x is not None else ""


def eur(v):
    return "—" if v is None else f"{v:,.0f} €".replace(",", " ")


MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
ETAT = {"en_cours": ("En cours", "observation"), "finalisee": ("Finalisée", "collecte"), "annulee": ("Annulée", "")}


def _chart(mois):
    if not mois:
        return "<p class='h2s'>Pas encore de commandes datées.</p>"
    top = max(max(v["ventes"], v["achats"]) for _, v in mois) or 1
    bars = []
    for m, v in mois:
        y, mm = m.split("-")
        lab = f"{MOIS[int(mm) - 1]} {y[2:]}"
        bars.append(f"""<div class="dbm" title="{esc(lab)} · ventes {eur(v['ventes'])} · achats {eur(v['achats'])}">
          <div class="dbb"><i class="v" style="height:{max(2, v['ventes'] / top * 100):.0f}%"></i>
          <i class="a" style="height:{max(2, v['achats'] / top * 100):.0f}%"></i></div><em>{esc(lab)}</em></div>""")
    return f"""<div class="dbchart">{''.join(bars)}</div>
      <div class="op-legend"><span class="lg dv">Ventes</span><span class="lg da">Achats</span></div>"""


def _rows(lst, empty):
    if not lst:
        return f"<p class='h2s'>{empty}</p>"
    out = []
    for r in lst:
        lab, cls = ETAT.get(r["state"], (r["state"], ""))
        img = f"<img src='{esc(r['photo'])}' alt='' loading='lazy'>" if r.get("photo") else "<span class='dbimg'></span>"
        title = esc(r["title"] or "Article")
        link = f"<a href='{esc(r['url'])}' target='_blank' rel='noopener'>{title}</a>" if r.get("url") else title
        out.append(f"""<div class="dbrow">{img}<div class="dbt"><b>{link}</b>
          <small>{esc(r.get('status') or '')}{' · ' + esc(str(r['date'])[:10]) if r.get('date') else ''}</small></div>
          <span class="osrc {cls}">{esc(lab)}</span><b class="dbp">{eur(r['price'])}</b></div>""")
    return "".join(out)


def page_dashboard(con, cfg):
    s = O.stats(con)
    info = O.sync_info(con)
    running = O.STATE["running"]
    last = esc(str(info["last_ok"] or "")[:16].replace("T", " à ")) if info["last_ok"] else "jamais"
    marge_cls = "pos" if s["marge"] >= 0 else "neg"
    brands = "".join(f"<tr><td>{esc(b)}</td><td class='n'>{v['n']}</td><td class='n'>{eur(v['ca'])}</td></tr>"
                     for b, v in s["marques"]) or "<tr><td colspan=3 class='mute'>Marque non fournie par Vinted pour l’instant.</td></tr>"
    auto = "".join(f"<tr><td>{esc(a['title'] or '')}</td><td>{esc(a['brand'] or '')}</td><td class='n'>{eur(a['price_eur'])}</td>"
                   f"<td>{esc({'paid': 'acheté', 'dry_run_ok': 'simulation', 'awaiting_manual_confirmation': 'à confirmer'}.get(a['status'], a['status']))}</td></tr>"
                   for a in s["auto"]) or "<tr><td colspan=4 class='mute'>Aucun achat automatique pour l’instant.</td></tr>"
    return f"""<div class="top"><div><h1>Tableau de bord</h1>
      <p class="sub">Tes ventes et tes achats Vinted. Dernière synchronisation : {last}.</p></div>
      <button class="btn pri" id="dbsync" {'disabled' if running else ''}>{'Synchronisation…' if running else 'Synchroniser'}</button></div>
    <p class="hint" id="dbmsg">{esc(O.STATE['message'] or info['message'] or 'La synchronisation ouvre « Mes commandes » dans la fenêtre Chrome du tracker et la parcourt doucement, comme toi.')}</p>
    <div class="kpis">
      <div class="kpi hl"><span>Chiffre d’affaires</span><b>{eur(s['ca'])}</b><small>{s['n_ventes']} vente(s) finalisée(s)</small></div>
      <div class="kpi"><span>Achats</span><b>{eur(s['achats'])}</b><small>{s['n_achats']} achat(s), hors annulés</small></div>
      <div class="kpi"><span>Marge brute</span><b class="{marge_cls}">{eur(s['marge'])}</b><small>ventes finalisées − achats</small></div>
      <div class="kpi"><span>Panier moyen</span><b>{eur(s['panier'])}</b><small>par vente</small></div>
      <div class="kpi"><span>En cours</span><b>{s['en_cours']['ventes'] + s['en_cours']['achats']}</b>
        <small>{s['en_cours']['ventes']} vente(s) · {s['en_cours']['achats']} achat(s)</small></div>
    </div>
    <div class="two">
      <div class="card"><h2>Par mois</h2><p class="h2s">Ventes et achats, hors commandes annulées.</p>{_chart(s['mois'])}</div>
      <div class="card"><h2>Marques qui te rapportent</h2><p class="h2s">Ventes finalisées.</p>
        <div class="table-scroll"><table><thead><tr><th>Marque</th><th class="n">Ventes</th><th class="n">CA</th></tr></thead>
        <tbody>{brands}</tbody></table></div></div>
    </div>
    <div class="two">
      <div class="card"><h2>Dernières ventes</h2>{_rows(s['ventes'], 'Aucune vente synchronisée.')}</div>
      <div class="card"><h2>Derniers achats</h2>{_rows(s['achats_liste'], 'Aucun achat synchronisé.')}</div>
    </div>
    <div class="card"><h2>Achats automatiques du tracker</h2>
      <div class="table-scroll"><table><thead><tr><th>Article</th><th>Marque</th><th class="n">Prix</th><th>État</th></tr></thead>
      <tbody>{auto}</tbody></table></div></div>
<script>
(()=>{{const b=document.getElementById('dbsync'),m=document.getElementById('dbmsg');
const poll=async()=>{{const s=await(await fetch('/api/orders/status?_='+Date.now())).json();m.textContent=s.message||'';
 if(s.running)setTimeout(poll,3000);else location.reload();}};
b.onclick=async()=>{{b.disabled=true;b.textContent='Synchronisation…';await fetch('/api/orders/sync',{{method:'POST'}});poll();}};
if(b.disabled)setTimeout(poll,3000);}})();
</script>"""


CSS = """
/* --- Tableau de bord --- */
.kpi b.pos{color:var(--gok)}.kpi b.neg{color:var(--red)}
.two>.card{min-width:0}
.dbchart{display:flex;align-items:flex-end;gap:8px;height:170px;padding-top:8px;overflow-x:auto}
.dbm{flex:1;min-width:38px;display:flex;flex-direction:column;align-items:center;gap:6px;height:100%}
.dbb{flex:1;width:100%;display:flex;align-items:flex-end;justify-content:center;gap:3px}
.dbb i{display:block;width:42%;max-width:16px;border-radius:5px 5px 2px 2px}.dbb i.v{background:var(--acc)}.dbb i.a{background:#8fb0ff}
.dbm em{font-style:normal;font-size:10.5px;color:var(--mute);white-space:nowrap}
.lg.dv:before{background:var(--acc)}.lg.da:before{background:#8fb0ff}
.dbrow{display:grid;grid-template-columns:44px 1fr auto auto;gap:10px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line)}
.dbrow:last-child{border-bottom:0}
.dbrow img,.dbimg{width:44px;height:56px;object-fit:cover;border-radius:7px;background:#20242d;display:block}
.dbt{min-width:0}.dbt b{display:block;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dbt b a{color:#fff;text-decoration:none}.dbt b a:hover{text-decoration:underline}
.dbt small{color:var(--mute);font-size:11.5px}.dbp{font-variant-numeric:tabular-nums;white-space:nowrap}
@media(max-width:640px){.dbrow{grid-template-columns:44px 1fr auto}.dbrow .osrc{display:none}}
"""
