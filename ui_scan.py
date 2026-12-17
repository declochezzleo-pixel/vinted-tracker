"""Pages Opportunités façon ResellTrack : Scan, Traces, Top Vendeurs, Favoris (style de l'outil : thème clair).

Rendu HTML côté serveur ; les tableaux triables, les tiroirs « Flux » et le curseur « Objectif » sont en
JavaScript sans dépendance, alimentés par des données JSON intégrées à la page.
"""
import html
import json
from datetime import datetime
from urllib.parse import quote, urlencode

import filtres as F
import scans as S
import vendeurs as V

SUBPAGES = (("sellers", "Top Vendeurs", "/opportunities/sellers"), ("categories", "Catégories", "/opportunities/categories"),
            ("favorites", "Favoris", "/opportunities/favorites"))


def esc(x):
    return html.escape(str(x)) if x is not None else ""


def eur(x, dec=0):
    if x is None:
        return "—"
    s = f"{x:,.{dec}f}".replace(",", " ").replace(".", ",")
    return s + " €"


def pct(x):
    return "—" if x is None else f"{x * 100:.0f} %"


def num(x, dec=1):
    return "—" if x is None else f"{x:.{dec}f}".replace(".", ",")


def dur(d):
    if d is None:
        return "—"
    m = d * 1440
    if m < 60:
        return f"{max(1, round(m))} min"
    if m < 1440:
        return f"{m / 60:.0f} h"
    h = round(d * 24)
    j, hh = divmod(h, 24)
    return f"{j} j {hh} h" if hh else f"{j} j"


def date(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return "—"


def jdata(obj):
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def sparkline(values, w=110, h=30):
    vals = list(values) or [0]
    mx = max(vals) or 1
    step = w / max(1, len(vals) - 1)
    pts = [(round(i * step, 1), round(h - 3 - v / mx * (h - 6), 1)) for i, v in enumerate(vals)]
    line = " ".join(f"{x},{y}" for x, y in pts)
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}" aria-hidden="true">'
            f'<polygon points="0,{h} {line} {w},{h}" class="sa"/><polyline points="{line}" class="sl"/>'
            f'<circle cx="{pts[-1][0]}" cy="{pts[-1][1]}" r="2.6" class="sd"/></svg>')


def delta_pts(d):
    if d is None:
        return '<span class="dl flat">—</span>'
    p = round(d * 100)
    if p > 0:
        return f'<span class="dl up">▲ +{p} pts</span>'
    if p < 0:
        return f'<span class="dl down">▼ −{-p} pts</span>'
    return '<span class="dl flat">= 0 pt</span>'


def delta_pct(d):
    if d is None:
        return '<span class="dl flat">—</span>'
    p = round(d * 100)
    if p > 0:
        return f'<span class="dl up">▲ +{p} %</span>'
    if p < 0:
        return f'<span class="dl down">▼ −{-p} %</span>'
    return '<span class="dl flat">= 0 %</span>'


def head(title, sub, actions=""):
    return (f'<div class="top"><div><h1>{esc(title)}</h1><p class="sub">{sub}</p></div>'
            f'<div class="tactions">{actions}<a class="btn pri" href="/filters/new">+ Créer un filtre</a></div></div>')


def tabs(items, active):
    return '<nav class="otabs" aria-label="Onglets">' + "".join(
        f'<a class="{"on" if k == active else ""}" href="{esc(h)}" {"aria-current=page" if k == active else ""}>{esc(t)}</a>'
        for k, t, h in items) + "</nav>"


def bars(pairs, total=None, money=False):
    """Histogramme horizontal : [(libellé, valeur)]."""
    if not pairs:
        return '<p class="h2s">Pas encore de ventes.</p>'
    mx = max(v for _, v in pairs) or 1
    tot = total or sum(v for _, v in pairs) or 1
    return '<div class="hbars">' + "".join(
        f'<div class="hb"><span class="hbl" title="{esc(k)}">{esc(k)}</span><span class="pbar"><i style="width:{100 * v / mx:.0f}%"></i></span>'
        f'<span class="hbv">{eur(v) if money else v}<small>{"" if money else f" · {100 * v / tot:.0f} %"}</small></span></div>'
        for k, v in pairs) + "</div>"


def star(kind, key, label, on, data=None):
    return (f'<button type="button" class="btn star {"on" if on else ""}" data-fav="{esc(kind)}" data-key="{esc(key)}" '
            f'data-label="{esc(label)}" data-data="{esc(json.dumps(data or {}, ensure_ascii=False))}" '
            f'aria-pressed="{"true" if on else "false"}">{"★ Favori" if on else "☆ Ajouter aux favoris"}</button>')


# ================================================================ Scan : liste + formulaire

def scan_form(con, cfg, c=None, title="", mode="niche", editing=None, errors=()):
    c = c or {"search_text": "", "catalog": [], "brand": [], "status": [], "price_from": None, "price_to": None,
              "domains": list(S.REGIONS["ouest"][1])}
    region, _ = S.region_of(c.get("domains") or [])
    cats = F.labels(con, "catalog")
    blabels = F.labels(con, "brand")
    brand_opts = "".join(f'<option value="{esc(n)} #{esc(i)}">' for i, n in F.suggestions(con, "brand", limit=8000))
    picks = lambda name, opts, sel: "".join(
        f'<label class="pick"><input type="checkbox" name="{name}" value="{esc(i)}" {"checked" if str(i) in sel else ""}>{esc(n)}</label>'
        for i, n in opts)
    err = ('<div class="msg err" role="alert">' + "<br>".join(esc(e) for e in errors) + "</div>") if errors else ""
    regions = "".join(f'<option value="{k}" {"selected" if region == k else ""}>{esc(lab)}</option>'
                      for k, (lab, _) in S.REGIONS.items())
    regions += f'<option value="" {"selected" if not region else ""}>Choisir les pays…</option>'
    countries = "".join(
        f'<label class="pick"><input type="checkbox" name="domain" value="{d}" {"checked" if d in (c.get("domains") or []) else ""}>'
        f'{S.FLAGS.get(d, "")} {esc(n)}</label>' for d, n in F.PAYS)
    brand_tags = "".join(f'<span class="tag" data-v="{esc((blabels.get(str(b), "") + " #" + str(b)) if blabels.get(str(b)) else str(b))}">'
                         f'{esc(blabels.get(str(b), "#" + str(b)))}<button type="button" aria-label="Retirer">×</button></span>'
                         for b in c.get("brand") or [])
    cat_chips = "".join(f'<input type="hidden" name="catalog" value="{esc(i)}" data-label="{esc(cats.get(str(i), "#" + str(i)))}">'
                        for i in c.get("catalog") or [])
    action = "/opportunities/scan/save"
    return f"""{err}<form class="card form scanform" method="post" action="{action}" id="sf" novalidate>
  <input type="hidden" name="editing" value="{esc(editing or '')}">
  <div class="sfhead"><div class="seg" role="radiogroup" aria-label="Mode">
    <label><input type="radio" name="mode" value="niche" {"checked" if mode != "vendeur" else ""}><span>Niche</span></label>
    <label><input type="radio" name="mode" value="vendeur" {"checked" if mode == "vendeur" else ""}><span>Vendeur</span></label></div>
    <div class="improw"><input name="url" id="surl" placeholder="…ou colle une URL de recherche Vinted" inputmode="url"></div></div>
  <div class="sfgrid">
    <div><label for="sq">Recherche</label><input id="sq" name="search_text" value="{esc(c.get('search_text') or '')}" placeholder="ex. trench (facultatif)"></div>
    <div><label for="stitle">Nom du scan</label><input id="stitle" name="title" value="{esc(title)}" placeholder="automatique : catégorie, prix, pays"></div>
  </div>
  <label>Catégories</label>
  <div id="scat-picks" class="catpicks">{cat_chips}</div>
  <details id="scat" class="catpicker"><summary>Parcourir l'arborescence Vinted</summary>
    <input id="scat-q" type="search" placeholder="Rechercher une catégorie… (ex. trench)" aria-label="Rechercher une catégorie">
    <button type="button" class="btn" id="scat-back" hidden></button><div id="scat-levels" class="catlevels"></div></details>
  <script type="application/json" id="scat-tree">{jdata(F.CATALOGUE)}</script>
  <label for="sbt">Marques <em>(facultatif)</em></label>
  <div class="tagbox" data-name="brand">{brand_tags}<input id="sbt" list="sbrands" placeholder="Tape une marque…"><datalist id="sbrands">{brand_opts}</datalist></div>
  <div class="sfgrid">
    <div class="prices"><div><label for="spmin">Prix min (€)</label><input id="spmin" name="price_from" inputmode="decimal" value="{'' if c.get('price_from') is None else f"{c['price_from']:g}"}"></div>
      <div><label for="spmax">Prix max (€)</label><input id="spmax" name="price_to" inputmode="decimal" value="{'' if c.get('price_to') is None else f"{c['price_to']:g}"}"></div></div>
    <div><label for="sreg">Pays du vendeur</label><select id="sreg" name="region">{regions}</select></div>
  </div>
  <div class="picks" id="scountries" {"hidden" if region else ""}>{countries}</div>
  <p class="h2s">Le pays correspond au site Vinted interrogé (vinted.fr, vinted.de…) : Vinted ne donne pas le pays du vendeur dans ses résultats. Un site est lu à la fois, à tour de rôle.</p>
  <label>État</label><div class="picks">{picks('status', F.ETATS, [str(x) for x in c.get('status') or []])}</div>
  <div class="activechips" id="schips" aria-live="polite"></div>
  <div class="formact"><button class="btn pri" type="submit">{'Enregistrer le scan' if editing else 'Lancer le scan'}</button>
    {f'<a class="btn" href="/opportunities/scan/view?name={quote(editing)}">Annuler</a>' if editing else ''}</div>
</form>
<script>{SCAN_FORM_JS}</script>"""


