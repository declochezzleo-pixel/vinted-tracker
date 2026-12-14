"""Pages Top Vendeurs (rythme réel des vendeurs) et Catégories (ce qui se vend le mieux). Thème clair de l'outil."""
from urllib.parse import urlencode

import live as L
import marche as MK
import modeles as MO
from ui_scan import esc, eur, head

CSS = """<style>
.mk-rate{display:flex;align-items:center;gap:8px;min-width:150px}.mk-rate .pbar{flex:1}
.mk-tags{display:flex;flex-wrap:wrap;gap:4px;margin-top:4px}.mk-tags span{font-size:11.5px;padding:2px 8px;border-radius:999px;
background:var(--bs,#f1effc);color:var(--ink)}
.mk-ph{display:flex;gap:6px}.mk-ph a{position:relative;display:block;width:46px;height:58px;border-radius:8px;overflow:hidden;
background:var(--line)}.mk-ph img{width:100%;height:100%;object-fit:cover}.mk-ph span{position:absolute;left:2px;bottom:2px;
font-size:10px;background:rgba(255,255,255,.9);border-radius:5px;padding:0 4px;color:#222}
.mk-kind{font-weight:640}.mk-kind a{color:inherit;text-decoration:none}.mk-kind a:hover{text-decoration:underline}
.mk-sub{color:var(--mute);font-size:12px}.mk-wait{color:var(--mute);font-size:12px}
table.otable td{vertical-align:middle}
.mk-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}
.mk-model{display:flex;justify-content:space-between;gap:10px;padding:8px 0;border-bottom:1px solid var(--line)}
.mk-model:last-child{border-bottom:0}
a.mk-nb{font-size:11.5px;padding:2px 8px;border-radius:999px;background:var(--acc,#6d5ce7);color:#fff;text-decoration:none}
.mk-stage{font-size:11px;color:var(--mute)}
</style>"""

KINDS = sorted(L._PRODUCT_NAMES)


def pct(x):
    return "—" if x is None else f"{x * 100:.0f} %"


def num(x, dec=1):
    return "—" if x is None else f"{x:.{dec}f}".replace(".", ",")


def days_txt(d):
    if d is None:
        return "—"
    if d < 1:
        return f"{max(1, round(d * 24))} h"
    return f"{num(d)} j"


def photos(ps):
    return '<div class="mk-ph">' + "".join(
        f'<a href="{esc(p.get("link") or "#")}" target="_blank" rel="noopener"><img src="{esc(p["url"])}" alt="" loading="lazy">'
        f'{"<span>" + eur(p["price"]) + "</span>" if p.get("price") else ""}</a>' for p in ps) + "</div>"


def tags(xs):
    return '<div class="mk-tags">' + "".join(f"<span>{esc(x)}</span>" for x in xs) + "</div>" if xs else ""


STAGES = {"confirmed": "Niche confirmée", "early": "Premières ventes", "interest": "Intérêt à vérifier"}


def niche_href(brand, kind):
    return "/opportunities/niches?" + urlencode({"marque": brand, "piece": kind.removesuffix(" enfant")})


def _opt(val, lab, cur):
    return f'<option value="{esc(val)}" {"selected" if str(cur) == str(val) else ""}>{esc(lab)}</option>'


# ================================================================ Top Vendeurs

