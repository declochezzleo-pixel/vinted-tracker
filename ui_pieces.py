"""Recouper les ventes d'un vendeur avec celles des autres dressings."""
from urllib.parse import urlencode

from ui_scan import esc, eur, seller_tabs, date


def url(brand="", seller=None):
    params = {"vue":"pieces"}
    if brand:
        params["brand"] = brand
    if seller:
        params["vendeur"] = seller
    return "/opportunities/sellers?" + urlencode(params)


def card(r):
    if r["buy"]:
        reason = "Simulation au quart inférieur des prix"
    elif r["sold"] < 5:
        reason = "Moins de cinq ventes"
    elif not r["diverse"]:
        reason = "Ventes trop concentrées"
    elif not r["stable"]:
        reason = "Prix trop dispersés"
    else:
        reason = "Frais trop élevés"
    cap = eur(r["buy"]) if r["buy"] else "À observer"
    action = f"Tester un filtre à {cap}" if r["buy"] else "Préparer un filtre"
    vendors = " · ".join(f'<a href="/opportunities/seller?id={int(sid)}">Vendeur {i}</a>'
                         for i,sid in enumerate(r["vendors"],1))
    items = "".join(f"""<a class="pc-sale" target="_blank" rel="noopener" href="https://www.vinted.fr/items/{int(s['id'])}">
      <span>{esc(s['title'])} ↗<small>{date(s['sold_at'])} · vendeur {r['vendors'].index(s['seller_id'])+1}</small></span>
      <b>{eur(s["price"],2)}</b></a>""" for s in r["examples"])
    own = f" · dont {r['own']} chez ce vendeur" if r["own"] else ""
    pictures = [x for x in r["examples"] if x.get("photo")][:3]
    gallery = "".join(f"""<a target="_blank" rel="noopener" href="https://www.vinted.fr/items/{int(x['id'])}"
        title="{esc(x['title'])} · {eur(x['price'],2)}"><img loading="lazy" decoding="async" referrerpolicy="no-referrer"
        src="{esc(x['photo'])}" alt="{esc(x['title'])}" onerror="this.parentNode.remove()"></a>""" for x in pictures)
    model = " · ".join(x for x in (r["type"],r["detail"],r["sex"] if r["sex"]!="public non précisé" else "") if x)
    lo, hi = r["floor"], r["high"]
    marker = min(100,max(0,100*(r["price"]-lo)/(hi-lo))) if hi>lo else 50
    spread = f"""<div class="pc-range" title="Du premier au troisième quartile · repère à la médiane">
        <span>{eur(lo,2)}</span><i><em style="left:{marker:.1f}%"></em></i><span>{eur(hi,2)}</span></div>""" if r["sold"]>=5 and hi>lo else f'<div class="pc-range">{reason if not r["buy"] else "Prix de vente regroupés"}</div>'
    return f"""<article class="card pc-card">
      <div class="pc-photos"><span>{esc(r['brand'])}</span>{gallery}</div>
      <div class="pc-body">
       <div class="pc-title"><div><h2>{esc(r['brand'])}</h2><span>{esc(model)}</span></div>
        <span class="pc-status {'has-price' if r['buy'] else ''}">{'Simulation' if r['buy'] else 'À observer'}</span></div>
       <div class="pc-data"><div><small>Prix médian avant vente</small><b>{eur(r["price"],2)}</b></div>
        <div><small>Plafond simulé</small><b>{cap if r['buy'] else '—'}</b></div></div>
       {spread}
       <details><summary>{r['sold']} ventes · {r['sellers']} vendeurs{own}</summary>
       <p class="foot">{reason}. {r['recent']} vente(s) sur 7 jours. Dernière détection le {date(r['latest'])}.</p>
       <p class="foot">Quart inférieur {eur(r['floor'],2)} · quart supérieur {eur(r['high'],2)}. Jusqu’à 6 ventes récentes.</p>
       {items}<p>{vendors}</p></details>
       <div class="pc-actions"><a class="btn {'pri' if r['buy'] else ''}" href="{esc(r['create'])}">{action}</a>
        <a class="btn" target="_blank" rel="noopener" href="{esc(r['vinted'])}">Vinted ↗</a></div>
      </div>
    </article>"""


