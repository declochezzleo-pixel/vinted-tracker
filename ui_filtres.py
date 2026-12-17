"""Pages « Filtres d'achat » : liste par dossiers, formulaire de création/modification, import."""
import html
import json
from urllib.parse import parse_qsl, urlsplit
from datetime import timedelta
from urllib.parse import quote

import bots as B
import filtres as F
import tracker as T


def esc(x):
    return html.escape(str(x)) if x is not None else ""


def eur(x, dec=0):
    if x is None:
        return "—"
    return (f"{x:,.{dec}f} €").replace(",", " ").replace(".", ",")


BOT_ICON = {"vtools": "V", "kops": "K"}


# ================================================================ liste

def row_data(con, cfg, r, statuses, now):
    c = F.criteria_from_url(r["url"])
    meta = F.meta_of(r)
    fallen = F.fallen_7d(con, r, now)
    res = F.resale(con, r["name"])
    reco = F.recommend(con, cfg, r)
    created = T.parse_iso(r["created_at"]) if r["created_at"] else now
    sync = {k: a.sync_state(con, r, statuses[k]) for k, a in B.ADAPTERS.items()}
    return {"name": r["name"], "folder": r["folder"] or "", "active": bool(r["active"] if r["active"] is not None else 1),
            "live": bool(r["live"] if r["live"] is not None else 1), "url": r["url"], "c": c, "meta": meta,
            "week_old": (now-created) >= timedelta(days=7), "new": (now - created) < timedelta(hours=F.NEW_BADGE_HOURS), "fallen": fallen, "resale": res, "reco": reco,
            "sync": sync, "updated": r["updated_at"] or r["created_at"] or ""}


def bot_chip(bot, st):
    cls = {"connecte": "on", "erreur": "err"}.get(st["state"], "off")
    return (f'<button type="button" class="conn {cls}" data-open-conn title="{esc(st["text"])}">'
            f'<span class="bico b-{bot}">{BOT_ICON[bot]}</span><span><b>{esc(st["label"])}</b>'
            f'<small>{esc(st["text"])}</small></span></button>')


def fallen_cell(f):
    parts = [f"{f['local']} détectée(s) par la collecte locale"]
    for bot, n in sorted(f["bots"].items()):
        parts.append(f"{n} remontée(s) par {B.ADAPTERS[bot].label if bot in B.ADAPTERS else bot}")
    if f["bots"]:
        parts.append(f"doublons comptés une fois · total {f['total']}")
    tip = " · ".join(parts)
    src = '<span class="src l" title="Collecte locale">L</span>' if f["local"] else ""
    return f'<div class="fall" title="{esc(tip)}"><b>{f["total"]}</b><span class="srcs">{src}</span></div>'


def bots_cell(d):
    out = [f'<span class="bico lv {"on" if d["live"] and d["active"] else "off"}" '
           f'title="Flux direct local {"activé" if d["live"] else "désactivé"}">⚡</span>']
    return '<div class="bots">' + "".join(out) + "</div>"


def reco_chip(d):
    r = d["reco"]
    if not r["ok"] or r["action"] == "keep":
        return ""
    if r["action"] in ("raise", "set"):
        return f'<span class="reco up" title="{esc(r["why"])}">↑ {eur(r["price"])}</span>'
    return f'<span class="reco down" title="{esc(r["why"])}">↓ {eur(r["price"])}</span>'


def menu(d):
    n = quote(d["name"])
    hidden = lambda: f'<input type="hidden" name="name" value="{esc(d["name"])}">'
    reco = ""
    if d["reco"]["ok"] and d["reco"]["action"] in ("raise", "lower", "set"):
        reco = (f'<form method="post" action="/filters/apply-reco">{hidden()}<button type="submit">Prix max → '
                f'{eur(d["reco"]["price"])}</button></form>')
    return f"""<details class="menu"><summary aria-label="Actions pour {esc(d['name'])}">⋯</summary><div class="mlist">
      <a href="/filters/edit?name={n}">Modifier</a>
      <a href="/purchase?filtre={n}">Préparer une règle</a>
      <a href="/t?name={n}">Statistiques</a>
      <a href="{esc(d['url'])}" target="_blank" rel="noopener">Ouvrir sur Vinted ↗</a>
      <button type="button" data-copy="{esc(d['url'])}">Copier l'URL Vinted</button>
      <a href="/filters/export.json?name={n}" download>Exporter (JSON)</a>
      {reco}
      <form method="post" action="/filters/sync">{hidden()}<button type="submit">Synchroniser les destinations</button></form>
      <form method="post" action="/filters/duplicate">{hidden()}<button type="submit">Dupliquer</button></form>
      <form method="post" action="/filters/delete" data-confirm="Supprimer « {esc(d['name'])} » et ses données ?">{hidden()}
      <button type="submit" class="dan">Supprimer</button></form></div></details>"""


def row_html(con, d):
    pills = "".join(f'<span class="pill-{k}">{esc(t)}</span>' for k, t in F.pills(con, d["c"], d["meta"]))
    res = d["resale"]
    resale = (f'<b>{eur(res["median"])}</b><small>{res["n"]} vente(s)</small>' if res["n"]
              else '<span class="mute">—</span><small>pas de vente</small>')
    pmax = d["c"].get("price_to")
    search = " ".join([d["name"], d["folder"], d["c"].get("search_text") or ""]).lower()
    return f"""<div class="frow{'' if d['active'] else ' inactive'}" data-name="{esc(d['name'])}" data-search="{esc(search)}"
      data-active="{1 if d['active'] else 0}" data-fallen="{d['fallen']['total']}" data-updated="{esc(d['updated'])}">
      <div><label class="switch" title="Activer la collecte et les destinations configurées"><input type="checkbox" data-toggle="active"
        {'checked' if d['active'] else ''} aria-label="Activer {esc(d['name'])}"><span class="slider"></span></label></div>
      <div class="fname"><a href="/filters/edit?name={quote(d['name'])}">{esc(d['name'])}</a>
        {'<span class="badge-new">Nouveau</span>' if d['new'] else ''}</div>
      <div class="crit">{pills}</div>
      <div class="num">{eur(pmax) if pmax is not None else '<span class="mute">—</span>'}{reco_chip(d)}</div>
      <div class="num res">{resale}</div>
      <div>{bots_cell(d)}</div>
      <div class="num">{fallen_cell(d['fallen'])}</div>
      <div>{menu(d)}</div>
    </div>"""