def page_sellers(con, cfg, rows, total, q, counts):
    form = f"""<form class="card tbar sfilters" method="get" action="/opportunities/sellers">
  <select name="kind" aria-label="Type de pièce"><option value="">Toutes les pièces</option>{''.join(_opt(k, k, q.get('kind', '')) for k in KINDS)}</select>
  <input name="brand" value="{esc(q.get('brand', ''))}" placeholder="Marque" aria-label="Marque">
  <select name="gamme" aria-label="Gamme de prix"><option value="">Toutes gammes</option>{''.join(_opt(k, lab, q.get('gamme', '')) for k, lab, _, _ in MK.GAMMES)}</select>
  <select name="pro" aria-label="Pro ou particulier"><option value="">Pro et particuliers</option>{_opt('particulier', 'Particuliers', q.get('pro', ''))}{_opt('pro', 'Pro', q.get('pro', ''))}</select>
  <select name="sort" aria-label="Tri">{_opt('rythme', 'Tri : ventes par jour', q.get('sort', 'rythme'))}{_opt('ca', 'Tri : CA estimé par mois', q.get('sort', 'rythme'))}{_opt('total', 'Tri : ventes au total', q.get('sort', 'rythme'))}{_opt('prix', 'Tri : prix médian', q.get('sort', 'rythme'))}</select>
  <button class="btn pri" type="submit">Appliquer</button><a class="btn" href="/opportunities/sellers">Effacer</a>
  <a class="btn" href="/opportunities/sellers/export">Exporter CSV</a></form>"""
    kpis = f"""<div class="kpis">
  <div class="kpi hl"><span>Vendeurs mesurés</span><b>{counts['measured']}</b><small>rythme connu (au moins 2 relevés)</small></div>
  <div class="kpi"><span>Vendeurs suivis</span><b>{counts['tracked']}</b><small>{counts['profiles']} profils lus au total</small></div>
  <div class="kpi"><span>Relevés sur 24 h</span><b>{counts['today']}</b><small>compteurs de ventes relus</small></div></div>"""
    mx = max([r["rate"] for r in rows] or [1]) or 1
    trs = []
    for r in rows:
        trs.append(f"""<tr><td class="n rank">{r['rank']}</td>
<td><a class="sv" href="https://www.vinted.fr/member/{r['id']}" target="_blank" rel="noopener"><span class="av">{esc((r['login'] or '?')[:1].upper())}</span>
  <span><b>{esc(r['login'])}</b>{' <span class="obadge pro">Pro</span>' if r['pro'] else ''}<br><span class="mk-sub">{esc(r['country'])}{' · ' if r['country'] else ''}{r['feedback'] or 0} avis{(' · ' + str(round((r['rep'] or 0) * 5, 1)).replace('.', ',') + '/5') if r['rep'] else ''}</span></span></a></td>
<td>{tags(r['kinds']) or '<span class="mk-wait">—</span>'}<div class="mk-sub">{esc(', '.join(r['brands']))}</div></td>
<td>{photos(r['photos'])}</td>
<td class="n"><div class="mk-rate"><span class="pbar"><i style="width:{100 * r['rate'] / mx:.0f}%"></i></span><b>{num(r['rate'])}</b></div>
  <span class="mk-sub">≈ {round(r['month'])} / mois · sur {num(r['rate_days'])} j</span></td>
<td class="n">{r['given'] or 0}<br><span class="mk-sub">{r['listed'] or 0} en vente</span></td>
<td class="n">{eur(r['price'])}<br><span class="obadge g-{esc(r['gamme'] or '')}">{esc(r['gamme_label'])}</span></td>
<td class="n">{eur(r['ca'])}</td>
<td><a class="btn" href="/opportunities/seller?id={r['id']}">Détails</a></td></tr>""")
    if rows:
        table = ("<div class='table-scroll'><table class='otable'><thead><tr><th class='n'>Rang</th><th>Vendeur</th>"
                 "<th>Ce qu'il vend</th><th>Annonces</th><th class='n'>Ventes / jour</th><th class='n'>Ventes au total</th>"
                 "<th class='n'>Prix médian</th><th class='n'>CA estimé / mois</th><th></th></tr></thead><tbody>"
                 + "".join(trs) + "</tbody></table></div>")
    elif counts["measured"]:
        table = '<div class="empty">Aucun vendeur mesuré avec ces filtres.</div>'
    else:
        table = (f'<div class="empty">Mesure en cours : {counts["profiles"]} vendeur(s) relevé(s) une première fois. '
                 "Le rythme de vente s'affiche après un second relevé, environ 24 h plus tard.</div>")
    return CSS + head("Top Vendeurs", "Les vendeurs qui vendent le plus vite, d'après leur vrai compteur de ventes Vinted.") + kpis + form + f"""
<section class="card">{table}
<p class="foot">Chaque vendeur repéré par l'outil (ventes vues par tes filtres, exploration, annonces vendues vite) a son compteur
public « articles vendus » relevé environ une fois par jour. Ventes / jour = écart entre deux relevés, sur 8 jours au plus :
ce sont toutes ses ventes sur Vinted, pas seulement celles que tu as vues. Les vendeurs les plus rapides ont leur dressing lu
une fois par semaine pour savoir ce qu'ils vendent. CA estimé = ventes par mois × prix médian de ses annonces.
{total} vendeur(s) correspondent.</p></section>"""