STYLE = """<style>
.pc-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(315px,100%),1fr));gap:20px;align-items:start}
.pc-grid .pc-card{margin:0;min-width:0;overflow-wrap:anywhere;padding:0;overflow:hidden;box-shadow:0 2px 6px #19183306}
.pc-photos{display:grid;height:clamp(214px,17vw,282px);grid-template-columns:1fr 1fr;grid-template-rows:1fr 1fr;gap:2px;position:relative;background:var(--card)}
.pc-photos>span{display:grid;place-items:center;position:absolute;inset:0;background:var(--bs);color:var(--acc)}
.pc-photos a{position:relative;overflow:hidden;min-height:0;min-width:0;background:var(--card2)}
.pc-photos a:first-of-type,.pc-photos a:nth-of-type(2):last-child{grid-row:span 2}
.pc-photos a:only-of-type{grid-column:span 2}
.pc-photos:has(a:nth-of-type(3)){grid-template-columns:2fr 1fr}
.pc-photos img{display:block;width:100%;height:100%;object-fit:cover;transition:transform .28s}
.pc-photos a:hover img{transform:scale(1.05)}
.pc-body{padding:18px 20px}
.pc-title,.pc-actions,.pc-sale,.pc-controls,.pc-desc,.pc-card summary{display:flex;align-items:center;gap:10px;justify-content:space-between}
.pc-title h2{margin:0;font-size:21px;letter-spacing:-.04em}
.pc-title span,.pc-card small{display:block;color:var(--mute);font-size:13px}
.pc-title span:first-letter{text-transform:uppercase}
.pc-title .pc-status{white-space:nowrap;align-self:start;padding:4px 8px;border-radius:5px;font-weight:600;background:#f2f3f6;color:#535869;font-size:12px}
.pc-title .has-price{color:#10694e;background:#def6ec}
.pc-data{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px;padding:12px 0;border-top:1px solid var(--line)}
.pc-data b{font-size:24px;letter-spacing:-.035em;font-variant-numeric:tabular-nums}
.pc-data div+div{padding-left:12px;border-left:1px solid var(--line)}
.pc-data div+div b,.pc-card details a{color:var(--acc)}
.pc-card summary{cursor:pointer;font-size:13px;font-weight:550;padding:12px 0;color:var(--ink2);list-style:none}
.pc-card summary::-webkit-details-marker{display:none}
.pc-card summary:after{content:"";width:6px;height:6px;border:solid currentColor;border-width:0 1.5px 1.5px 0;transform:rotate(45deg);margin-right:5px}
.pc-card details[open] summary:after{transform:rotate(225deg)}
.pc-sale{padding:9px 0;border-bottom:1px solid var(--line);font-size:13px;text-decoration:none}
.pc-sale b{white-space:nowrap;color:var(--ink)}
.pc-actions a:first-child{flex:1}
.pc-range{display:flex;align-items:center;gap:12px;color:var(--mute);font-size:12px;min-height:32px;padding-bottom:12px;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
.pc-range i{flex:1;height:4px;background:#d9d5fa;position:relative}
.pc-range em{position:absolute;background:var(--acc);height:12px;width:3px;top:-4px;transform:translateX(-50%)}
.pc-grid .pc-card{transition:border-color .15s,box-shadow .15s}
.pc-grid .pc-card:hover{border-color:#c5c3de;box-shadow:0 6px 20px #27254b0d}
.pc-card .pc-data small{font-size:12px}
.pc-card .pc-actions a:last-child{border-color:transparent;color:var(--mute)}
.pc-card .pc-actions a:last-child:hover{background:var(--card2)}
.pc-card .pc-actions .btn{min-height:40px}
.pc-controls .btn:not(.pri){background:transparent;border-color:transparent;color:var(--mute)}
.pc-title .pc-status:before{content:"";display:inline-block;background:currentColor;width:6px;height:6px;vertical-align:2px;border-radius:50%;margin-right:6px}
.pc-controls>*{min-width:0;max-width:100%}.pc-controls input[type=search]{flex:1}
.pc-controls .chk{font-size:13px;white-space:nowrap}
.pc-desc{font-size:13px;color:var(--mute);margin:14px 0}
.pc-info summary{color:var(--acc);cursor:pointer;font-weight:600;white-space:nowrap}
.pc-info[open]{background:var(--card);padding:14px;border:1px solid var(--line);border-radius:8px}
.pc-desc:has(details[open]){display:grid}
@media(max-width:760px){
 .pc-controls{display:grid;grid-template-columns:1fr auto auto;gap:8px}
 .pc-controls input[type=search]{width:100%;grid-column:span 2;font-size:16px}
 .pc-controls .btn{font-size:12px;padding:8px}
 .pc-controls .chk,.pc-desc{font-size:12px}
 .pc-desc{align-items:baseline}.pc-scope{display:none}
 .pc-photos{height:216px}
}
</style>"""