def connections_panel(con, statuses):
    tok = B.token()
    cards = "".join(f"""<div class="cpan"><div class="cph">{bot_chip(k, s)}</div>
      <p class="h2s">Type : {esc(s['kind'])}. {esc(s.get('error') or '')}</p></div>""" for k, s in statuses.items())
    return f"""<dialog id="conn" class="dlg"><form method="dialog"><button class="x" aria-label="Fermer">×</button></form>
      <h2>Connexions des bots</h2>
      <p class="h2s">V-Tools et Kops ne publient pas d'API de synchronisation de filtres. L'outil expose un pont local :
      l'extension (ou un script compagnon) du bot s'y connecte avec ce jeton. Tant que rien ne s'y connecte, le statut reste
      « Non connecté » et rien n'est envoyé.</p>
      {cards}
      <label>Jeton du pont local</label><div class="tok"><code id="tok">{esc(tok)}</code>
      <button type="button" class="btn" data-copy="{esc(tok)}">Copier</button></div>
      <details><summary>Protocole (pour l'extension)</summary><pre class="logs">En-tête : X-VT-Token: &lt;jeton&gt;
POST /api/bots/&lt;vtools|kops&gt;/hello   {{"version": "1.0"}}
GET  /api/bots/&lt;vtools|kops&gt;/filters
POST /api/bots/&lt;vtools|kops&gt;/ack     {{"name": "…", "rev": 3, "ok": true}}
POST /api/bots/&lt;vtools|kops&gt;/hits    {{"hits": [{{"filter": "…", "id": 123, "url": "…", "price": 25}}]}}</pre></details>
    </dialog>"""


def import_dialog(con):
    last = F.last_import(con)
    undo = ""
    if last:
        names = json.loads(last["names"])
        undo = f"""<form method="post" action="/filters/import/undo" class="undo"><input type="hidden" name="batch" value="{esc(last['id'])}">
          <span>Dernier import : {len(names)} filtre(s) le {T.parse_iso(last['at']).astimezone().strftime('%d/%m à %H:%M')}</span>
          <button class="btn dan" type="submit">Annuler cet import</button></form>"""
    folder_opts = "".join(f'<option value="{esc(x)}">' for x in F.folders(con))
    return f"""<dialog id="imp" class="dlg"><form method="dialog"><button class="x" aria-label="Fermer">×</button></form>
      <h2>Importer des filtres</h2>
      <p class="h2s">Colle un export JSON de l'outil, ou des URL de recherche Vinted (une par ligne). Rien n'est écrasé :
      un nom déjà pris est renommé ou ignoré, et l'import peut être annulé.</p>
      <form method="post" action="/filters/import" class="form" id="impf">
        <textarea name="text" rows="7" placeholder="https://www.vinted.fr/catalog?search_text=…&#10;ou {{&quot;filters&quot;: […]}}" required></textarea>
        <label class="filebtn">Ou choisir un fichier .json / .txt<input type="file" accept=".json,.txt,application/json,text/plain" id="impfile"></label>
        <div class="filter-form-grid">
          <div><label>Noms déjà pris</label><select name="conflict"><option value="rename">Renommer (« Nom (2) »)</option>
            <option value="skip">Ignorer</option></select></div>
          <div><label>Dossier (optionnel)</label><input name="folder" list="impfolders" placeholder="Garder celui de l'export">
            <datalist id="impfolders">{folder_opts}</datalist></div>
        </div>
        <button class="btn pri" type="submit">Importer</button>
      </form>{undo}
    </dialog>"""


def filter_hints(datas):
    signatures = {}
    hints = []
    for d in datas:
        url = urlsplit(d["url"])
        pairs = sorted((k,v) for k,v in parse_qsl(url.query) if k not in ("page","order","time","search_id","per_page"))
        signature = (url.hostname, url.path.rstrip("/"), tuple(pairs))
        name = esc(d["name"])
        if signature in signatures:
            hints.append(f"{name} · mêmes critères que {esc(signatures[signature])}. Vérifie les deux avant de les regrouper.")
        else:
            signatures[signature] = d["name"]
        if d["active"] and d["live"] and d["week_old"] and not d["fallen"]["total"]:
            hints.append(f"{name} · aucune nouveauté détectée sur 7 jours. Vérifie la collecte puis essaie d’élargir un critère.")
        elif d["active"] and d["fallen"]["total"] > 350:
            hints.append(f"{name} · plus de 50 annonces par jour en moyenne sur 7 jours. Précise le modèle ou le prix.")
    if not hints:
        return ""
    return '<details class="card"><summary>Filtres à vérifier · '+str(len(hints))+'</summary>'+''.join('<p>'+h+'</p>' for h in hints)+'</details>'


def page_list(con, cfg):
    now = T.now()
    statuses = B.statuses(con)
    rows = con.execute(f"SELECT * FROM trackers WHERE {T.FILTER_SQL} ORDER BY name COLLATE NOCASE").fetchall()
    datas = [row_data(con, cfg, r, statuses, now) for r in rows]
    groups = {}
    for d in datas:
        groups.setdefault(d["folder"], []).append(d)
    signatures = {}
    overlap=[]
    for d in datas:
        fingerprint = F.url_from_criteria(d["c"])
        if fingerprint in signatures:
            overlap.append(esc(d["name"])+" et "+esc(signatures[fingerprint]))
        signatures[fingerprint]=d["name"]
    hint = ('<details class="work-flags"><summary>Recherches identiques · '+str(len(overlap))+'</summary>'+'<br>'.join(overlap)+'</details>') if overlap else ""
    order = sorted((g for g in groups if g), key=str.lower) + ([""] if "" in groups else [])
    head = ('<div class="frow fhead"><div>Actif</div><div>Nom</div><div>Critères</div><div class="num">Prix max</div>'
            '<div class="num">Revente</div><div>Direct</div><div class="num" title="Annonces tombées sur 7 jours">7 jours</div>'
            '<div></div></div>')
    sections = []
    for g in order:
        ds = sorted(groups[g], key=lambda d: -d["fallen"]["total"])
        total = sum(d["fallen"]["total"] for d in ds)
        act = sum(d["active"] for d in ds)
        sections.append(f"""<section class="fold" data-folder="{esc(g or '__none')}">
          <button type="button" class="fold-h" aria-expanded="true"><span class="chev">▾</span>
            <b>{esc(g or 'Sans dossier')}</b><span class="fc-n">{len(ds)} filtre(s) · {act} actif(s)</span>
            <span class="fc-f">{total} tombée(s) · 7 j</span></button>
          <div class="fold-b">{head}{''.join(row_html(con, d) for d in ds)}</div></section>""")
    n_act = sum(d["active"] for d in datas)
    local_n = 0
    for d in datas:
        local_n += d["fallen"]["local"]
    total_fallen = sum(d["fallen"]["total"] for d in datas)
    bot_n = {}
    for d in datas:
        for b, n in d["fallen"]["bots"].items():
            bot_n[b] = bot_n.get(b, 0) + n
    recos = sum(1 for d in datas if d["reco"]["ok"] and d["reco"]["action"] in ("raise", "lower", "set"))
    prov = " · ".join([f"local {local_n}"] + [f"{B.ADAPTERS[b].label} {n}" for b, n in sorted(bot_n.items()) if b in B.ADAPTERS])
    empty = """<div class="empty"><b>Aucun filtre pour l'instant.</b><br>Crée un filtre ou importe des URL de recherche Vinted.
      <div style="margin-top:14px;display:flex;gap:8px;justify-content:center"><button class="btn" data-open-imp>Importer</button>
      <a class="btn pri" href="/filters/new">+ Nouveau filtre</a></div></div>"""
    body = f"""<div class="top"><div><h1>Filtres</h1>
      <p class="sub">Tes recherches Vinted suivies, et les annonces détectées sur 7 jours.</p></div>
      <div class="tactions">
      <button class="btn" type="button" data-open-imp>Importer</button>
      <a class="btn pri" href="/filters/new">+ Nouveau filtre</a></div></div>
    <div class="kpis">
      <div class="kpi"><span>Filtres actifs</span><b>{n_act}<small class="of"> / {len(datas)}</small></b><small>collecte, direct et bots</small></div>
      <div class="kpi hl"><span>Annonces · 7 jours</span><b>{total_fallen}</b><small>{esc(prov)}</small></div>
      <div class="kpi"><span>Prix à ajuster</span><b>{recos}</b><small>d'après la revente constatée</small></div>
    </div>
    {hint}<div class="ftools">
      <div class="tabs" role="tablist">
        <button role="tab" data-tab="all" aria-selected="true">Tous <span>{len(datas)}</span></button>
        <button role="tab" data-tab="on" aria-selected="false">Actifs <span>{n_act}</span></button>
        <button role="tab" data-tab="off" aria-selected="false">Inactifs <span>{len(datas) - n_act}</span></button></div>
      <input id="fq" type="search" placeholder="Rechercher un filtre, un dossier, un mot-clé…" aria-label="Rechercher">
      <select id="fsort" aria-label="Trier"><option value="fallen">Annonces sur 7 j ↓</option><option value="name">Nom A→Z</option>
        <option value="updated">Modifiés récemment</option></select>
      <button class="btn" type="button" id="fexp">Tout replier</button>
      <details class="menu exp"><summary class="btn">Exporter ▾</summary><div class="mlist">
        <a href="/filters/export.json" download>Tous les filtres (JSON)</a>
        <a href="/filters/export.txt" download>Toutes les URL Vinted (.txt)</a></div></details>
    </div>
    {filter_hints(datas)}
    <div id="folders">{''.join(sections) if datas else empty}</div>
    <p class="empty" id="fnone" hidden>Aucun filtre ne correspond.</p>
    <p class="foot">« 7 jours » = annonces nouvelles détectées par la collecte locale (hors premier relevé du filtre)
    + annonces remontées par les bots connectés ; une annonce vue par plusieurs sources compte une fois.
    Revente = médiane des ventes détectées sur le filtre.</p>
    {import_dialog(con)}
<script>{LIST_JS}</script>"""
    return body