def scan_history(con, cfg, rows, favs):
    if not rows:
        return '<div class="empty">Aucun scan pour l\'instant. Lance ton premier scan ci-dessus : les chiffres se remplissent au fil des jours.</div>'
    trs = []
    for row, st, ov in rows:
        m = S.meta(row)
        cats = F.labels(con, "catalog")
        c = m.get("criteria") or {}
        cat_txt = ", ".join(cats.get(str(i), "#" + str(i)).split(" › ")[-1] for i in (c.get("catalog") or [])[:2]) or "Toutes catégories"
        thumbs = "".join(f'<img src="{esc(p)}" alt="" loading="lazy">' for p in ov["thumbs"][:3]) or '<span class="nothumb"></span>'
        badge = ('<span class="obadge bonne">Résultats fiables</span>' if st["reliable"]
                 else f'<span class="obadge surveiller">Collecte · J+{st["age"]}</span>')
        trs.append(f"""<tr data-q="{esc(S.norm(m.get('title', '') + ' ' + cat_txt))}">
  <td><a class="srow" href="/opportunities/scan/view?name={quote(row['name'])}"><span class="thumbs">{thumbs}</span>
    <span><b>{esc(m.get('title'))}</b>{' <span class="favmark" title="Favori">★</span>' if row['name'] in favs else ''}<br>
    <small>{date(row['created_at'])} · {esc(cat_txt)}</small></span></a></td>
  <td>{badge}<br><small class="foot">{st['n']} annonces · {st['sold']} ventes</small></td>
  <td class="n">{pct(ov['rate'])}</td><td class="n">{eur(ov['avg_price'])}</td><td class="n">{dur(ov['speed'])}</td>
  <td class="n"><div class="spk">{sparkline(ov['per_day'].values())}<b>{ov['sold']}</b></div></td></tr>""")
    return f"""<div class="tbar"><input type="search" id="hq" placeholder="Rechercher un scan…" aria-label="Rechercher un scan"></div>
<div class="table-scroll"><table class="otable" id="hist"><thead><tr><th>Scan</th><th>Statut</th><th class="n">Conversion</th>
<th class="n">Prix moyen</th><th class="n">Délai de vente</th><th class="n">Ventes (14 j)</th></tr></thead><tbody>{''.join(trs)}</tbody></table></div>
<script>(()=>{{const q=document.getElementById('hq');q.oninput=()=>{{const v=q.value.toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g,'');
document.querySelectorAll('#hist tbody tr').forEach(tr=>tr.hidden=v&&!tr.dataset.q.includes(v));}};}})();</script>"""


def page_scan_list(con, cfg, history, favs, errors=(), form_values=None):
    fv = form_values or {}
    body = head("Scan", "Analyse une catégorie entière de Vinted : ce qui se vend, à quel prix, en combien de temps, "
                "par marque et par modèle.")
    body += scan_form(con, cfg, fv.get("criteria"), fv.get("title", ""), fv.get("mode", "niche"), errors=errors)
    body += f'<section class="card"><h2>Historique des scans</h2><p class="h2s">Prix estimés : dernier prix affiché (le prix négocié est inconnu). Une annonce retirée n\'est jamais comptée comme vendue.</p>{scan_history(con, cfg, history, favs)}</section>'
    return body


# ================================================================ Scan : page d'un scan

def criteria_pills(con, c):
    cats = F.labels(con, "catalog")
    bl = F.labels(con, "brand")
    out = []
    for i in c.get("catalog") or []:
        out.append(cats.get(str(i), "#" + str(i)).split(" › ")[-1] + (" · " + cats.get(str(i), "").split(" › ")[0] if " › " in cats.get(str(i), "") else ""))
    for b in c.get("brand") or []:
        out.append(bl.get(str(b), "#" + str(b)))
    if c.get("search_text"):
        out.append(f"« {c['search_text']} »")
    st = dict(F.ETATS)
    if c.get("status"):
        out.append(", ".join(st.get(str(s), s) for s in c["status"]))
    if c.get("price_from") is not None or c.get("price_to") is not None:
        lo, hi = c.get("price_from"), c.get("price_to")
        out.append(f"{lo:g}–{hi:g} €" if lo is not None and hi is not None else (f"≥ {lo:g} €" if lo is not None else f"≤ {hi:g} €"))
    flags = " ".join(S.FLAGS.get(d, d) for d in c.get("domains") or [])
    return "".join(f'<span class="cpill">{esc(p)}</span>' for p in out) + f'<span class="cpill flags" title="{esc(S.region_of(c.get("domains") or [])[1])}">{flags}</span>'


def page_scan(con, cfg, row, tab, reposts, st, ov, niches_, models_, fav_scan, fav_keys, period_txt):
    m = S.meta(row)
    c = m.get("criteria") or {}
    name = row["name"]
    q = lambda **kw: "/opportunities/scan/view?" + urlencode({"name": name, "tab": tab, **({"reposts": "1"} if reposts else {}), **kw})
    status_badge = (f'<span class="obadge bonne">{esc(st["text"])}</span>' if st["reliable"]
                    else f'<span class="obadge surveiller">{esc(st["text"])}</span>')
    actions = f"""<div class="sactions">
  {star('scan', name, m.get('title'), fav_scan, {'href': '/opportunities/scan/view?name=' + quote(name)})}
  <a class="btn" href="/filters/new?{urlencode({'from_scan': name})}">Ajouter aux filtres</a>
  <a class="btn" href="/opportunities/scan/edit?name={quote(name)}">Modifier</a>
  <a class="btn" href="/opportunities/scan/export?{urlencode({'name': name, **({'reposts': '1'} if reposts else {})})}">Exporter CSV</a>
  <form method="post" action="/opportunities/scan/delete" onsubmit="return confirm('Supprimer ce scan et ses annonces ?')">
    <input type="hidden" name="name" value="{esc(name)}"><button class="btn dan" type="submit">Supprimer</button></form></div>"""
    top = f"""<div class="top shead"><div><p class="crumb"><a href="/opportunities/scan">← Scans</a></p>
  <h1>{esc(m.get('title'))}</h1>
  <p class="sub">{st['n']} annonces analysées · {esc(period_txt)} · {status_badge}</p>
  <div class="cpills">{criteria_pills(con, c)}</div></div>
  <div class="tactions"><a class="btn pri" href="/filters/new">+ Créer un filtre</a></div></div>{actions}
<div class="stabs">{tabs((("overview", "Synthèse", q(tab="overview")), ("niche", "Niche", q(tab="niche")), ("modeles", "Modèles", q(tab="modeles"))), tab)}
  <label class="swl small"><span class="switch"><input type="checkbox" id="reposts" {"checked" if reposts else ""}
  onchange="location.href=this.checked?'{q(reposts='1')}':'{'/opportunities/scan/view?' + urlencode({'name': name, 'tab': tab})}'"><span class="slider"></span></span>
  <span><b>Inclure les republications</b><small>même vendeur, même titre : comptées une fois sinon</small></span></label></div>"""
    if tab == "niche":
        content = niche_tab(con, cfg, row, niches_, fav_keys)
    elif tab == "modeles":
        content = models_tab(con, cfg, row, models_, niches_, fav_keys)
    else:
        content = overview_tab(ov, st, cfg)
    return (top + DRAWER_HTML + f"<script>window.SCAN_NAME={jdata(name)};{COMMON_JS}</script>" + content)


def overview_tab(ov, st, cfg):
    warn = "" if st["reliable"] else (
        f'<div class="warn">Collecte en cours : les chiffres deviennent fiables après {S.cfg_get(cfg, "scan_fiable_jours")} jours '
        f'et {S.cfg_get(cfg, "scan_fiable_ventes")} ventes détectées (actuellement J+{st["age"]}, {st["sold"]} ventes).</div>')
    return f"""{warn}<div class="kpis">
  <div class="kpi"><span>Vitesse de vente</span><b>{dur(ov['speed'])}</b><small>délai médian entre la mise en ligne et la vente</small></div>
  <div class="kpi"><span>Prix moyen observé</span><b>{eur(ov['avg_price'])}</b><small>vendu : {eur(ov['avg_sold'])} (prix estimé)</small></div>
  <div class="kpi hl"><span>Taux de vente</span><b>{pct(ov['rate'])}</b><small>{delta_pts(ov['rate_delta'])} sur 7 j vs 7 j précédents</small></div>
  <div class="kpi"><span>Ventes détectées</span><b>{ov['sold']}</b><small>sur {ov['total']} annonces · {ov['gone']} retirées (non comptées)</small></div>
</div>
<div class="three">
  <section class="card"><h2>Top marque</h2><p class="h2s">{esc(ov['brands'][0][0]) if ov['brands'] else '—'}</p>{bars(ov['brands'], ov['sold'])}</section>
  <section class="card"><h2>Top taille</h2><p class="h2s">{esc(ov['sizes'][0][0]) if ov['sizes'] else '—'}</p>{bars(ov['sizes'], ov['sold'])}</section>
  <section class="card"><h2>Top genre</h2><p class="h2s">{esc(ov['genders'][0][0]) if ov['genders'] else '—'}</p>{bars(ov['genders'], ov['sold'])}</section>
</div>
<section class="card"><h2>Ventes détectées par jour</h2><p class="h2s">14 derniers jours</p>{daychart(ov['per_day'])}</section>"""


def daychart(per_day):
    mx = max(per_day.values()) or 1
    out = []
    for d, n in per_day.items():
        h = max(3, round(n / mx * 110)) if n else 3
        lab = datetime.fromisoformat(d).strftime("%d/%m")
        out.append(f'<div class="bar" title="{n} vente(s) le {lab}"><b>{n or ""}</b><i class="{"" if n else "z"}" style="height:{h}px"></i><em>{lab}</em></div>')
    return f'<div class="chart">{"".join(out)}</div>'


NICHE_COLS = (("score", "Score"), ("avg_price", "Prix moyen"), ("n", "Produits analysés"), ("rate", "% de vente"),
              ("sold", "Ventes totales"), ("sales_day", "Ventes/jour"), ("adds_day", "Ajouts/jour"), ("sell_days", "Temps de vente"))


def niche_tab(con, cfg, row, niches_, fav_keys):
    data = []
    for n in niches_:
        key = f"{row['name']}|{n['key']}"
        params = {"from_scan": row["name"], "niche_brand": n["brand"]}
        if n["brand_id"]:
            params["brand_id"] = n["brand_id"]
        if n["catalog_id"]:
            params["niche_catalog"] = n["catalog_id"]
        data.append({**{k: n[k] for k in ("brand", "brand_id", "catalog_id", "catalog", "catalog_path", "score", "badge",
                                           "badge_label", "avg_price", "n", "rate", "sold", "sales_day", "adds_day",
                                           "sell_days", "photo")},
                     "bkey": n["key"].split("|")[0], "known": n.get("known", False), "fav": key in fav_keys, "key": key,
                     "create": "/filters/new?" + urlencode(params)})
    filt = "".join(f'<div class="afr"><span>{esc(lab)}</span><input type="number" step="any" data-min="{k}" placeholder="min">'
                   f'<input type="number" step="any" data-max="{k}" placeholder="max"></div>' for k, lab in NICHE_COLS[1:])
    cols = "".join(f'<label><input type="checkbox" data-col="{k}" checked> {esc(lab)}</label>' for k, lab in NICHE_COLS)
    return f"""<section class="card"><div class="tbar">
  <input type="search" id="nq" placeholder="Rechercher une marque ou une catégorie…" aria-label="Rechercher une niche">
  <button type="button" class="btn" id="nnew" aria-pressed="false" title="Masque les marques de tes filtres et les grandes marques">Nouvelles marques uniquement</button>
  <details class="dd"><summary class="btn">Filtres avancés</summary><div class="ddp afp">{filt}
    <div class="formact"><button type="button" class="btn" id="nreset">Réinitialiser</button><button type="button" class="btn pri" id="napply">Appliquer</button></div></div></details>
  <details class="dd"><summary class="btn">Colonnes</summary><div class="ddp cols">{cols}</div></details>
  <span class="count" id="ncount"></span></div>
  <div class="table-scroll"><table class="otable" id="ntable"><thead></thead><tbody></tbody></table></div>
  <p class="foot">Niche = marque × catégorie. Score : taux de vente pondéré par le volume (comme le score marque) + prix moyen.
  « Faible » sous 5 produits analysés. Prix estimés (dernier prix affiché).</p></section>
<script type="application/json" id="ndata">{jdata(data)}</script>
<script>window.NCOLS={jdata(NICHE_COLS)};{NICHE_JS}</script>"""