# ================================================================ Catégories

def page_categories(con, cfg, rows, q, counts, days, niches=None):
    niches = niches or {}
    sort = q.get("sort", "vitesse")
    kids = q.get("enfant") == "1"
    cheap = q.get("petits") == "1"
    form = f"""<form class="card tbar sfilters" method="get" action="/opportunities/categories">
  <select name="sort" aria-label="Tri">{_opt('vitesse', 'Tri : vitesse de vente', sort)}{_opt('ventes', 'Tri : nombre de ventes', sort)}{_opt('prix', 'Tri : prix', sort)}</select>
  <select name="jours" aria-label="Période">{''.join(_opt(d, f'{d} derniers jours', days) for d in (7, 14, 30))}</select>
  <label class="minv"><input type="checkbox" name="enfant" value="1" {'checked' if kids else ''}> Enfant</label>
  <label class="minv"><input type="checkbox" name="petits" value="1" {'checked' if cheap else ''}> Petits prix</label>
  <button class="btn pri" type="submit">Appliquer</button></form>"""
    kpis = f"""<div class="kpis">
  <div class="kpi hl"><span>Annonces vérifiées</span><b>{counts['sample']}</b><small>échantillon tiré au hasard, {counts['today']} sur 24 h</small></div>
  <div class="kpi"><span>Vendues à 48 h</span><b>{counts['sold']}</b><small>dans l'échantillon</small></div>
  <div class="kpi"><span>Ventes repérées</span><b>{sum(r['sales'] for r in rows)}</b><small>sur {days} jours, toutes sources</small></div>
  <div class="kpi"><span>Catégories</span><b>{len(rows)}</b><small>assez de données pour être classées</small></div></div>"""
    mx = max([r["rate"] or 0 for r in rows] or [1]) or 1
    trs = []
    for n, r in enumerate(rows, 1):
        if r["rate"] is None:
            speed = f'<span class="mk-wait">mesure en cours ({r["sample"]} / {MK.cfg_get(cfg, "categorie_echantillon_min")})</span>'
        else:
            speed = (f'<div class="mk-rate"><span class="pbar"><i style="width:{100 * r["rate"] / mx:.0f}%"></i></span><b>{pct(r["rate"])}</b></div>'
                     f'<span class="mk-sub">{r["sold48"]} sur {r["sample"]} annonces</span>')
        link = "/opportunities/categories?" + urlencode({"kind": r["kind"], "jours": days})
        nb = niches.get(r["kind"].removesuffix(" enfant"), [])
        niche_cell = ('<div class="mk-tags">' + "".join(
            f'<a class="mk-nb" href="{esc(niche_href(x["brand"], r["kind"]))}">{esc(x["brand"])}</a>' for x in nb[:3]) +
            (f'<span>+{len(nb) - 3}</span>' if len(nb) > 3 else "") + "</div>") if nb else '<span class="mk-wait">—</span>'
        trs.append(f"""<tr><td class="n rank">{n}</td>
<td class="mk-kind"><a href="{esc(link)}">{esc(r['kind'][:1].upper() + r['kind'][1:])}</a>{tags([b for b, _ in r['brands'][:3]])}</td>
<td>{photos(r['photos'][:3])}</td>
<td class="n">{speed}</td><td class="n">{pct(r['rate7'])}</td>
<td class="n"><b>{r['sales']}</b><br><span class="mk-sub">{num(r['per_day'])} / jour</span></td>
<td class="n">{eur(r['price'])}<br><span class="mk-sub">demandé {eur(r['asked'])}</span></td>
<td class="n">{days_txt(r['delay'])}</td><td>{niche_cell}</td>
<td><a class="btn" href="{esc(link)}">Voir</a></td></tr>""")
    table = ("<div class='table-scroll'><table class='otable'><thead><tr><th class='n'>Rang</th><th>Catégorie</th><th>Dernières ventes</th>"
             "<th class='n'>Vendues en 48 h</th><th class='n'>Vendues en 7 j</th><th class='n'>Ventes repérées</th>"
             "<th class='n'>Prix vendu médian</th><th class='n'>Délai médian</th><th>Marques de niche</th><th></th></tr></thead><tbody>"
             + "".join(trs) + "</tbody></table></div>") if rows else \
        '<div class="empty">Pas encore assez de données. Les premières vérifications arrivent 48 h après le passage de l\'exploration.</div>'
    return CSS + head("Catégories", "Les types de vêtements qui se vendent le mieux : vitesse, volume et prix.") + kpis + form + f"""
<section class="card">{table}
<p class="foot">Vitesse : l'exploration voit les nouvelles annonces de tous les types de vêtements. Une partie, tirée au hasard,
est vérifiée environ 48 h après sa mise en ligne, puis une seconde fois vers 7 jours. La part vendue ne dépend donc pas de
tes filtres. Les annonces retirées ne comptent pas. Le classement par vitesse tient compte de la taille de l'échantillon.
Ventes repérées : toutes les ventes détectées par l'outil (filtres compris), une fois par annonce ; prix = derniers prix
affichés. Délai = temps entre la première observation et la vente détectée. Marques de niche : celles de la page
Marques de niche qui se vendent dans cette catégorie.</p></section>"""