LIST_JS = r"""(()=>{
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
let tab='all';
const KEY='vt-folds';let closed={};try{closed=JSON.parse(localStorage.getItem(KEY)||'{}')}catch(_){}
function setFold(sec,open){sec.classList.toggle('closed',!open);sec.querySelector('.fold-h').setAttribute('aria-expanded',open);
 closed[sec.dataset.folder]=!open;try{localStorage.setItem(KEY,JSON.stringify(closed))}catch(_){}}
$$('.fold').forEach(s=>{if(closed[s.dataset.folder])s.classList.add('closed');
 s.querySelector('.fold-h').onclick=()=>{setFold(s,s.classList.contains('closed'));paintExp();}});
function paintExp(){const b=$('#fexp');if(!b)return;const any=$$('.fold').some(s=>!s.classList.contains('closed'));
 b.textContent=any?'Tout replier':'Tout déplier';}
if($('#fexp')){$('#fexp').onclick=()=>{const open=!$$('.fold').some(s=>!s.classList.contains('closed'));$$('.fold').forEach(s=>setFold(s,open));paintExp();};paintExp();}
const plain=v=>v.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'');
const searches=new WeakMap();
function apply(){const q=plain($('#fq')?.value||'').trim(),words=q.split(/ +/);let shown=0;
 $$('.fold').forEach(sec=>{let n=0;sec.querySelectorAll('.frow[data-name]').forEach(r=>{
  if(!searches.has(r))searches.set(r,plain(r.dataset.search));
  const ok=(tab==='all'||(tab==='on')===(r.dataset.active==='1'))&&(!q||words.every(word=>searches.get(r).includes(word)));
  r.hidden=!ok;if(ok)n++;});sec.hidden=!n;shown+=n;
  if(q&&n)sec.classList.remove('closed');});
 const all=$$('.frow[data-name]').length,on=$$('.frow[data-name][data-active="1"]').length;
 $$('[data-tab] span').forEach(el=>{el.textContent=({on,off:all-on,all})[el.parentElement.dataset.tab];});
 paintExp();
 const none=$('#fnone');if(none)none.hidden=!!shown||!$$('.frow[data-name]').length;}
function sort(){const k=$('#fsort').value;$$('.fold-b').forEach(b=>{const rows=[...b.querySelectorAll('.frow[data-name]')];
 rows.sort((a,c)=>k==='name'?a.dataset.name.localeCompare(c.dataset.name,'fr'):k==='updated'?c.dataset.updated.localeCompare(a.dataset.updated):(+c.dataset.fallen)-(+a.dataset.fallen));
 rows.forEach(r=>b.appendChild(r));});}
$$('[data-tab]').forEach(t=>t.onclick=()=>{tab=t.dataset.tab;$$('[data-tab]').forEach(x=>x.setAttribute('aria-selected',x===t));apply();});
if($('#fq'))$('#fq').oninput=apply;if($('#fsort'))$('#fsort').onchange=sort;
$$('[data-toggle]').forEach(i=>i.onchange=async()=>{const row=i.closest('.frow');i.disabled=true;
 try{const r=await fetch('/filters/toggle',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
  body:new URLSearchParams({name:row.dataset.name,field:i.dataset.toggle})});
  if(!r.ok)throw 0;const j=await r.json();row.dataset.active=j.active?'1':'0';row.classList.toggle('inactive',!j.active);i.checked=!!j.active;apply();}
 catch(_){i.checked=!i.checked;alert('Modification impossible, réessaie.');}finally{i.disabled=false;}});
$$('[data-copy]').forEach(b=>b.onclick=async()=>{try{await navigator.clipboard.writeText(b.dataset.copy);b.textContent='Copié ✓';}
 catch(_){prompt('Copie :',b.dataset.copy);}});
$$('form[data-confirm]').forEach(f=>f.onsubmit=()=>confirm(f.dataset.confirm));
$$('[data-open-imp]').forEach(b=>b.onclick=()=>$('#imp').showModal());
$$('[data-open-conn]').forEach(b=>b.onclick=()=>$('#conn').showModal());
const fi=$('#impfile');if(fi)fi.onchange=async()=>{const f=fi.files[0];if(f)$('#impf textarea').value=await f.text();};
document.addEventListener('click',e=>{$$('details.menu[open]').forEach(d=>{if(!d.contains(e.target))d.open=false;});});
apply();})();"""