def page(rows, cfg, seller, brand, days, ready):
    body = '<div class="top"><div><h1>Pièces vendues</h1><p class="sub">Compare les prix affichés avant vente et prépare tes filtres d’achat.</p></div></div>'
    body += seller_tabs("pieces")
    if ready:
        rows = [r for r in rows if r["buy"]]
    if seller:
        scope = f'Pièces vendues par <a class="lk" href="/opportunities/seller?id={seller}">ce vendeur</a> et au moins un autre dressing.'
    elif brand:
        scope = "Recherche dans toutes les marques observées, y compris celles de tes filtres."
    else:
        scope = f"Une pièce par marque hors de tes filtres et des grandes enseignes. Médiane dès {eur(float(cfg.get('opportunite_prix_min',25)))}."
    shipping = float(cfg.get("niche_livraison_eur",0))
    return body + STYLE + f"""<form class="pc-controls" method="get" action="/opportunities/sellers">
      <input type="hidden" name="vue" value="pieces">
      {f'<input type="hidden" name="vendeur" value="{seller}">' if seller else ''}
      <input type="search" name="brand" value="{esc(brand)}" placeholder="Rechercher une marque" aria-label="Marque">
      <select aria-label="Période" name="jours">{''.join(f'<option value="{n}" {"selected" if days==n else ""}>{n} jours</option>' for n in (7,14,30))}</select>
      <label class="chk"><input type="checkbox" name="prix" value="1" {'checked' if ready else ''}> Avec simulation</label>
      <button class="btn pri">Appliquer</button><a class="btn" href="{url()}">Réinitialiser</a>
    </form><div class="pc-desc"><span><strong>{len(rows)} pièce{'s' if len(rows)!=1 else ''}</strong> · {days} jours <span class="{'pc-scope' if not seller else ''}"> · {scope}</span></span>
    <details class="pc-info"><summary>Comment lire les prix ?</summary>
    <p>Les montants sont les derniers prix affichés, les montants négociés restent inconnus. Le tracker ne voit qu’une partie du marché.
    Chaque annonce vendue compte une fois. Le nombre de ventes observées ne mesure pas la proportion d’annonces vendues.</p>
    <p>Simulation à partir de 5 ventes chez au moins 3 vendeurs, aucun au-dessus de la moitié des ventes.
    L’écart entre les deux quartiles doit rester inférieur ou égal à 60 % de la médiane.
    Le calcul part du quart inférieur, applique ton objectif de ×{float(cfg.get('niche_objectif_coef',2)):g} et tes réserves, puis déduit la protection estimée{f' et {eur(shipping,2)} de livraison' if shipping else ', hors livraison'}.
    Vérifie l’état, la taille et la demande avant d’acheter. Le filtre reste à valider.</p>
    <a class="lk" href="/opportunities/niches">Vérifier la rotation des niches →</a></details></div>
    <div class="pc-grid">{''.join(card(r) for r in rows) or '<p class="empty">Aucune pièce comparable pour cette sélection. Élargis la période ou retire un critère.</p>'}</div>"""