def page_category(con, cfg, row, days, niches=(), others=()):
    title = row["kind"][:1].upper() + row["kind"][1:]
    models = MO.models(row["rows"], {}, min_ventes=2)[:20]
    brand_rows = "".join(f'<div class="mk-model"><span><b>{esc(b)}</b></span><span>{n} vente(s)</span></div>' for b, n in row["brands"]) \
        or '<p class="mk-wait">Pas encore de ventes repérées.</p>'
    model_rows = "".join(
        f'<div class="mk-model"><span><b>{esc(m["brand"])}</b> {esc(m["name"])}</span><span>{m["sales"]} vente(s) · {eur(m["median"])} '
        f'<a class="btn" href="/filters/new?{esc(urlencode({"discover": m["brand"] + " " + m["name"]}))}">Filtre</a></span></div>'
        for m in models) or '<p class="mk-wait">Aucun modèle vendu au moins 2 fois pour le moment.</p>'
    niche_rows = "".join(
        f'<div class="mk-model"><span><a href="{esc(niche_href(x["brand"], row["kind"]))}"><b>{esc(x["brand"])}</b></a> '
        f'<span class="mk-stage">{esc(STAGES.get(x["stage"], ""))}</span></span><span>{eur(x["price"])} médian</span></div>'
        for x in niches) or '<p class="mk-wait">Aucune marque de niche repérée dans cette catégorie pour le moment.</p>'
    state = {"candidat": "En attente d'analyse", "programmee": "Analyse programmée", "observation": "Ventes suivies",
             "reference": "Marque de référence", "grand_public": "Grand public", "trop_bon_marche": "Prix trop bas",
             "confidentielle": "Trop peu d'annonces"}
    other_rows = "".join(
        f'<div class="mk-model"><span><a href="/opportunities/niches?{esc(urlencode({"marque": x["brand"]}))}"><b>{esc(x["brand"])}</b></a> '
        f'<span class="mk-stage">{x["sales"]} vente(s) · {eur(x["price"])} · {esc(state.get(x["status"], "Pas encore repérée"))}</span></span>'
        + (f'<button class="btn mk-an" data-key="{esc(x["key"])}">Analyser</button>' if x["status"] == "candidat" else "")
        + '</div>' for x in others) or '<p class="mk-wait">Aucune autre marque peu connue vendue ici pour le moment.</p>'
    recent = sorted(row["rows"], key=lambda r: r["sold_at"], reverse=True)[:12]
    ph = []
    for r in recent:
        p = MK._photos(r)
        if p:
            ph.append({"url": p[0], "link": r["url"], "price": r["price"]})
    search = "https://www.vinted.fr/catalog?" + urlencode({"search_text": row["kind"], "order": "newest_first"})
    kpis = f"""<div class="kpis">
  <div class="kpi hl"><span>Vendues en 48 h</span><b>{pct(row['rate'])}</b><small>{row['sold48']} sur {row['sample']} annonces vérifiées</small></div>
  <div class="kpi"><span>Vendues en 7 jours</span><b>{pct(row['rate7'])}</b><small>{row['sample7']} annonces suivies 7 jours</small></div>
  <div class="kpi"><span>Ventes repérées</span><b>{row['sales']}</b><small>{num(row['per_day'])} par jour sur {days} jours</small></div>
  <div class="kpi"><span>Prix vendu médian</span><b>{eur(row['price'])}</b><small>prix demandé médian {eur(row['asked'])}</small></div>
  <div class="kpi"><span>Délai médian</span><b>{days_txt(row['delay'])}</b><small>de la mise en ligne à la vente</small></div></div>"""
    return CSS + f"""<div class="top"><div><p class="crumb"><a href="/opportunities/categories?jours={days}">← Catégories</a></p>
<h1>{esc(title)}</h1><p class="sub">Ce qui se vend dans cette catégorie sur les {days} derniers jours.</p></div>
<div class="tactions"><a class="btn" href="{esc(search)}" target="_blank" rel="noopener">Voir sur Vinted</a>
<a class="btn pri" href="/filters/new?{urlencode({'discover': row['kind']})}">+ Créer un filtre</a></div></div>{kpis}
<div class="mk-grid"><section class="card"><h2>Marques de niche dans cette catégorie</h2>
<p class="h2s">Celles de la page Marques de niche qui se vendent ici.</p>{niche_rows}</section>
<section class="card"><h2>Autres marques peu connues qui se vendent ici</h2>
<p class="h2s">Ni grand public, ni dans tes filtres, ni déjà en Marques de niche. « Analyser » les fait passer en priorité dans
l'analyse des niches.</p>{other_rows}</section></div>
<div class="mk-grid"><section class="card"><h2>Marques les plus vendues</h2>{brand_rows}</section>
<section class="card"><h2>Modèles qui se vendent</h2><p class="h2s">Mots du titre qui reviennent dans au moins 2 ventes d'une marque.</p>{model_rows}</section></div>
<section class="card"><h2>Dernières ventes</h2>{photos(ph) if ph else '<p class="mk-wait">Aucune vente repérée.</p>'}</section>
<script>document.querySelectorAll('.mk-an').forEach(b=>b.onclick=async()=>{{b.disabled=true;
try{{const r=await fetch('/opportunities/niches/analyze',{{method:'POST',body:new URLSearchParams({{key:b.dataset.key}})}});
b.textContent=r.ok?'Analyse programmée':'Indisponible';}}catch(e){{b.disabled=false;b.textContent='Réessayer';}}}});</script>"""