# ================================================================ formulaire

def _picks(name, opts, selected):
    return "".join(f'<label class="pick"><input type="checkbox" name="{name}" value="{esc(i)}" '
                   f'{"checked" if str(i) in selected else ""}>{esc(n)}</label>' for i, n in opts)


def _tags(con, kind, ids, meta):
    known = F.labels(con, kind)
    known.update(((meta or {}).get("labels") or {}).get(kind, {}))
    return "".join(f'<span class="tag" data-v="{esc(known.get(str(i), "") + " #" + str(i) if known.get(str(i)) else str(i))}">'
                   f'{esc(known.get(str(i), "#" + str(i)))}<button type="button" aria-label="Retirer">×</button></span>'
                   for i in ids)


def page_form(con, cfg, data=None, editing=None, errors=None, warnings=None, heading=None):
    """Création (editing=None) ou modification d'un filtre. `data` = saisie à réafficher après une erreur."""
    row = F.get(con, editing) if editing else None
    if data is None:
        if row:
            data = {"name": row["name"], "folder": row["folder"] or "", "criteria": F.criteria_from_url(row["url"]),
                    "active": bool(row["active"]), "live": bool(row["live"] if row["live"] is not None else 1),
                    "bot_vtools": bool(row["bot_vtools"]), "bot_kops": bool(row["bot_kops"]), "meta": F.meta_of(row)}
        else:
            data = {"name": "", "folder": "", "criteria": F.criteria_from_url("https://www.vinted.fr/catalog"),
                    "active": True, "live": True, "bot_vtools": False, "bot_kops": False, "meta": {}}
    c = data["criteria"]
    meta = data.get("meta") or {}
    statuses = B.statuses(con)
    base_url = F.url_from_criteria(c) if (row or c.get("extra") or any(c.get(k) for k in F.LIST_KEYS)) else ""
    folder_opts = "".join(f'<option value="{esc(x)}">' for x in F.folders(con))
    # Référentiel Vinted appris : identifiants importés + marques rencontrées
    # dans toutes les annonces collectées, pas uniquement dans les filtres existants.
    known_brands = F.suggestions(con, "brand", limit=50000)
    known_names = {str(n).casefold() for _, n in known_brands}
    for r in con.execute("""SELECT DISTINCT brand FROM items
                            WHERE brand IS NOT NULL AND TRIM(brand)!=''
                            ORDER BY brand COLLATE NOCASE LIMIT 5000"""):
        name = str(r["brand"]).strip()
        if name.casefold() not in known_names:
            known_brands.append((None, name))
            known_names.add(name.casefold())
    brand_opts = "".join(
        f'<option value="{esc(n)}{" #"+esc(i) if i else ""}">'
        for i, n in known_brands
    )
    size_opts = "".join(f'<option value="{esc(n)} #{esc(i)}">' for i, n in F.suggestions(con, "size"))
    selected = [str(x) for x in c.get("catalog") or []]
    cat_labels = F.labels(con, "catalog")
    tree = dict(F.CATALOGUE)
    cat_opts = [(i, cat_labels.get(i) or (" › ".join(tree[i]) if i in tree else "#"+i)) for i in selected]
    catalog_json = json.dumps(F.CATALOGUE, ensure_ascii=False).replace("<", "\\u003c")
    pays = "".join(f'<option value="{d}" {"selected" if c.get("domain") == d else ""}>{esc(n)}</option>' for d, n in F.PAYS)

    def sw(name, label, on, hint="", disabled_note=""):
        return (f'<label class="swl"><span class="switch"><input type="checkbox" name="{name}" value="1" '
                f'{"checked" if on else ""}><span class="slider"></span></span><span><b>{label}</b>'
                f'<small>{esc(hint)}{(" · " + esc(disabled_note)) if disabled_note else ""}</small></span></label>')

    msg = ""
    if errors:
        msg = ('<div class="msg err" role="alert"><b>Le filtre n\'a pas été enregistré :</b><ul>'
               + "".join(f"<li>{esc(e)}</li>" for e in errors) + "</ul></div>")
    if warnings:
        msg += '<div class="warn">' + "<br>".join(esc(w) for w in warnings) + "</div>"
    title = f"Modifier « {esc(editing)} »" if editing else esc(heading or "Nouveau filtre")
    coef = cfg.get("objectif_coef", 2)
    try:
        coef = min(4.0, max(1.5, float(coef)))
    except (TypeError, ValueError):
        coef = 2.0
    fees = {"shipping":float(cfg.get("niche_livraison_eur",0)), "pct": float(cfg.get("frais_protection_pct", 5)), "fix": float(cfg.get("frais_protection_fixe", 0.7)), "coef": coef}
    reco_html = ""
    if row:
        r = F.recommend(con, cfg, row)
        if r["ok"] and r["action"] != "keep":
            verb = "Tu peux monter à" if r["action"] in ("raise", "set") else "Baisse à"
            sync_note = []
            for k, a in B.ADAPTERS.items():
                if row[a.column]:
                    sync_note.append(f"{a.label} : {'sera synchronisé' if statuses[k]['connected'] else 'non connecté, envoi à la prochaine connexion'}")
            reco_html = f"""<div class="recobox"><div class="rb-h">{verb} <b>{eur(r['price'])}</b>
              <span class="mute">(actuel : {eur(r['current']) if r['current'] is not None else 'aucun'})</span></div>
              <p>{esc(r['why'])}.</p>
              <form method="post" action="/filters/apply-reco"><input type="hidden" name="name" value="{esc(editing)}">
              <button class="btn pri" type="submit">Mettre à jour le filtre à {eur(r['price'])}</button></form>
              <small>{esc(' · '.join(sync_note) or 'Aucun bot activé pour ce filtre : seule la collecte locale est mise à jour.')}</small></div>"""
        elif r["ok"]:
            reco_html = f'<div class="recobox ok"><div class="rb-h">Prix max cohérent avec la revente ({eur(r["price"])})</div><p>{esc(r["why"])}.</p></div>'
        else:
            reco_html = f'<div class="recobox mute"><div class="rb-h">Recommandation de prix</div><p>{esc(r["reason"])}</p></div>'
    body = f"""<div class="top"><div><h1>{title}</h1>
      <p class="sub"><a href="/filters">← Filtres</a></p></div></div>{msg}
    <div class="newgrid wide">
    <form class="card form" method="post" action="/filters/save" id="ff" novalidate>
      <input type="hidden" name="editing" value="{esc(editing or '')}">
      <input type="hidden" name="url" id="baseurl" value="{esc(base_url)}">
      <input type="hidden" name="has_catalog" value="1"><input type="hidden" name="has_brand" value="1">
      <input type="hidden" name="has_status" value="1"><input type="hidden" name="has_size" value="1">
      <input type="hidden" name="has_color" value="1">
      <details class="work-fold"><summary>Importer une recherche Vinted</summary>
      <div class="improw"><input id="impurl" placeholder="Colle l'URL d'une page de résultats Vinted" inputmode="url">
        <button class="btn" type="button" id="impbtn">Importer</button></div>
      <p class="h2s" id="impmsg">Remplit les champs ci-dessous ; les critères avancés de l'URL (sous-catégorie, matière…) sont conservés.</p>
      </details><div class="step">Recherche</div>
      <div class="filter-form-grid">
        <div><label for="fn">Nom</label><input id="fn" name="name" value="{esc(data['name'])}" maxlength="60" required placeholder="ex. Carhartt Detroit"></div>
        <div><label for="fd">Dossier</label><input id="fd" name="folder" value="{esc(data['folder'])}" list="folders" maxlength="40" placeholder="ex. Workwear">
          <datalist id="folders">{folder_opts}</datalist></div>
      </div>
      <details class="work-fold" id="delivery"><summary>Activation et diffusion</summary><div class="swgrid">
        {sw('active', 'Actif', data['active'], 'collecte, direct et bots')}
        {sw('live', 'Flux direct local', data.get('live', True), 'notifications de cet outil')}
      </div>
      </details><div class="step">Critères</div>
      <label for="fs">Mots-clés</label><input id="fs" name="search_text" value="{esc(c.get('search_text') or '')}" placeholder="ex. veste detroit">
      <style>#cat-picker{{border:1px solid #cbd1de;border-radius:10px;padding:10px 12px}}#cat-picker summary{{cursor:pointer;font-weight:600}}#cat-levels{{max-height:230px;overflow:auto}}#cat-levels .cat-row{{display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #eee;gap:6px;padding:3px 0}}#cat-levels label{{display:flex;align-items:center;gap:8px;margin:0;flex:1;padding:5px}}#cat-picker input[type=checkbox]{{width:auto;margin:0}}#cat-picks{{display:flex;gap:5px;flex-wrap:wrap;margin:6px 0}}#cat-picks button{{border:0;border-radius:16px;background:#eeedff;color:#403783;padding:5px 10px;cursor:pointer}}#cat-back{{margin:5px 0}}</style>
      <label>Catégories</label><div id="cat-picks">{_picks('catalog',cat_opts,selected)}</div>
      <details id="cat-picker"><summary>Choisir des catégories</summary>
      <input id="cat-search" type="search" aria-label="Rechercher une catégorie" placeholder="Rechercher une catégorie…">
      <button type="button" class="btn" id="cat-back" hidden></button><div id="cat-levels"></div></details>
      <script type="application/json" id="cat-tree">{catalog_json}</script>
      <label for="bt">Marques</label>
      <div class="tagbox" data-name="brand">{_tags(con, 'brand', c.get('brand') or [], meta)}
        <input id="bt" list="brands" placeholder="Tape une marque…"><datalist id="brands">{brand_opts}</datalist></div>
      <p class="h2s">Commence à taper pour rechercher parmi les marques référencées ou déjà détectées. « Nom #id » utilise l’identifiant Vinted strict ; les autres noms sont recherchés dans le texte.</p>
      <label>État</label><div class="picks">{_picks('status', F.ETATS, [str(x) for x in c.get('status') or []])}</div>
      <label for="st">Tailles</label>
      <div class="tagbox" data-name="size">{_tags(con, 'size', c.get('size') or [], meta)}
        <input id="st" list="sizes" placeholder="{'Tape une taille…' if size_opts else 'Importe une URL Vinted pour récupérer les tailles'}"><datalist id="sizes">{size_opts}</datalist></div>
      <div><label for="fmax">Prix affiché maximum (€ hors frais)</label><input id="fmax" name="price_to" inputmode="decimal"
           value="{'' if c.get('price_to') is None else f"{c['price_to']:g}"}" placeholder="ex. 60"></div>
      <details class="work-fold" {'open' if c.get('color') or c.get('price_from') or c.get('domain') not in (None,'www.vinted.fr') else ''}><summary>Couleurs, pays et prix minimum</summary>
      <label>Couleurs</label><div class="picks">{_picks('color', F.COULEURS, [str(x) for x in c.get('color') or []])}</div>
      <div class="filter-form-grid">
        <div><label for="fp">Pays (site Vinted)</label><select id="fp" name="domain">{pays}</select></div>
        <div class="prices"><div><label for="fmin">Prix min (€)</label><input id="fmin" name="price_from" inputmode="decimal"
          value="{'' if c.get('price_from') is None else f"{c['price_from']:g}"}"></div>
        </div></div></details>
      <div class="formact"><button class="btn pri" type="submit">{'Enregistrer' if editing else 'Créer le filtre'}</button>
        <a class="btn" href="/filters">Annuler</a></div>
    </form>
    <div class="card preview" aria-live="polite"><h2>Aperçu</h2>
      <div id="pv"><p class="h2s">Ce filtre suivra… (l'aperçu se met à jour pendant la saisie)</p></div>
      <div class="pvnow" id="pvnow" hidden></div>
      <div class="objbox" id="objbox" hidden><div class="ob"><span>Ton objectif <b id="objv">x{coef:g}</b></span>
        <span>Prix affiché max conseillé <b id="objp">—</b></span></div>
        <input type="range" id="objc" min="1.5" max="4" step="0.1" value="{coef:g}" aria-label="Coefficient de revente visé">
        <p class="h2s" id="objw">Revente médiane de la niche ÷ objectif, protection et livraison estimées déduites.</p>
        <button class="btn" type="button" id="objapply">Appliquer au prix max</button></div>
      <script type="application/json" id="fees">{json.dumps(fees)}</script>
      {reco_html}
    </div></div>
<script>{FORM_JS}</script>"""
    return body