def models_tab(con, cfg, row, models_, niches_, fav_keys):
    cats = F.labels(con, "catalog")
    coef = S.cfg_get(cfg, "objectif_coef")
    data = []
    for mo in models_:
        key = f"{row['name']}|{S.norm(mo['brand'])}|{mo['name']}"
        cat = cats.get(str(mo["catalog_id"]), "").split(" › ")[-1] if mo["catalog_id"] else ""
        create = {"from_scan": row["name"], "niche_brand": mo["brand"], "kw": mo["name"]}
        bid = next((n["brand_id"] for n in niches_ if S.norm(n["brand"]) == S.norm(mo["brand"]) and n["brand_id"]), None)
        if bid:
            create["brand_id"] = bid
        if mo["catalog_id"]:
            create["niche_catalog"] = mo["catalog_id"]
        data.append({"brand": mo["brand"], "bkey": S.norm(mo["brand"]), "name": mo["name"], "sales": mo["sales"],
                     "median": mo["median"], "photos": mo["photos"], "catalog": cat, "catalog_id": mo["catalog_id"],
                     "ids": mo["ids"], "key": key, "fav": key in fav_keys, "create": "/filters/new?" + urlencode(create)})
    niche_opts = "".join(f'<option value="{esc(n["key"])}">{esc(n["brand"])} · {esc(n["catalog"])} ({n["sold"]})</option>'
                         for n in niches_ if n["sold"])
    fees = {"pct": float(cfg.get("frais_protection_pct", 5)), "fix": float(cfg.get("frais_protection_fixe", 0.7))}
    return f"""<section class="card"><div class="tbar mbar">
  <label class="obj">Objectif <b id="mcoefv">x{coef:g}</b><input type="range" id="mcoef" min="1.5" max="4" step="0.1" value="{coef:g}" aria-label="Coefficient de revente visé"></label>
  <select id="mniche" aria-label="Niche"><option value="">Toutes les niches</option>{niche_opts}</select>
  <select id="msort" aria-label="Tri"><option value="pot">Meilleur potentiel</option><option value="sales">Plus de ventes</option>
    <option value="margin">Plus forte marge</option><option value="price">Prix de revente</option></select>
  <input type="search" id="mq" placeholder="Rechercher un modèle…" aria-label="Rechercher un modèle">
  <div class="seg small"><button type="button" class="on" data-view="cards">Fiches</button><button type="button" data-view="table">Tableau</button></div>
  <a class="btn" id="mcsv" href="/opportunities/scan/export-models?{urlencode({'name': row['name']})}">Exporter CSV</a>
  <span class="count" id="mcount"></span></div>
  <div id="mcards" class="mgrid"></div>
  <div id="mtable" class="table-scroll" hidden><table class="otable"><thead><tr><th>Modèle</th><th>Marque · catégorie</th><th class="n">Ventes</th>
    <th class="n">Achète sous</th><th class="n">Se revend</th><th class="n">Marge</th><th></th></tr></thead><tbody></tbody></table></div>
  <p class="foot">Modèle = suite de 1 à 3 mots du titre (sans la marque, la catégorie, les tailles, les couleurs ni les mots vides),
  gardée dès 3 ventes. Se revend = médiane des prix vendus (prix estimés). Achète sous = revente ÷ objectif, frais de protection
  acheteur déduits ({fees['pct']:g} % + {fees['fix']:.2f} €).</p></section>
<script type="application/json" id="mdata">{jdata(data)}</script>
<script>window.FEES={jdata(fees)};{MODELS_JS}</script>"""


# ================================================================ Top Vendeurs

def seller_tabs(active):
    if active=="pieces":
        return ""
    return (tabs((("selection","Découverte","/opportunities/sellers"),
                 ("pieces","Pièces vendues","/opportunities/sellers?vue=pieces")),active)
        + '<details class="work-fold" '+("open" if active!="selection" else "")+'><summary>Mesures détaillées</summary>'
        + tabs((("ventes","Ventes observées","/opportunities/sellers?vue=ventes"),
                ("rythme","Rythme des ventes","/opportunities/sellers?vue=rythme"),
                ("catalogue","Vérifications en cours","/opportunities/sellers?vue=catalogue")),active)
        + '<a href="/opportunities/traces">Vendeurs suivis</a></details>')


def page_sellers(con, cfg, rows, total, q, cats_opts, brand_opts, traced):
    def opt(name, val, lab, cur):
        return f'<option value="{esc(val)}" {"selected" if str(cur) == str(val) else ""}>{esc(lab)}</option>'
    period = q.get("period", "30")
    form = f"""<form class="card tbar sfilters" method="get" action="/opportunities/sellers">
  <input type="hidden" name="vue" value="ventes">
  <select name="cat" aria-label="Catégorie"><option value="">Toutes les catégories</option>{''.join(opt('cat', i, n, q.get('cat', '')) for i, n in cats_opts)}</select>
  <input name="brand" list="sbr" value="{esc(q.get('brand', ''))}" placeholder="Marque" aria-label="Marque"><datalist id="sbr">{''.join(f'<option value="{esc(b)}">' for b in brand_opts)}</datalist>
  <select name="country" aria-label="Pays"><option value="">Tous les sites</option>{''.join(opt('country', d, S.FLAGS.get(d, '') + ' ' + n, q.get('country', '')) for d, n in F.PAYS)}</select>
  <select name="gamme" aria-label="Gamme de prix"><option value="">Toutes gammes</option>{''.join(opt('gamme', k, lab, q.get('gamme', '')) for k, lab, _, _ in V.GAMMES)}</select>
  <select name="pro" aria-label="Pro ou particulier"><option value="">Pro et particuliers</option>{opt('pro', 'pro', 'Pro', q.get('pro', ''))}{opt('pro', 'particulier', 'Particuliers', q.get('pro', ''))}</select>
  <label class="minv">Ventes min <input name="min" type="number" min="1" value="{esc(q.get('min', '1'))}"></label>
  <select name="sort" aria-label="Tri">{opt('sort', 'ca', 'Tri : CA estimé', q.get('sort', 'ca'))}{opt('sort', 'ventes', 'Tri : ventes', q.get('sort', 'ca'))}{opt('sort', 'prix', 'Tri : prix moyen', q.get('sort', 'ca'))}</select>
  <select name="period" aria-label="Période">{''.join(opt('period', k, lab, period) for k, (lab, _) in V.PERIODS.items())}</select>
  <button class="btn pri" type="submit">Appliquer</button><a class="btn" href="/opportunities/sellers?vue=ventes">Effacer</a>
  <a class="btn" href="/opportunities/sellers/export?{esc(urlencode(q))}">Exporter CSV</a></form>"""
    mx = max([r["ca"] for r in rows] or [1]) or 1
    trs = []
    for r in rows:
        photos = "".join(f'<a href="{esc(p["link"])}" target="_blank" rel="noopener" class="tp"><img src="{esc(p["url"])}" alt="" loading="lazy"><span>{eur(p["price"])}</span></a>' for p in r["photos"])
        trs.append(f"""<tr><td class="n rank">{r['rank']}</td>
<td><a class="sv" href="/opportunities/seller?id={r['id']}&period={esc(period)}"><span class="av">{esc((r['login'] or '?')[:1].upper())}</span>
  <span><b>{esc(r['login'])}</b> {r['flag']}{' <span class="obadge pro">Pro</span>' if r['pro'] else ''}{' <span class="obadge bonne">Tracé</span>' if r['id'] in traced else ''}</span></a></td>
<td>{esc(r['niche_brand'] or '—')}<br><small class="foot">{esc(r['niche_cat'] or '')}</small></td>
<td><div class="tphotos">{photos}</div></td><td class="n"><b>{r['sales']}</b></td>
<td class="n"><div class="cabar"><span class="pbar"><i style="width:{100 * r['ca'] / mx:.0f}%"></i></span><b>{eur(r['ca'])}</b></div></td>
<td class="n">{eur(r['avg'])}<br><span class="obadge g-{esc(r['gamme'] or '')}">{esc(r['gamme_label'])}</span></td>
<td class="n">{sparkline(r['trend'], 90, 26)}</td></tr>""")
    table = ("<div class='table-scroll'><table class='otable'><thead><tr><th class='n'>Rang</th><th>Vendeur</th><th>Top niche</th>"
             "<th>Dernières ventes</th><th class='n'>Ventes</th><th class='n'>CA estimé</th><th class='n'>Prix moyen</th>"
             "<th class='n'>Tendance</th></tr></thead><tbody>" + "".join(trs) + "</tbody></table></div>") if rows else \
        '<div class="empty">Aucun vendeur avec ces filtres sur la période.</div>'
    return head("Top Vendeurs", "Compare les ventes repérées par le tracker et le compteur de ventes des profils.") + seller_tabs("ventes") + form + f"""
<section class="card"><p class="note"><b>{len(rows)} sur {total} vendeurs · {V.PERIODS[period][0]}</b> · Chaque annonce vendue compte une fois dans la collecte. Le CA estimé additionne les derniers prix affichés en euros.</p>
{table}</section>"""


# ================================================================ page vendeur