FORM_JS = r"""(()=>{
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const f=$('#ff'),pv=$('#pv');let t,previewRequest;
const e=s=>(s??'').toString().replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const eur=x=>x==null?'—':Math.round(x).toLocaleString('fr-FR')+' €';
const catalog=JSON.parse($('#cat-tree').textContent);
const levels=$('#cat-levels'), query=$('#cat-search');
const fold=s=>s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'');
const chosen=new Map($$('#cat-picks input').map(i=>[i.value,i.parentElement.textContent.trim()]));
const paths=new Map(catalog), parents=new Set(catalog.map(([,p])=>JSON.stringify(p.slice(0,-1))));
let prefix=[];
function syncCategories(){
 const box=$('#cat-picks');box.replaceChildren();
 for(const [id,title] of chosen){
   const hidden=document.createElement('input');hidden.type='hidden';hidden.name='catalog';hidden.value=id;
   const chip=document.createElement('button');chip.type='button';chip.title=title;
   const path=paths.get(id)||[title];
   chip.textContent=(path.length>1?path[0]+' · ':'')+path[path.length-1]+' ×';
   chip.setAttribute('aria-label','Retirer '+title);
   chip.onclick=()=>{chosen.delete(id);syncCategories();browse();schedule();};
   box.append(hidden,chip);
 }
}
function browse(){
 const term=fold(query.value.trim());
 const items=term?catalog.filter(([,path])=>fold(path.join(' ')).includes(term)):
   catalog.filter(([,path])=>path.length===prefix.length+1 && prefix.every((part,i)=>path[i]===part));
 const back=$('#cat-back');back.hidden=!!term||!prefix.length;
 back.textContent='‹ '+prefix.join(' › ');
 levels.replaceChildren();levels.scrollTop=0;
 if(!items.length)levels.textContent='Aucune catégorie trouvée.';
 for(const [id,path] of items){
   const row=document.createElement('div'),label=document.createElement('label'),check=document.createElement('input');
   row.className='cat-row';check.type='checkbox';check.checked=chosen.has(id);
   label.append(check,term?path.join(' › '):path[path.length-1]);row.append(label);
   check.onchange=()=>{if(check.checked)chosen.set(id,path.join(' › '));else chosen.delete(id);syncCategories();};
   if(!term && parents.has(JSON.stringify(path))){
     const next=document.createElement('button');next.type='button';next.className='btn';next.textContent='›';
     next.setAttribute('aria-label','Parcourir '+path.join(' › '));next.onclick=()=>{prefix=path;browse();};row.append(next);
   }
   levels.append(row);
 }
}
$('#cat-back').onclick=()=>{prefix=prefix.slice(0,-1);browse();};
query.oninput=browse;syncCategories();browse();
function addTag(box,v){v=v.trim();if(!v)return;if([...box.querySelectorAll('.tag')].some(x=>x.dataset.v===v))return;
 const s=document.createElement('span');s.className='tag';s.dataset.v=v;s.textContent=v.replace(/\s*#\d+$/,'')||v;
 const b=document.createElement('button');b.type='button';b.textContent='×';b.setAttribute('aria-label','Retirer');s.appendChild(b);
 box.insertBefore(s,box.querySelector('input'));sync(box);}
function sync(box){box.querySelectorAll('input[type=hidden]').forEach(x=>x.remove());
 box.querySelectorAll('.tag').forEach(tg=>{const h=document.createElement('input');h.type='hidden';h.name=box.dataset.name;h.value=tg.dataset.v;box.appendChild(h);});
 schedule();}
$$('.tagbox').forEach(box=>{const inp=box.querySelector('input');sync(box);
 box.addEventListener('click',ev=>{if(ev.target.tagName==='BUTTON'){ev.target.parentNode.remove();sync(box);}else inp.focus();});
 inp.addEventListener('keydown',ev=>{if(ev.key==='Enter'||ev.key===','){ev.preventDefault();addTag(box,inp.value);inp.value='';}
  if(ev.key==='Backspace'&&!inp.value){const l=box.querySelectorAll('.tag');if(l.length){l[l.length-1].remove();sync(box);}}});
 inp.addEventListener('change',()=>{if(/#\d+$/.test(inp.value)){addTag(box,inp.value);inp.value='';}});
 inp.addEventListener('blur',()=>{if(inp.value.trim()){addTag(box,inp.value);inp.value='';}});});
let autoName=!$('#fn').value;
$('#fn').addEventListener('input',()=>{autoName=!$('#fn').value});
function suggestName(){
 if(!autoName)return;
 const tags=[...f.querySelectorAll('.tagbox .tag')].map(t=>t.dataset.v.split(' #')[0]).slice(0,4);
 const parts=[...tags,$('#fs').value.trim(),$('#fmax').value?$('#fmax').value+' €':''].filter(Boolean);
 if(tags.length||$('#fs').value.trim())$('#fn').value=parts.join(' · ').slice(0,60);
}
f.addEventListener('submit',suggestName,true);
async function preview(){
 suggestName();
 previewRequest?.abort();
 const request=previewRequest=new AbortController();
 try{const response=await fetch('/api/filters/preview',{method:'POST',body:new URLSearchParams(new FormData(f)),signal:request.signal});
 if(!response.ok)throw Error();
 const r=await response.json();if(request.signal.aborted)return;
 const n=r.niche||{};
 pv.innerHTML=(r.pills.length?'<div class="filter-criteria">'+r.pills.map(p=>`<span>${e(p)}</span>`).join('')+'</div>':'')
 +(r.errors.length?'<ul class="perr">'+r.errors.map(x=>`<li>${e(x)}</li>`).join('')+'</ul>':'<p class="pok">Prêt à être enregistré.</p>')
 +(r.warnings.length?'<p class="pwarn">'+r.warnings.map(e).join('<br>')+'</p>':'')
 +(r.url?`<a class="lk" href="${e(r.url)}" target="_blank" rel="noopener">Vérifier les résultats sur Vinted ↗</a>`:'')
 +'<h3 class="pvh">Ventes de la niche</h3>'
 +(n.n?`<div class="niche"><div><b>${n.n}</b><span>annonces vues</span></div><div><b>${n.sold}</b><span>vendues</span></div>
   <div><b>${n.rate==null?'—':Math.round(n.rate*100)+' %'}</b><span>taux de vente</span></div>
   <div><b>${eur(n.median_sold)}</b><span>prix médian vendu</span></div>
   <div><b>${n.under_max}</b><span>sous ton prix max</span></div></div><p class="h2s">Source : ${e(n.source)}.</p>`
   :'<p class="h2s">Pas encore de données locales pour cette niche : elles arriveront avec la collecte.</p>');
 const a=r.activity||{},now=$('#pvnow');now.hidden=a.n7==null;
 if(a.n7!=null){const lv={strict:['strict','Trop strict : moins d’une annonce par jour'],large:['large','Trop large : plus de 50 annonces par jour'],ok:['ok','Rythme raisonnable']}[a.level];
  now.innerHTML=`<h3 class="pvh">Ce filtre en ce moment</h3><div class="niche"><div><b>${a.per_day<10?a.per_day.toFixed(1).replace('.',','):Math.round(a.per_day)}</b><span>annonces/jour</span></div>
  <div><b>${a.n7}</b><span>sur 7 jours</span></div></div><span class="alert ${lv[0]}">${lv[1]}</span>
  <p class="h2s">Estimé à partir des annonces déjà collectées par tous tes trackers.</p>`;}
 resale=n.median_sold??null;objDraw();}catch(_){if(!request.signal.aborted){pv.textContent='Aperçu indisponible. Modifie un critère pour réessayer.';$('#pvnow').hidden=true;resale=null;objDraw();}}}
let resale=null;const fees=JSON.parse($('#fees').textContent),ls=parseFloat(localStorage.getItem('vt-objectif'));
if(ls>=1.5&&ls<=4)$('#objc').value=ls;
function objBuy(){const k=parseFloat($('#objc').value);if(!resale)return null;const p=Math.floor((resale/k-fees.fix-fees.shipping)/(1+fees.pct/100));return p>0?p:null;}
function objDraw(){const k=parseFloat($('#objc').value);$('#objv').textContent='x'+String(k).replace('.',',');$('#objbox').hidden=!resale;
 const p=objBuy();$('#objp').textContent=p==null?'—':p+' €';$('#objapply').disabled=p==null;
 $('#objw').textContent=resale?`Revente médiane ${Math.round(resale)} € ÷ ${String(k).replace('.',',')}, frais de protection acheteur déduits (${String(fees.pct).replace('.',',')} % + ${fees.fix.toFixed(2).replace('.',',')} €).`:'';}
$('#objc').addEventListener('input',()=>{localStorage.setItem('vt-objectif',$('#objc').value);objDraw();});
$('#objapply').onclick=()=>{const p=objBuy();if(p!=null){$('#fmax').value=p;const mn=document.querySelector('[name=price_from]');
 if(mn&&parseFloat(mn.value)>p)mn.value='';schedule();}};
function schedule(){previewRequest?.abort();clearTimeout(t);t=setTimeout(preview,250);}
f.addEventListener('input',schedule);f.addEventListener('change',schedule);
$('#impbtn').onclick=async()=>{const u=$('#impurl').value.trim();if(!u)return;
 const r=await(await fetch('/api/filters/parse',{method:'POST',body:new URLSearchParams({url:u})})).json();
 if(r.error){$('#impmsg').innerHTML='<span class="perr">'+e(r.error)+'</span>';return;}
 const c=r.criteria;$('#baseurl').value=r.url;$('#fs').value=c.search_text||'';
 $('#fmax').value=c.price_to??'';$('#fmin').value=c.price_from??'';$('#fp').value=c.domain;
 for(const k of ['status','color']){$$(`input[name=${k}]`).forEach(i=>i.checked=c[k].includes(i.value));}
 chosen.clear();for(const id of c.catalog)chosen.set(id,r.labels.catalog[id]||paths.get(id)?.join(' › ')||'#'+id);
 syncCategories();browse();
 for(const k of ['brand','size']){const box=$(`.tagbox[data-name=${k}]`);box.querySelectorAll('.tag').forEach(x=>x.remove());
  c[k].forEach(v=>addTag(box,(r.labels[k][v]?r.labels[k][v]+' #':'#')+v));}
 if(!$('#fn').value&&r.name)$('#fn').value=r.name;
 $('#impmsg').textContent='URL importée : vérifie les champs puis enregistre.'+(c.extra.length?` (${c.extra.length} critère(s) avancé(s) conservé(s))`:'');schedule();};
clearTimeout(t);preview();})();"""


def page_import_report(rep):
    created = "".join(f"<li>{esc(n)}</li>" for n in rep["created"]) or "<li>Aucun</li>"
    skipped = "".join(f"<li>{esc(n)}</li>" for n in rep["skipped"])
    errors = "".join(f"<li>{esc(n)}</li>" for n in rep["errors"])
    undo = ""
    if rep["batch"]:
        undo = f"""<form method="post" action="/filters/import/undo"><input type="hidden" name="batch" value="{esc(rep['batch'])}">
          <button class="btn dan" type="submit">Annuler cet import ({len(rep['created'])} filtre(s))</button></form>"""
    return f"""<div class="top"><div><h1>Import terminé</h1><p class="sub"><a href="/filters">← Filtres</a></p></div></div>
    <div class="card"><h2>{len(rep['created'])} filtre(s) créé(s)</h2><ul>{created}</ul>
    {f'<h2>Ignorés (nom déjà pris)</h2><ul>{skipped}</ul>' if skipped else ''}
    {f'<h2>Refusés</h2><ul class="perr">{errors}</ul>' if errors else ''}
    <div class="formact">{undo}<a class="btn pri" href="/filters">Voir les filtres</a></div></div>"""


CSS = """
/* --- Filtres d'achat --- */
.tactions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;justify-content:flex-end}
.conn{display:flex;align-items:center;gap:9px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:6px 12px 6px 7px;
color:var(--ink);font:inherit;cursor:pointer;text-align:left;max-width:270px}
.conn:hover{border-color:var(--line2)}.conn b{display:block;font-size:12.5px}.conn small{display:block;font-size:11px;color:var(--mute);
white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:200px}
.conn.on small{color:var(--gok)}.conn.err small{color:#ff8a7a}
.bico{width:24px;height:24px;border-radius:7px;display:inline-grid;place-items:center;font-size:11.5px;font-weight:800;flex:none;
background:#232833;color:#7b8494;border:1px solid #303642}
.bico.b-vtools{--bc:#7aa2ff}.bico.b-kops{--bc:#ffb547}.bico.lv{--bc:#d7ff38}
.conn .bico,.bico.on{background:color-mix(in srgb,var(--bc) 18%,#171a22);color:var(--bc);border-color:color-mix(in srgb,var(--bc) 45%,transparent)}
.conn.off .bico{background:#232833;color:#7b8494;border-color:#303642}
.bico.wait{box-shadow:inset 0 0 0 1px var(--warn)}.bico.err{box-shadow:0 0 0 2px #7a2b26}.bico.off{opacity:.45}
.bots{display:flex;gap:5px}
.kpi b small.of{font-size:14px;color:var(--mute);display:inline}
.ftools{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:14px}
.ftools input[type=search]{flex:1;min-width:220px;padding:10px 13px;font-size:14px}
.ftools select{padding:9px 10px}
.tabs{display:flex;background:var(--card);border:1px solid var(--line);border-radius:11px;padding:3px}
.tabs button{font:inherit;font-size:13px;background:none;border:0;color:var(--mute);padding:6px 12px;border-radius:8px;cursor:pointer}
.tabs button span{font-size:11px;margin-left:3px;opacity:.75}
.tabs button[aria-selected=true]{background:#242832;color:#fff}
.fold{background:var(--card);border:1px solid var(--line);border-radius:16px;margin-bottom:14px;overflow:visible}
.fold-h{all:unset;display:flex;align-items:center;gap:10px;width:100%;box-sizing:border-box;padding:13px 16px;cursor:pointer;border-radius:16px}
.fold-h:hover{background:#1b1f28}.fold-h:focus-visible{outline:2px solid var(--acc)}
.fold-h b{font-size:14px}.fc-n{color:var(--mute);font-size:12.5px}.fc-f{margin-left:auto;font-size:12px;color:var(--acc);font-weight:600}
.chev{transition:transform .15s;color:var(--mute)}.fold.closed .chev{transform:rotate(-90deg)}.fold.closed .fold-b{display:none}
.frow{display:grid;grid-template-columns:52px minmax(150px,1.1fr) minmax(220px,2.2fr) 104px 96px 108px 78px 40px;gap:12px;align-items:center;
padding:11px 16px;border-top:1px solid var(--line)}
.frow.fhead{font-size:10.5px;text-transform:uppercase;letter-spacing:.08em;color:#858d9d;padding-top:9px;padding-bottom:9px;background:#13161d}
.frow:not(.fhead):hover{background:#1a1e27}.frow.inactive .fname a,.frow.inactive .crit,.frow.inactive .num{opacity:.5}
.fname{display:flex;align-items:center;gap:8px;min-width:0}.fname a{color:#fff;font-weight:650;text-decoration:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fname a:hover{text-decoration:underline}
.badge-new{font-size:10px;font-weight:800;letter-spacing:.05em;text-transform:uppercase;background:var(--acc);color:var(--acci);border-radius:5px;padding:1px 6px}
.crit{display:flex;gap:5px;flex-wrap:wrap}.crit span{font-size:11px;padding:3px 8px;border-radius:7px;background:#222630;border:1px solid var(--line2);
color:#b1b8c5;white-space:nowrap;max-width:230px;overflow:hidden;text-overflow:ellipsis}
.crit .pill-texte{color:#fff}.crit .pill-brand{border-color:#3b4a1a}.crit .pill-extra{border-style:dashed}
.num{text-align:right;font-variant-numeric:tabular-nums}.num small{display:block;font-size:11px;color:var(--mute)}
.res b{color:#fff}.mute{color:var(--mute)}
.reco{display:block;font-size:11px;font-weight:700;margin-top:2px}.reco.up{color:#9ef01a}.reco.down{color:#ff8a7a}
.fall{display:flex;flex-direction:column;align-items:flex-end;gap:3px}.fall b{font-size:17px;color:#fff}
.srcs{display:flex;gap:3px}.src{font-size:9.5px;font-weight:800;border-radius:4px;padding:0 4px;background:#232833;color:var(--mute)}
.src.l{color:#d7ff38}.src.b-vtools{color:#7aa2ff}.src.b-kops{color:#ffb547}
details.menu{position:relative}details.menu>summary{list-style:none;cursor:pointer;width:32px;height:32px;border-radius:8px;display:grid;
place-items:center;color:var(--mute);font-size:18px;border:1px solid transparent}
details.menu>summary::-webkit-details-marker{display:none}details.menu>summary:hover{background:#242832;border-color:var(--line2);color:#fff}
details.menu.exp>summary{width:auto;height:auto;font-size:13px;display:inline-flex}
.mlist{position:absolute;right:0;top:36px;z-index:20;min-width:220px;background:#1b1e27;border:1px solid var(--line2);border-radius:12px;padding:6px;
box-shadow:0 18px 40px rgba(0,0,0,.45)}
.mlist a,.mlist button{display:block;width:100%;text-align:left;font:inherit;font-size:13px;color:var(--ink);background:none;border:0;padding:8px 10px;
border-radius:8px;text-decoration:none;cursor:pointer}
.mlist a:hover,.mlist button:hover{background:#262b36}.mlist .dan{color:var(--red)}.mlist form{margin:0}
.dlg{background:var(--card);color:var(--ink);border:1px solid var(--line2);border-radius:18px;padding:24px;max-width:640px;width:calc(100% - 32px)}
.dlg::backdrop{background:rgba(5,6,10,.7)}.dlg h2{margin:0 0 6px;font-size:18px}.dlg .x{position:absolute;right:14px;top:10px;background:none;
border:0;color:var(--mute);font-size:24px;cursor:pointer}
.dlg textarea{width:100%;font:12.5px ui-monospace,Menlo,monospace;background:#11141a;color:var(--ink);border:1px solid #303642;border-radius:10px;
padding:10px;margin:8px 0 12px}
.cpan{border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin:10px 0}.cpan .conn{max-width:none;border:0;padding:0;background:none}
.tok{display:flex;gap:8px;align-items:center}.tok code{flex:1;background:#11141a;border:1px solid #303642;border-radius:8px;padding:8px 10px;
font-size:12px;overflow:auto}
.filebtn{display:inline-block!important;font-size:12.5px;color:var(--blue)!important;cursor:pointer;margin-bottom:12px!important}
.filebtn input{display:none}.undo{display:flex;gap:10px;align-items:center;justify-content:space-between;border-top:1px solid var(--line);
margin-top:16px;padding-top:14px;font-size:12.5px;color:var(--mute)}
.newgrid.wide{max-width:1280px;grid-template-columns:minmax(0,1fr) 360px}
.improw{display:flex;gap:8px}.improw input{flex:1;margin:0!important}
.swgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:4px 0 14px}
.swl{display:flex!important;gap:10px;align-items:center;border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin:0!important;cursor:pointer}
.swl b{display:block;color:var(--ink);font-size:13px}.swl small{display:block;font-size:11.5px;color:var(--mute)}
.tagbox{display:flex;flex-wrap:wrap;gap:6px;align-items:center;background:var(--card);border:1px solid #303642;border-radius:10px;padding:6px 8px;
margin-bottom:6px;cursor:text}
.tagbox input{border:0!important;background:none!important;flex:1;min-width:140px;margin:0!important;padding:4px!important;outline:none}
.tag{display:inline-flex;align-items:center;gap:4px;background:#242832;border:1px solid var(--line2);border-radius:7px;padding:3px 4px 3px 9px;font-size:12.5px}
.tag button{background:none;border:0;color:var(--mute);cursor:pointer;font-size:14px;padding:0 3px}.tag button:hover{color:#fff}
.formact{display:flex;gap:8px;margin-top:8px;align-items:center}
.pvh{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute);margin:18px 0 8px}
.niche{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}.niche div{background:#13161d;border:1px solid var(--line);border-radius:10px;padding:8px 10px}
.niche b{display:block;font-size:16px;color:#fff}.niche span{font-size:11px;color:var(--mute)}
.pwarn{color:var(--warn);font-size:12.5px}
.recobox{border:1px solid #305941;background:#16221c;border-radius:14px;padding:14px;margin-top:16px}
.recobox .rb-h{font-size:15px;margin-bottom:6px}.recobox .rb-h b{color:var(--gok);font-size:19px}.recobox p{font-size:12.5px;color:#b1b8c5;margin:0 0 10px}
.recobox small{display:block;color:var(--mute);margin-top:8px;font-size:11.5px}.recobox.mute,.recobox.ok{border-color:var(--line);background:#13161d}
@media(max-width:1180px){.frow{grid-template-columns:48px minmax(140px,1fr) minmax(160px,1.4fr) 90px 84px 100px 60px 36px}}
@media(max-width:900px){.frow.fhead{display:none}.frow{grid-template-columns:44px 1fr auto 36px;grid-template-areas:"sw n f m" "c c c c" "p r b b";row-gap:8px}
.frow>div:nth-child(1){grid-area:sw}.frow>div:nth-child(2){grid-area:n}.frow>div:nth-child(3){grid-area:c}.frow>div:nth-child(4){grid-area:p;text-align:left}
.frow>div:nth-child(5){grid-area:r;text-align:left}.frow>div:nth-child(6){grid-area:b;justify-self:end}.frow>div:nth-child(7){grid-area:f}
.frow>div:nth-child(8){grid-area:m}.newgrid.wide{grid-template-columns:1fr}.swgrid{grid-template-columns:1fr}.top{flex-direction:column}.tactions{justify-content:flex-start}}
"""