def linechart(series, labels, w=760, h=180, money=True, colors=None):
    """Courbes SVG simples : {nom: [valeurs]} sur les mêmes jours."""
    if not series or not labels:
        return '<p class="h2s">Pas encore de données.</p>'
    mx = max([max(v) for v in series.values() if v] or [1]) or 1
    n = len(labels)
    step = (w - 40) / max(1, n - 1)
    lines = []
    for i, (name, vals) in enumerate(series.items()):
        pts = " ".join(f"{30 + j * step:.1f},{h - 20 - v / mx * (h - 40):.1f}" for j, v in enumerate(vals))
        lines.append(f'<polyline class="ln ln{i % 5}" points="{pts}"><title>{esc(name)}</title></polyline>')
    ticks = "".join(f'<text x="{30 + j * step:.0f}" y="{h - 4}" class="tk">{esc(datetime.fromisoformat(d).strftime("%d/%m"))}</text>'
                    for j, d in enumerate(labels) if j % max(1, n // 7) == 0)
    legend = "".join(f'<span><i class="lg{i % 5}"></i>{esc(nm)}</span>' for i, nm in enumerate(series))
    top = eur(mx) if money else f"{mx:g}"
    return (f'<svg class="lchart" viewBox="0 0 {w} {h}" preserveAspectRatio="none" role="img">'
            f'<line x1="30" y1="{h - 20}" x2="{w - 10}" y2="{h - 20}" class="ax"/><text x="2" y="14" class="tk">{esc(top)}</text>'
            f'{"".join(lines)}{ticks}</svg><div class="legend">{legend}</div>')


def page_seller(con, cfg, p, tab, fav_on):
    html_ = _page_seller(con, cfg, p, tab, fav_on)
    return html_ if tab == "flux" else f"<script>{COMMON_JS}</script>" + html_


def _page_seller(con, cfg, p, tab, fav_on):
    period = p["period"]
    q = lambda **kw: "/opportunities/seller?" + urlencode({"id": p["id"], "period": period, "tab": tab, **kw})
    per = "".join(f'<a class="{"on" if k == period else ""}" href="{esc(q(period=k))}">{esc(lab)}</a>' for k, (lab, _) in V.PERIODS.items())
    trace_btn = ('<a class="btn" href="/opportunities/traces">Suivi activé</a>' if p["trace"] else
                 f'<form method="post" action="/opportunities/traces/new"><input type="hidden" name="profile" value="{esc(p["url"])}">'
                 f'<button class="btn pri" type="submit">Suivre ce vendeur</button></form>')
    top = f"""<div class="top"><div><p class="crumb"><a href="/opportunities/sellers">← Top Vendeurs</a></p>
<h1><span class="av big">{esc(p['login'][:1].upper())}</span> {esc(p['login'])} {p['flag']}{' <span class="obadge pro">Pro</span>' if p['pro'] else ''}</h1>
<p class="sub">Vendeur vu dans ta collecte · <a href="{esc(p['url'])}" target="_blank" rel="noopener">Voir sur Vinted ↗</a></p></div>
<div class="tactions">{star('vendeur', str(p['id']), p['login'], fav_on, {'href': '/opportunities/seller?id=' + str(p['id'])})}{trace_btn}
<a class="btn" href="/opportunities/sellers?vue=pieces&amp;vendeur={p['id']}">Comparer ses ventes</a>
<a class="btn pri" href="/filters/new">+ Créer un filtre</a></div></div>
<div class="stabs">{tabs((("overview", "Synthèse", q(tab="overview")), ("niche", "Niche", q(tab="niche")), ("flux", "Flux", q(tab="flux"))), tab)}
<nav class="periods" aria-label="Période">{per}</nav></div>"""
    c, d = p["cur"], p["delta"]
    if tab == "niche":
        trs = "".join(f"<tr><td><b>{esc(n['brand'])}</b></td><td>{esc(n['catalog'])}</td><td class='n'>{n['sales']}</td>"
                      f"<td class='n'>{eur(n['ca'])}</td><td class='n'>{eur(n['avg'])}</td><td class='n'>{dur(n['delay'])}</td></tr>"
                      for n in p["niches"]) or "<tr><td colspan='6' class='empty'>Aucune vente sur la période.</td></tr>"
        return top + f"""<section class="card"><h2>Niches du vendeur</h2><p class="h2s">Marque × catégorie, sur la période</p>
<div class="table-scroll"><table class="otable"><thead><tr><th>Marque</th><th>Catégorie</th><th class="n">Ventes</th><th class="n">CA estimé</th>
<th class="n">Panier moyen</th><th class="n">Délai médian</th></tr></thead><tbody>{trs}</tbody></table></div></section>"""
    if tab == "flux":
        return top + f"""<section class="card"><h2>Flux de ventes</h2><p class="h2s">{len(p['cards'])} vente(s) sur la période</p>
<div class="dfilters" id="ffil"></div><div class="grid" id="fgrid"></div></section>
<script type="application/json" id="fdata">{jdata(p['cards'])}</script><script>{COMMON_JS}</script><script>FLUX.mount(document.getElementById('ffil'),document.getElementById('fgrid'),JSON.parse(document.getElementById('fdata').textContent));</script>"""
    labels = list(p["daily_ca"].keys())

    def topblock(items, label_sub):
        if not items:
            return '<p class="h2s">Pas encore de ventes sur la période.</p>'
        mx = max(x["ca"] for x in items) or 1
        return "".join(f"""<details class="tb"><summary><span class="hbl">{esc(x['name'])}</span><span class="pbar"><i style="width:{100 * x['ca'] / mx:.0f}%"></i></span>
<span class="hbv">{x['sales']} · {eur(x['ca'])}</span></summary><div class="tbs">{''.join(f"<div><span>{esc(s['name'])}</span><b>{s['sales']} · {eur(s['ca'])}</b></div>" for s in x['subs']) or '<small>—</small>'}</div>
<small class="foot">{esc(label_sub)}</small></details>""" for x in items)
    fast = p["fastest"]
    big = p["biggest"]
    g = p["growth"]
    lead = p["top_brands"][0] if p["top_brands"] else None
    if lead:
        top += f'<div class="work-flags">Première marque observée · {esc(lead["name"])} · {lead["sales"]} vente(s). <a href="/opportunities/sellers?vue=pieces&amp;vendeur={p["id"]}">Voir les modèles comparables →</a></div>'
    return top + f"""<div class="kpis">
<div class="kpi hl"><span>CA estimé</span><b>{eur(c['ca'])}</b><small>{delta_pct(d['ca'])} vs période précédente</small></div>
<div class="kpi"><span>Ventes</span><b>{c['sales']}</b><small>{num(c['per_day'])}/jour · {delta_pct(d['sales'])}</small></div>
<div class="kpi"><span>Panier moyen</span><b>{eur(c['basket'])}</b><small>{delta_pct(d['basket'])}</small></div>
<div class="kpi"><span>Délai moyen de vente</span><b>{dur(c['delay'])}</b><small>{delta_pct(d['delay'])}</small></div>
<div class="kpi"><span>Publications/jour</span><b>{num(c['pubs_day'])}</b><small>{delta_pct(d['pubs_day'])} · annonces vues</small></div></div>
<section class="card"><h2>CA estimé et publications</h2><p class="h2s">Par jour, sur la période</p>
{linechart({'CA estimé (€)': list(p['daily_ca'].values()), 'Publications (×10 €)': [x * 10 for x in p['daily_pub'].values()]}, labels, w=1100)}</section>
<div class="two"><section class="card"><h2>Top marques</h2><p class="h2s">Ventes et CA estimé · déplie pour voir les catégories</p>{topblock(p['top_brands'], 'catégories de cette marque')}</section>
<section class="card"><h2>Top catégories</h2><p class="h2s">Ventes et CA estimé · déplie pour voir les marques</p>{topblock(p['top_cats'], 'marques de cette catégorie')}</section></div>
<details class="card"><summary>Publications et estimations détaillées</summary><div class="two"><section class="card"><h2>Analyse des publications</h2>{'' if p['trace'] else '<p class="warn">Pose une trace pour suivre ses publications : sans trace, seules les annonces vues par tes autres trackers sont comptées.</p>'}
<div class="mstats"><div><b>{num(p['events_day'].get('nouvelle', 0))}</b><span>nouvelles annonces/jour</span></div>
<div><b>{num(p['events_day'].get('baisse', 0))}</b><span>modifications de prix/jour</span></div>
<div><b>{p['events'].get('republication', 0)}</b><span>republications</span></div></div></section>
<section class="card"><h2>Métriques</h2><div class="mstats">
<div><b>{eur(big['price']) if big else '—'}</b><span>panier le plus élevé{(' · ' + esc(big['brand'])) if big else ''}</span></div>
<div><b>{dur(p['fastest_days'])}</b><span>vente la plus rapide{(' · ' + esc(fast['brand'])) if fast else ''}</span></div>
<div><b>{('+' + eur(g['gain'])) if g and g['gain'] > 0 else '—'}</b><span>plus forte croissance{(' · ' + esc(g['brand'])) if g and g['gain'] > 0 else ''}</span></div></div></section></div>
<div class="two"><section class="card"><h2>CA par marque</h2>{linechart(p['brand_series'], labels, w=500)}</section>
<section class="card"><h2>CA par catégorie</h2>{linechart(p['cat_series'], labels, w=500)}</section></div></details>"""


# ================================================================ Traces

def page_traces(con, cfg, cards, err=""):
    form = f"""<form class="card tbar traceform" method="post" action="/opportunities/traces/new">
<b>Suivre ce vendeur</b><input name="profile" placeholder="Login ou URL du profil Vinted (…/member/123456-login)" aria-label="Login ou URL du profil" required>
<input name="tag" placeholder="Tag (facultatif)" maxlength="30" aria-label="Tag"><button class="btn pri" type="submit">Poser la trace</button></form>
{f'<div class="msg err">{esc(err)}</div>' if err else ''}"""
    if not cards:
        grid = '<div class="empty">Aucune trace. Pose une trace sur un vendeur, ou crée un filtre : chaque filtre est une trace de niche.</div>'
    else:
        out = []
        for c in cards:
            photos = "".join(f'<img src="{esc(u)}" alt="" loading="lazy">' for u in c["photos"]) or '<span class="nophotos">Pas encore de vente</span>'
            out.append(f"""<a class="trc" href="{esc(c['link'])}"><div class="trh"><div><h3>{esc(c['title'])}</h3>
<span class="obadge {'pro' if c['kind'] == 'vendeur' else 'niche'}">{esc(c['tag'])}</span>{'' if c['active'] else ' <span class="obadge faible">En pause</span>'}</div>{sparkline(c['trend'])}</div>
<div class="trm"><b>{c['sold_24']}</b><span>ventes sur 24 h</span></div><div class="trp">{photos}</div>
<div class="trf"><span>Créée le {date(c['created'])}</span><span>{c['changes']} changement(s) détecté(s) sur 7 j</span></div></a>""")
        grid = f'<div class="trgrid">{"".join(out)}</div>'
    return head("Suivis", "Suis un vendeur ou une niche dans le temps : ventes, nouvelles annonces, baisses de prix.") + form + grid + \
        '<p class="foot">Trace de niche = un de tes filtres (sa fiche). Trace vendeur = son dressing public relu régulièrement, dans une file séparée qui ne ralentit pas le flux direct. Changements d\'une niche = nouvelles annonces sur 7 jours.</p>'


# ================================================================ Favoris

KIND_LABELS = {"scan": "Scan", "niche": "Niche", "modele": "Modèle", "vendeur": "Vendeur"}


def favorite_trends(con):
    """Deux périodes glissantes, une seule observation par annonce."""
    from collections import defaultdict
    counts = defaultdict(lambda: [0, 0])
    rows = con.execute("""SELECT id,brand,seller_id,julianday('now')-julianday(MAX(sold_at)) AS age
        FROM items WHERE status='sold' AND sold_at>=strftime('%Y-%m-%dT%H:%M:%SZ','now','-14 days')
        GROUP BY id""")
    for _, brand, seller, age in rows:
        if age is None or not 0 <= age < 14:
            continue
        if brand:
            counts[("marque",brand.strip().casefold())][int(age>=7)] += 1
        if seller:
            counts[("vendeur",str(seller))][int(age>=7)] += 1
    return counts


def page_favorites(con, cfg, favs, folders, current):
    counts = {}
    for f in favs:
        counts[f["folder"] or ""] = counts.get(f["folder"] or "", 0) + 1
    side = [f'<a class="{"on" if current is None else ""}" href="/opportunities/favorites">Tous <span>{len(favs)}</span></a>',
            f'<a class="{"on" if current == "" else ""}" href="/opportunities/favorites?folder=">Sans dossier <span>{counts.get("", 0)}</span></a>']
    for fo in folders:
        side.append(f"""<div class="fold {'on' if current == fo else ''}"><a href="/opportunities/favorites?folder={quote(fo)}">{esc(fo)} <span>{counts.get(fo, 0)}</span></a>
<details class="dd"><summary aria-label="Options du dossier">⋯</summary><div class="ddp">
<form method="post" action="/opportunities/favorites/folder/rename"><input type="hidden" name="old" value="{esc(fo)}"><input name="new" value="{esc(fo)}" aria-label="Nouveau nom"><button class="btn" type="submit">Renommer</button></form>
<form method="post" action="/opportunities/favorites/folder/delete" onsubmit="return confirm('Supprimer ce dossier ? Ses favoris restent, sans dossier.')"><input type="hidden" name="name" value="{esc(fo)}"><button class="btn dan" type="submit">Supprimer</button></form></div></details></div>""")
    shown = [f for f in favs if current is None or (f["folder"] or "") == current]
    opts = lambda cur: "".join(f'<option value="{esc(x)}" {"selected" if x == cur else ""}>{esc(x or "Sans dossier")}</option>' for x in [""] + folders)
    cards = []
    from urllib.parse import urlsplit, parse_qs
    counts = favorite_trends(con) if shown else {}
    for f in shown:
        data = json.loads(f["data"] or "{}")
        href = data.get("href") or ""
        if not href.startswith("/opportunities/") or "\\" in href:
            href = "#"
        target = urlsplit(href)
        params = parse_qs(target.query)
        change = ""
        key = None
        if target.path == "/opportunities/seller" and params.get("id"):
            key = ("vendeur",params["id"][0])
        elif target.path == "/opportunities/niches" and params.get("marque"):
            key = ("marque",params["marque"][0].strip().casefold())
        if key and key in counts:
            recent, previous = counts[key]
            change = f'<p>Sur 7 jours · {recent} ventes observées pour cette marque, contre {previous} les 7 jours précédents.</p>'
            if key[0]=="vendeur":
                change = change.replace("cette marque","ce vendeur")
        cards.append(f"""<div class="favc"><div class="favh"><span class="obadge niche">{esc(KIND_LABELS.get(f['kind'], f['kind']))}</span>
<a href="{esc(href)}"><b>{esc(f['label'])}</b></a></div>
<small class="foot">{esc(data.get('sub') or '')} · ajouté le {date(f['created_at'])}</small>
{change}<div class="favact"><form method="post" action="/opportunities/favorites/move"><input type="hidden" name="id" value="{f['id']}">
<select name="folder" onchange="this.form.submit()" aria-label="Dossier">{opts(f['folder'] or '')}</select></form>
<form method="post" action="/opportunities/favorites/delete"><input type="hidden" name="id" value="{f['id']}"><button class="btn dan" type="submit">Retirer</button></form></div></div>""")
    grid = f'<div class="favgrid">{"".join(cards)}</div>' if cards else '<div class="empty">Aucun favori ici. Ajoute des scans, niches, modèles ou vendeurs avec ☆.</div>'
    return head("Favoris", "Tes scans, niches, modèles et vendeurs mis de côté, rangés en dossiers.") + f"""<div class="favlay">
<aside class="card favside"><h2>Dossiers</h2>{''.join(side)}
<form method="post" action="/opportunities/favorites/folder/new" class="newfold"><input name="name" placeholder="Nouveau dossier" maxlength="40" aria-label="Nouveau dossier" required>
<button class="btn" type="submit">Créer</button></form></aside><section>{grid}</section></div>"""


# ================================================================ styles (variables du thème actuel)

CSS = """
/* --- Opportunités façon ResellTrack (thème clair de l'outil) --- */
.navgrp{display:flex;flex-direction:column}
.navgrp>summary{list-style:none;cursor:pointer}.navgrp>summary::-webkit-details-marker{display:none}
.navgrp>summary .t:after{content:" ▾";color:var(--mute);font-size:11px}.navgrp:not([open])>summary .t:after{content:" ▸"}
.masthead .nav.sub{padding-left:24px;font-size:12.5px}
.otabs{display:flex;gap:2px;border-bottom:1px solid var(--line);margin:0 0 18px;flex-wrap:wrap}
.otabs a{padding:9px 14px;text-decoration:none;color:var(--mute);font-weight:560;border-bottom:2px solid transparent;margin-bottom:-1px}
.otabs a.on{color:var(--ink);border-bottom-color:var(--acc)}.otabs a:hover{color:var(--ink)}
.stabs{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;flex-wrap:wrap;margin:0 0 4px}.stabs .otabs{margin:0;border:0}
.stabs{border-bottom:1px solid var(--line);margin-bottom:18px}
.crumb{margin:0 0 6px;font-size:13px}.crumb a{text-decoration:none}
.sactions{display:flex;gap:8px;flex-wrap:wrap;margin:-8px 0 16px}.sactions form{margin:0}
.cpills{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px}
.cpill{font-size:12px;font-weight:560;border:1px solid var(--line2);background:var(--card);border-radius:20px;padding:3px 10px;color:var(--ink2)}
.cpill.flags{letter-spacing:2px}
.obadge{display:inline-block;font-size:10.5px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;border-radius:5px;padding:2px 7px;
  border:1px solid var(--line);background:var(--card2);color:var(--ink2);white-space:nowrap;vertical-align:middle}
.obadge.bonne{background:var(--bs);color:var(--acc2);border-color:var(--acc)}
.obadge.surveiller{background:var(--brass-bg);color:var(--warn);border-color:#ead9ac}
.obadge.faible{background:#fbefed;color:var(--red);border-color:#efcfc9}
.obadge.pro{background:var(--side);color:var(--ink);border-color:var(--line2)}.obadge.niche{background:var(--bs);color:var(--acc2);border-color:var(--bs)}
.obadge.g-luxe{background:var(--side);color:var(--acc2);border-color:var(--acc)}.obadge.g-premium{background:var(--bs);color:var(--acc2)}
.pbar{display:inline-block;flex:1;min-width:50px;height:7px;border-radius:7px;background:var(--line);overflow:hidden;vertical-align:middle}
.pbar i{display:block;height:100%;background:var(--acc);border-radius:7px}
.three{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px}.three>.card{margin:0 0 18px;min-width:0}
.hbars{display:flex;flex-direction:column;gap:8px}
.hb,.tb>summary{display:grid;grid-template-columns:minmax(80px,1fr) 1.4fr auto;gap:10px;align-items:center;font-size:13px}
.hbl{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink2)}.hbv{font-variant-numeric:tabular-nums;font-weight:600;text-align:right;white-space:nowrap}
.hbv small{color:var(--mute);font-weight:400}
.tb{border-bottom:1px solid var(--line);padding:7px 0}.tb>summary{cursor:pointer;list-style:none}.tb>summary::-webkit-details-marker{display:none}
.tbs{padding:6px 0 2px 14px;display:grid;gap:3px;font-size:12.5px}.tbs div{display:flex;justify-content:space-between;color:var(--ink2)}
.tbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 14px}.tbar input[type=search]{flex:1;min-width:200px}
.tbar .count{margin-left:auto;color:var(--mute);font-size:12.5px}
.btn.on,.btn[aria-pressed=true]{background:var(--bs);border-color:var(--acc);color:var(--acc2)}
.star.on{color:var(--acc2)}
.dd{position:relative}.dd>summary{list-style:none}.dd>summary::-webkit-details-marker{display:none}
.ddp{position:absolute;z-index:15;top:calc(100% + 6px);left:0;background:var(--card);border:1px solid var(--line2);border-radius:var(--r);
  padding:12px;min-width:240px;box-shadow:0 12px 30px rgba(22,33,50,.12)}
.ddp.cols{display:grid;gap:6px}.ddp.cols label{display:flex;gap:8px;align-items:center;font-size:13px}
.afp{min-width:360px}.afr{display:grid;grid-template-columns:1.3fr 1fr 1fr;gap:6px;align-items:center;margin-bottom:6px;font-size:12.5px}
.afr input{width:100%;padding:5px 8px!important;font-size:13px!important}
.otable th{cursor:default}.otable th[data-k]{cursor:pointer;user-select:none}.otable th[data-k]:hover{color:var(--ink)}
.otable th.sorted:after{content:" ↓"}.otable th.sorted.asc:after{content:" ↑"}
.otable td{vertical-align:middle}#ntable th,#ntable td{padding-left:8px;padding-right:8px}#ntable th{white-space:normal;line-height:1.25}#ntable .pbar{min-width:34px}#ntable .cellbar{min-width:86px;gap:6px}#ntable .ract{flex-wrap:nowrap}.otable .nm{display:flex;gap:10px;align-items:center}
.otable .nm img,.otable .nm .ph0{width:40px;height:50px;object-fit:cover;border-radius:6px;background:var(--card2);flex:none}
.cellbar{display:flex;align-items:center;gap:8px;justify-content:flex-end;min-width:120px}.cellbar .pbar{max-width:70px}
.ract{display:flex;gap:6px;justify-content:flex-end;white-space:nowrap}.ract .btn{padding:5px 9px;font-size:12.5px}
.srow{display:flex;gap:12px;align-items:center;text-decoration:none;color:inherit}.srow small{color:var(--mute)}
.thumbs{display:flex;gap:3px}.thumbs img,.nothumb{width:34px;height:44px;object-fit:cover;border-radius:5px;background:var(--card2);display:block}
.spk{display:flex;gap:8px;align-items:center;justify-content:flex-end}
.favmark{color:var(--acc)}
.scanform .sfhead{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin-bottom:14px}.scanform .improw{flex:1;min-width:260px}
.scanform .improw input{width:100%;margin:0}
.seg{display:inline-flex;border:1px solid var(--line2);border-radius:var(--r-sm);overflow:hidden;background:var(--card)}
.seg label,.seg button{margin:0!important;cursor:pointer;font:inherit;font-size:13px;border:0;background:none;color:var(--ink2);padding:0}
.seg label input{position:absolute;opacity:0;width:0;height:0;margin:0}
.seg span,.seg button{display:block;padding:7px 14px;font-weight:560}
.seg label:has(input:checked) span,.seg button.on{background:var(--bs);color:var(--acc2)}
.seg.small span,.seg.small button{padding:5px 11px}
.sfgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 14px}
.catpicks{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px;min-height:6px}
.catpicks button{border:1px solid var(--acc);background:var(--bs);color:var(--acc2);border-radius:16px;padding:4px 10px;cursor:pointer;font:inherit;font-size:12.5px}
.catpicker{border:1px solid var(--line2);border-radius:var(--r-sm);padding:9px 12px;margin:0 0 14px}.catpicker summary{cursor:pointer;font-weight:560}
.catlevels{max-height:240px;overflow:auto;margin-top:8px}.catlevels .cat-row{display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid var(--line);padding:2px 0}
.catlevels label{display:flex!important;align-items:center;gap:8px;margin:0!important;flex:1;padding:5px;font-weight:400!important;color:var(--ink)!important}
.catlevels input{width:auto!important;margin:0!important}
.activechips{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:4px 0 14px}
.activechips .cpill button{border:0;background:none;color:var(--mute);cursor:pointer;padding:0 0 0 4px;font:inherit}
.activechips .clear{font-size:12.5px;border:0;background:none;color:var(--acc);cursor:pointer;font-weight:600}
.mbar .obj{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--ink2);margin:0}.mbar .obj b{min-width:34px}
.mbar input[type=range]{accent-color:var(--acc);width:130px}
.mgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.mcard{border:1px solid var(--line);border-radius:var(--r);padding:12px;background:var(--card);display:flex;flex-direction:column;gap:8px}
.mph{display:grid;grid-template-columns:repeat(3,1fr);gap:5px}.mph a{position:relative;display:block;aspect-ratio:4/5;border-radius:6px;overflow:hidden;background:var(--card2)}
.mph img{width:100%;height:100%;object-fit:cover;display:block}
.mph span,.tp span{position:absolute;left:4px;bottom:4px;font-size:11px;font-weight:650;background:rgba(255,255,255,.94);color:var(--ink);border-radius:4px;padding:1px 5px}
.mcard h3{margin:0;font-size:15px;text-transform:capitalize}.mcard .mb{color:var(--mute);font-size:12.5px}
.mflow{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px;background:var(--card2);border-radius:var(--r-sm);padding:8px;font-size:12px;color:var(--mute)}
.mflow b{display:block;font-size:15px;color:var(--ink)}.mflow .mg b{color:var(--g)}.mflow .neg b{color:var(--red)}
.mact{display:flex;gap:6px}.mact .btn{flex:1;padding:7px 8px;font-size:12.5px}
.drawer-bg{position:fixed;inset:0;background:rgba(22,33,50,.28);z-index:40}
.drawer{position:fixed;top:0;right:0;bottom:0;width:min(760px,100%);background:var(--bg);border-left:1px solid var(--line2);z-index:41;
  display:flex;flex-direction:column;box-shadow:-20px 0 50px rgba(22,33,50,.15)}
.drawer header{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:16px 20px;border-bottom:1px solid var(--line);background:var(--card)}
.drawer header h2{margin:0;font-size:16px}.drawer .dbody{padding:16px 20px;overflow:auto;flex:1}
.dfilters{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px;align-items:center}.dfilters input[type=number]{width:90px}
.dfilters .count{margin-left:auto;color:var(--mute);font-size:12.5px}
.it .flag{font-size:13px}
.sfilters{padding:12px 14px}.sfilters select{min-width:0;max-width:min(100%,260px)}.sfilters .minv{display:flex;gap:6px;align-items:center;font-size:13px;color:var(--ink2);margin:0}.sfilters .minv input{width:70px}
.note{font-size:13px;color:var(--ink2);background:var(--bs);border-radius:var(--r-sm);padding:9px 12px;margin:0 0 14px}
.rank{font-weight:700;color:var(--mute)}
.sv{display:flex;gap:10px;align-items:center;text-decoration:none;color:inherit}
.av{width:32px;height:32px;border-radius:50%;background:var(--bs);color:var(--acc2);display:grid;place-items:center;font-weight:700;flex:none}
.av.big{width:40px;height:40px;display:inline-grid;vertical-align:middle;font-size:18px}
.tphotos{display:flex;gap:4px}.tp{position:relative;display:block;width:44px;height:56px;border-radius:5px;overflow:hidden;background:var(--card2)}
.tp img{width:100%;height:100%;object-fit:cover;display:block}.tp span{font-size:9.5px;left:2px;bottom:2px;padding:0 3px}
.cabar{display:flex;gap:8px;align-items:center;justify-content:flex-end;min-width:150px}.cabar .pbar{max-width:80px}
.periods{display:flex;gap:2px;background:var(--card);border:1px solid var(--line);border-radius:var(--r-sm);padding:2px;margin-bottom:6px}
.periods a{padding:5px 10px;border-radius:5px;text-decoration:none;color:var(--mute);font-size:12.5px;font-weight:560}
.periods a.on{background:var(--bs);color:var(--acc2)}
.lchart{width:100%;height:190px;display:block}.lchart .ax{stroke:var(--line2)}.lchart .tk{font-size:10px;fill:var(--mute)}
.lchart .ln{fill:none;stroke-width:2;stroke-linejoin:round}
.ln0,.lg0{stroke:var(--acc);background:var(--acc)}.ln1,.lg1{stroke:var(--g);background:var(--g)}.ln2,.lg2{stroke:var(--brass);background:var(--brass)}
.ln3,.lg3{stroke:var(--red);background:var(--red)}.ln4,.lg4{stroke:var(--mute);background:var(--mute)}
.legend{display:flex;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--ink2);margin-top:6px}.legend i{display:inline-block;width:10px;height:3px;border-radius:2px;margin-right:5px;vertical-align:middle}
.mstats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.mstats div{background:var(--card2);border:1px solid var(--line);border-radius:var(--r-sm);padding:10px 12px}
.mstats b{display:block;font-size:19px;font-variant-numeric:tabular-nums}.mstats span{font-size:12px;color:var(--mute)}
.traceform{padding:12px 14px}.traceform input[name=profile]{flex:2;min-width:260px}.traceform input[name=tag]{width:160px}
.trgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:14px;margin-bottom:14px}
.trc{display:flex;flex-direction:column;gap:8px;text-decoration:none;color:inherit;background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:14px}
.trc:hover{border-color:var(--acc)}.trh{display:flex;justify-content:space-between;gap:8px}.trh h3{margin:0 0 4px;font-size:15px}
.trm{display:flex;align-items:baseline;gap:6px}.trm b{font-size:22px}.trm span{color:var(--mute);font-size:12.5px}
.trp{display:grid;grid-template-columns:repeat(6,1fr);gap:4px;min-height:52px}.trp img{width:100%;aspect-ratio:4/5;object-fit:cover;border-radius:5px;background:var(--card2)}
.nophotos{grid-column:1/-1;color:var(--mute);font-size:12.5px;align-self:center}
.trf{display:flex;justify-content:space-between;gap:8px;font-size:12px;color:var(--mute);flex-wrap:wrap}
.favlay{display:grid;grid-template-columns:240px minmax(0,1fr);gap:18px;align-items:start}
.favside a{display:flex;justify-content:space-between;padding:7px 9px;border-radius:var(--r-sm);text-decoration:none;color:var(--ink2);flex:1}
.favside a span{color:var(--mute);font-size:12px}.favside a.on,.favside .fold.on>a{background:var(--bs);color:var(--acc2);font-weight:600}
.favside .fold{display:flex;align-items:center;gap:4px}.favside .fold .ddp{left:auto;right:0}.favside .fold .ddp form{display:flex;gap:6px;margin-bottom:6px}
.favside .fold summary{cursor:pointer;padding:4px 8px;color:var(--mute)}
.newfold{display:flex;gap:6px;margin-top:12px}.newfold input{flex:1;min-width:0}
.favgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px}
.favc{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:14px;display:flex;flex-direction:column;gap:6px}
.favh{display:flex;gap:8px;align-items:center}.favh a{text-decoration:none;color:var(--ink)}
.favact{display:flex;gap:6px;margin-top:6px}.favact form{margin:0}.favact select{max-width:150px}
.pvnow{border-top:1px solid var(--line);margin-top:14px;padding-top:12px}
.pvnow .alert{font-size:12.5px;font-weight:600;border-radius:5px;padding:3px 8px;display:inline-block;margin-top:6px}
.pvnow .alert.strict{background:var(--brass-bg);color:var(--warn)}.pvnow .alert.large{background:#fbefed;color:var(--red)}
.pvnow .alert.ok{background:var(--bs);color:var(--acc2)}
.objbox{border-top:1px solid var(--line);margin-top:14px;padding-top:12px}.objbox input[type=range]{width:100%;accent-color:var(--acc)}
.objbox .ob{display:flex;justify-content:space-between;align-items:baseline}.objbox .ob b{font-size:20px}
@media(max-width:1100px){.three,.mstats{grid-template-columns:1fr}.favlay{grid-template-columns:1fr}.sfgrid{grid-template-columns:1fr}}
"""

# ================================================================ JavaScript

SCAN_FORM_JS = r"""(()=>{
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const tree=JSON.parse($('#scat-tree').textContent),paths=new Map(tree),parents=new Set(tree.map(([,p])=>JSON.stringify(p.slice(0,-1))));
const fold=s=>s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'');
const chosen=new Map($$('#scat-picks input').map(i=>[i.value,i.dataset.label]));let prefix=[];
const lev=$('#scat-levels'),q=$('#scat-q');
function sync(){const box=$('#scat-picks');box.replaceChildren();
 for(const [id,title] of chosen){const h=document.createElement('input');h.type='hidden';h.name='catalog';h.value=id;h.dataset.label=title;
  const b=document.createElement('button');b.type='button';const p=paths.get(id)||[title];b.textContent=(p.length>1?p[0]+' · ':'')+p[p.length-1]+' ×';
  b.setAttribute('aria-label','Retirer '+title);b.onclick=()=>{chosen.delete(id);sync();browse();};box.append(h,b);}chips();}
function browse(){const t=fold(q.value.trim());
 const items=t?tree.filter(([,p])=>fold(p.join(' ')).includes(t)).slice(0,200):tree.filter(([,p])=>p.length===prefix.length+1&&prefix.every((x,i)=>p[i]===x));
 const back=$('#scat-back');back.hidden=!!t||!prefix.length;back.textContent='‹ '+prefix.join(' › ');lev.replaceChildren();
 if(!items.length)lev.textContent='Aucune catégorie trouvée.';
 for(const [id,p] of items){const row=document.createElement('div'),l=document.createElement('label'),c=document.createElement('input');
  row.className='cat-row';c.type='checkbox';c.checked=chosen.has(id);l.append(c,t?p.join(' › '):p[p.length-1]);row.append(l);
  c.onchange=()=>{if(c.checked)chosen.set(id,p.join(' › '));else chosen.delete(id);sync();};
  if(!t&&parents.has(JSON.stringify(p))){const n=document.createElement('button');n.type='button';n.className='btn';n.textContent='›';
   n.setAttribute('aria-label','Parcourir '+p.join(' › '));n.onclick=()=>{prefix=p;browse();};row.append(n);}lev.append(row);}}
$('#scat-back').onclick=()=>{prefix=prefix.slice(0,-1);browse();};q.oninput=browse;
const box=$('.scanform .tagbox'),inp=box.querySelector('input');
function addTag(v){v=v.trim();if(!v||[...box.querySelectorAll('.tag')].some(x=>x.dataset.v===v))return;const s=document.createElement('span');
 s.className='tag';s.dataset.v=v;s.textContent=v.replace(/\s*#\d+$/,'')||v;const b=document.createElement('button');b.type='button';b.textContent='×';
 b.setAttribute('aria-label','Retirer');s.append(b);box.insertBefore(s,inp);tagsync();}
function tagsync(){box.querySelectorAll('input[type=hidden]').forEach(x=>x.remove());box.querySelectorAll('.tag').forEach(t=>{
 const h=document.createElement('input');h.type='hidden';h.name='brand';h.value=t.dataset.v;box.append(h);});chips();}
box.addEventListener('click',e=>{if(e.target.tagName==='BUTTON'){e.target.parentNode.remove();tagsync();}else inp.focus();});
inp.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===','){e.preventDefault();addTag(inp.value);inp.value='';}});
inp.addEventListener('change',()=>{if(/#\d+$/.test(inp.value)){addTag(inp.value);inp.value='';}});
inp.addEventListener('blur',()=>{if(inp.value.trim()){addTag(inp.value);inp.value='';}});
const reg=$('#sreg');reg.onchange=()=>{$('#scountries').hidden=!!reg.value;chips();};
function chips(){const out=[];const add=(t,fn)=>out.push([t,fn]);
 if($('#sq').value.trim())add('« '+$('#sq').value.trim()+' »',()=>{$('#sq').value='';});
 for(const [id,t] of chosen)add(t.split(' › ').pop(),()=>{chosen.delete(id);sync();browse();});
 box.querySelectorAll('.tag').forEach(t=>add(t.dataset.v.replace(/\s*#\d+$/,''),()=>{t.remove();tagsync();}));
 const lo=$('#spmin').value,hi=$('#spmax').value;if(lo||hi)add(lo&&hi?lo+'–'+hi+' €':lo?'≥ '+lo+' €':'≤ '+hi+' €',()=>{$('#spmin').value='';$('#spmax').value='';});
 $$('input[name=status]:checked').forEach(c=>add(c.parentNode.textContent.trim(),()=>{c.checked=false;}));
 add(reg.value?reg.options[reg.selectedIndex].text:$$('input[name=domain]:checked').map(c=>c.parentNode.textContent.trim()).join(', ')||'Aucun pays',null);
 const el=$('#schips');el.replaceChildren();
 for(const [t,fn] of out){const s=document.createElement('span');s.className='cpill';s.textContent=t;
  if(fn){const b=document.createElement('button');b.type='button';b.textContent='×';b.setAttribute('aria-label','Retirer '+t);b.onclick=()=>{fn();chips();};s.append(b);}el.append(s);}
 if(out.length>1){const c=document.createElement('button');c.type='button';c.className='clear';c.textContent='Tout effacer';
  c.onclick=()=>{$('#sq').value='';chosen.clear();sync();browse();box.querySelectorAll('.tag').forEach(t=>t.remove());tagsync();
   $('#spmin').value='';$('#spmax').value='';$$('input[name=status]').forEach(x=>x.checked=false);reg.value='ouest';$('#scountries').hidden=true;chips();};el.append(c);}}
$('#sf').addEventListener('input',chips);sync();browse();tagsync();})();"""

COMMON_JS = r"""
window.E=s=>(s??'').toString().replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
window.EUR=(x,d=0)=>x==null?'—':x.toFixed(d).replace('.',',').replace(/\B(?=(\d{3})+(?!\d))/g,' ')+' €';
window.DUR=d=>{if(d==null)return'—';const m=d*1440;if(m<60)return Math.max(1,Math.round(m))+' min';if(m<1440)return Math.round(m/60)+' h';
 const H=Math.round(d*24),j=Math.floor(H/24),h=H%24;return h?j+' j '+h+' h':j+' j';};
window.FLUX={card(c){const p=c.photos||[];return `<div class="it"><div class="ph">${p.length?p.map(u=>`<img loading="lazy" src="${E(u)}" alt="">`).join(''):'<img alt="">'}${c.favs?`<span class="fav">♥ ${c.favs}</span>`:''}</div>
<div class="inf"><div class="row1"><span class="brand">${E(c.brand)}</span><span class="flag" title="Site Vinted">${c.flag||''}</span></div>
<div class="ttl" title="${E(c.title)}">${E(c.title)}</div><div class="meta">${[c.size?'Taille '+E(c.size):'',E(c.cond||'')].filter(Boolean).join(' · ')}</div>
<div class="row2"><span class="pr">${EUR(c.price,2)}</span><span class="in">Vendu en ${DUR(c.in)}</span></div>
<div class="row3"><span class="ago">il y a ${DUR(c.ago)}</span><a class="lk" href="${E(c.url)}" target="_blank" rel="noopener">Voir l’annonce ↗</a></div></div></div>`;},
 mount(fil,grid,D){fil.innerHTML=`<input type="search" class="xfq" placeholder="Rechercher…" aria-label="Rechercher"><select class="xfb" aria-label="Marque"><option value="">Toutes les marques</option></select>
<select class="xfc" aria-label="État"><option value="">Tous les états</option></select><input class="xfmin" type="number" min="0" placeholder="Prix min" aria-label="Prix min">
<input class="xfmax" type="number" min="0" placeholder="Prix max" aria-label="Prix max"><select class="xfs" aria-label="Tri"><option value="recent">Plus récent</option>
<option value="fast">Vendu le plus vite</option><option value="pdesc">Prix décroissant</option><option value="pasc">Prix croissant</option></select><span class="count"></span>`;
 const g=s=>fil.querySelector(s);[...new Set(D.map(c=>c.brand))].sort().forEach(b=>g('.xfb').add(new Option(b,b)));
 [...new Set(D.map(c=>c.cond).filter(Boolean))].sort().forEach(b=>g('.xfc').add(new Option(b,b)));let lim=40;
 const draw=()=>{const q=g('.xfq').value.trim().toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'').split(/ +/),b=g('.xfb').value,cd=g('.xfc').value,mn=parseFloat(g('.xfmin').value),mx=parseFloat(g('.xfmax').value),s=g('.xfs').value;
  let L=D.filter(c=>(!b||c.brand===b)&&(!cd||c.cond===cd)&&(isNaN(mn)||c.price>=mn)&&(isNaN(mx)||c.price<=mx)&&(!q||q.every(word=>(c.title+' '+c.brand).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'').includes(word))));
  if(s==='fast')L.sort((a,b)=>(a.in??1e9)-(b.in??1e9));if(s==='pdesc')L.sort((a,b)=>(b.price??0)-(a.price??0));if(s==='pasc')L.sort((a,b)=>(a.price??0)-(b.price??0));
  g('.count').textContent=L.length+' vente(s)';grid.innerHTML=L.slice(0,lim).map(FLUX.card).join('')||'<div class="empty">Aucune vente avec ces filtres.</div>';
  if(L.length>lim){const m=document.createElement('button');m.className='btn';m.textContent='Voir plus';m.onclick=()=>{lim+=40;draw();};grid.append(m);}};
 fil.oninput=()=>{lim=40;draw();};draw();}};
let fluxRequest;
window.openFlux=async(title,params)=>{
 fluxRequest?.abort();
 const request=fluxRequest=new AbortController();const bg=document.getElementById('dbg'),dr=document.getElementById('drawer');
 dr.querySelector('h2').textContent='Flux de ventes – '+title;bg.hidden=dr.hidden=false;const grid=dr.querySelector('.grid'),fil=dr.querySelector('.dfilters');
 grid.innerHTML='<p class="h2s">Chargement…</p>';fil.innerHTML='';
 try{const response=await fetch('/api/opportunities/flux?'+new URLSearchParams(params),{signal:request.signal});
 if(!response.ok)throw Error();
 const r=await response.json();if(request.signal.aborted)return;
 FLUX.mount(fil,grid,r.cards||[]);}catch(e){if(request.signal.aborted)return;grid.textContent='Erreur de chargement.';}
 dr.querySelector('.x').focus();};
window.closeFlux=()=>{fluxRequest?.abort();document.getElementById('dbg').hidden=document.getElementById('drawer').hidden=true;};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&document.getElementById('drawer')&&!document.getElementById('drawer').hidden)closeFlux();});
window.favToggle=async(btn)=>{const b=new URLSearchParams({kind:btn.dataset.fav,key:btn.dataset.key,label:btn.dataset.label,data:btn.dataset.data||'{}'});
 if(btn.disabled)return;btn.disabled=true;try{const response=await fetch('/api/favorites/toggle',{method:'POST',body:b});if(!response.ok)throw Error();const r=await response.json();if(typeof r.on!=='boolean')throw Error();btn.classList.toggle('on',r.on);btn.setAttribute('aria-pressed',r.on);
 if(btn.classList.contains('star'))btn.textContent=r.on?'★ Favori':'☆ Ajouter aux favoris';else btn.textContent=r.on?'★':'☆';}catch(e){alert('Favori non confirmé. Actualise la page pour vérifier son état.')}finally{btn.disabled=false;}};
document.addEventListener('click',e=>{const b=e.target.closest('[data-fav]');if(b){e.preventDefault();favToggle(b);}});
document.addEventListener('click',e=>{document.querySelectorAll('details.dd[open]').forEach(d=>{if(!d.contains(e.target))d.open=false;});});
"""

DRAWER_HTML = """<div class="drawer-bg" id="dbg" hidden onclick="closeFlux()"></div>
<aside class="drawer" id="drawer" hidden role="dialog" aria-modal="true" aria-label="Flux de ventes"><header><h2>Flux de ventes</h2>
<button class="btn x" type="button" onclick="closeFlux()" aria-label="Fermer">×</button></header>
<div class="dbody"><div class="dfilters"></div><div class="grid"></div></div></aside>"""

NICHE_JS = r"""(()=>{
const D=JSON.parse(document.getElementById('ndata').textContent),COLS=window.NCOLS;
const T=document.getElementById('ntable'),LS='vt-niche-cols';let hidden=new Set(JSON.parse(localStorage.getItem(LS)||'[]'));
let sortK='score',asc=false,onlyNew=false,lim={};
document.querySelectorAll('[data-col]').forEach(c=>{c.checked=!hidden.has(c.dataset.col);c.onchange=()=>{c.checked?hidden.delete(c.dataset.col):hidden.add(c.dataset.col);
 localStorage.setItem(LS,JSON.stringify([...hidden]));draw();};});
const fmt={score:n=>`<span class="obadge ${n.badge}">${E(n.badge_label)}</span> <b>${n.score}</b>`,avg_price:n=>EUR(n.avg_price),n:n=>n.n,
 rate:n=>`<div class="cellbar"><span class="pbar"><i style="width:${Math.round(n.rate*100)}%"></i></span><b>${Math.round(n.rate*100)} %</b></div>`,
 sold:n=>`<div class="cellbar"><span class="pbar"><i style="width:${Math.round(100*n.sold/MX)}%"></i></span><b>${n.sold}</b></div>`,
 sales_day:n=>n.sales_day.toFixed(2).replace('.',','),adds_day:n=>n.adds_day.toFixed(1).replace('.',','),sell_days:n=>DUR(n.sell_days)};
const MX=Math.max(1,...D.map(n=>n.sold));
document.getElementById('nnew').onclick=e=>{onlyNew=!onlyNew;e.currentTarget.setAttribute('aria-pressed',onlyNew);draw();};
document.getElementById('napply').onclick=()=>{lim={};document.querySelectorAll('[data-min],[data-max]').forEach(i=>{if(i.value==='')return;
 const k=i.dataset.min||i.dataset.max,v=parseFloat(i.value)/((k==='rate')?100:1);lim[k]=lim[k]||{};lim[k][i.dataset.min?'min':'max']=v;});draw();
 document.querySelector('.afp').closest('details').open=false;};
document.getElementById('nreset').onclick=()=>{document.querySelectorAll('[data-min],[data-max]').forEach(i=>i.value='');lim={};draw();
 document.querySelector('.afp').closest('details').open=false;};
document.getElementById('nq').oninput=draw;
function draw(){const q=document.getElementById('nq').value.trim().toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'').split(/ +/);
 let L=D.filter(n=>(!onlyNew||!n.known)&&(!q||q.every(word=>(n.brand+' '+n.catalog_path).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'').includes(word)))&&Object.entries(lim).every(([k,r])=>{const v=n[k];
  return v!=null&&(r.min==null||v>=r.min)&&(r.max==null||v<=r.max);}));
 L.sort((a,b)=>{const x=a[sortK]??-1e9,y=b[sortK]??-1e9;return (typeof x==='string'?x.localeCompare(y):x-y)*(asc?1:-1);});
 const cols=COLS.filter(([k])=>!hidden.has(k));
 T.tHead.innerHTML='<tr><th data-k="brand">Niche</th>'+cols.map(([k,l])=>`<th class="n ${sortK===k?'sorted'+(asc?' asc':''):''}" data-k="${k}">${E(l)}</th>`).join('')+'<th class="n">Actions</th></tr>';
 T.tBodies[0].innerHTML=L.slice(0,400).map((n,i)=>`<tr><td><div class="nm">${n.photo?`<img src="${E(n.photo)}" alt="" loading="lazy">`:'<span class="ph0"></span>'}<div><b>${E(n.brand)}</b><br><small class="foot">${E(n.catalog)}${n.known?' · marque connue':''}</small></div></div></td>`
  +cols.map(([k])=>`<td class="n">${fmt[k](n)}</td>`).join('')
  +`<td><div class="ract"><button type="button" class="btn" data-flux="${i}">Flux</button><a class="btn" href="${E(n.create)}">Créer le filtre</a>
  <button type="button" class="btn ${n.fav?'on':''}" data-fav="niche" data-key="${E(n.key)}" data-label="${E(n.brand+' · '+n.catalog)}" data-data='${E(JSON.stringify({href:location.pathname+'?name='+encodeURIComponent(SCAN_NAME)+'&tab=niche',sub:'Niche du scan'}))}' aria-pressed="${n.fav}" aria-label="Favori">${n.fav?'★':'☆'}</button></div></td></tr>`).join('')
  ||`<tr><td colspan="${cols.length+2}" class="empty">Aucune niche avec ces critères.</td></tr>`;
 T.querySelectorAll('[data-flux]').forEach(b=>{const n=L[+b.dataset.flux];b.onclick=()=>openFlux(n.brand+' · '+n.catalog,{scan:SCAN_NAME,brand:n.bkey,catalog:n.catalog_id??'',reposts:new URLSearchParams(location.search).get('reposts')||''});});
 T.querySelectorAll('th[data-k]').forEach(th=>th.onclick=()=>{const k=th.dataset.k;if(sortK===k)asc=!asc;else{sortK=k;asc=k==='brand';}draw();});
 document.getElementById('ncount').textContent=L.length+' niche(s)';}
draw();})();"""

MODELS_JS = r"""(()=>{
const D=JSON.parse(document.getElementById('mdata').textContent),F=window.FEES,LS='vt-objectif';
const $=s=>document.getElementById(s);let view='cards';const saved=parseFloat(localStorage.getItem(LS));if(saved>=1.5&&saved<=4)$('mcoef').value=saved;
const buy=(y,k)=>{if(!y)return null;const p=Math.floor((y/k-F.fix)/(1+F.pct/100));return p>0?p:null;};
const marge=(y,p)=>p==null?null:y-(p*(1+F.pct/100)+F.fix);
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{view=b.dataset.view;document.querySelectorAll('[data-view]').forEach(x=>x.classList.toggle('on',x===b));draw();});
['mcoef','mniche','msort','mq'].forEach(i=>$(i).addEventListener('input',draw));
function draw(){const k=parseFloat($('mcoef').value);$('mcoefv').textContent='x'+k.toFixed(1).replace('.',',').replace(',0','');localStorage.setItem(LS,k);
 $('mcsv').href=$('mcsv').href.replace(/&coef=[^&]*/,'')+'&coef='+k;
 const nk=$('mniche').value,q=$('mq').value.trim().toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'').split(/ +/),s=$('msort').value;
 let L=D.map(m=>{const x=buy(m.median,k);return {...m,buy:x,marge:marge(m.median,x)};}).filter(m=>(!nk||(m.bkey+'|'+(m.catalog_id??''))===nk)&&(!q||q.every(word=>(m.name+' '+m.brand).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'').includes(word))));
 const key={pot:m=>(m.marge||0)*m.sales,sales:m=>m.sales,margin:m=>m.marge||0,price:m=>m.median||0}[s];L.sort((a,b)=>key(b)-key(a));
 $('mcount').textContent=L.length+' modèle(s)';$('mcards').hidden=view!=='cards';$('mtable').hidden=view!=='table';
 const flux=(m)=>openFlux(m.name+' · '+m.brand,{scan:SCAN_NAME,ids:m.ids.join(','),reposts:new URLSearchParams(location.search).get('reposts')||''});
 const create=m=>m.create+(m.buy?'&niche_max='+m.buy:'');
 const fav=m=>`<button type="button" class="btn ${m.fav?'on':''}" data-fav="modele" data-key="${E(m.key)}" data-label="${E(m.name+' · '+m.brand)}" data-data='${E(JSON.stringify({href:location.pathname+'?name='+encodeURIComponent(SCAN_NAME)+'&tab=modeles',sub:'Modèle du scan'}))}' aria-pressed="${m.fav}" aria-label="Favori">${m.fav?'★':'☆'}</button>`;
 if(view==='cards'){$('mcards').innerHTML=L.slice(0,300).map((m,i)=>`<div class="mcard"><div class="mph">${m.photos.map(p=>`<a href="${E(p.link)}" target="_blank" rel="noopener"><img src="${E(p.url)}" alt="" loading="lazy"><span>${EUR(p.price)}</span></a>`).join('')}</div>
<div><h3>${E(m.name)}</h3><div class="mb">${E(m.brand)}${m.catalog?' · '+E(m.catalog):''} · ${m.sales} ventes</div></div>
<div class="mflow"><div>Achète sous<b>${EUR(m.buy)}</b></div><div>Se revend<b>${EUR(m.median)}</b></div><div class="${m.marge>0?'mg':'neg'}">Marge<b>${m.marge==null?'—':(m.marge>0?'+':'')+EUR(m.marge)}</b></div></div>
<div class="mact"><a class="btn pri" href="${E(create(m))}">Créer le filtre</a><button type="button" class="btn" data-m="${i}">Voir les ${m.sales} ventes</button>${fav(m)}</div></div>`).join('')||'<div class="empty">Aucun modèle avec au moins 3 ventes pour l’instant.</div>';
  $('mcards').querySelectorAll('[data-m]').forEach(b=>b.onclick=()=>flux(L[+b.dataset.m]));}
 else{$('mtable').querySelector('tbody').innerHTML=L.slice(0,500).map((m,i)=>`<tr><td><b>${E(m.name)}</b></td><td>${E(m.brand)}${m.catalog?' · '+E(m.catalog):''}</td><td class="n">${m.sales}</td>
<td class="n">${EUR(m.buy)}</td><td class="n">${EUR(m.median)}</td><td class="n">${m.marge==null?'—':EUR(m.marge)}</td>
<td><div class="ract"><a class="btn" href="${E(create(m))}">Créer le filtre</a><button type="button" class="btn" data-m="${i}">Ventes</button>${fav(m)}</div></td></tr>`).join('')
  ||'<tr><td colspan="7" class="empty">Aucun modèle avec au moins 3 ventes pour l’instant.</td></tr>';
  $('mtable').querySelectorAll('[data-m]').forEach(b=>b.onclick=()=>flux(L[+b.dataset.m]));}}
draw();})();"""
