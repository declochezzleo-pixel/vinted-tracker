"""Recouper les ventes d'un vendeur avec celles des autres dressings."""
from urllib.parse import urlencode

from ui_scan import esc, eur, head, seller_tabs, date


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
    return f"""<article class="card pc-card">
      <small>{r['sold']} ventes · {r['sellers']} vendeurs{own}</small>
      <h2>{esc(r['name'])}</h2>
      <div class="pc-data"><div><b>{eur(r["price"],2)}</b><small>Prix médian avant vente</small></div>
        <div><b>{cap}</b><small>{reason}</small></div></div>
      <p class="foot">{r['recent']} sur les 7 derniers jours · dernière vente détectée le {date(r['latest'])}</p>
      <details><summary>Vérifier les ventes et les vendeurs</summary>
      <p class="foot">Quart inférieur {eur(r['floor'],2)} · quart supérieur {eur(r['high'],2)}. Jusqu’à 6 ventes récentes.</p>
      {items}<p>{vendors}</p></details>
      <div class="pc-actions"><a class="btn pri" href="{esc(r['create'])}">{action}</a>
        <a class="btn" target="_blank" rel="noopener" href="{esc(r['vinted'])}">Vinted ↗</a></div>
    </article>"""


def page(rows, cfg, seller, brand, days, ready):
    body = head("Pièces vendues", "Compare les prix d’une même pièce chez plusieurs vendeurs avant de créer ton filtre.")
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
    return body + f"""<style>
      .pc-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(345px,100%),1fr));gap:14px;align-items:start}}
      .pc-grid .pc-card{{margin:0;min-width:0;overflow-wrap:anywhere}}
      .pc-card h2{{margin:5px 0 16px;font-size:19px}}
      .pc-card small{{display:block;color:var(--mute);line-height:1.55}}
      .pc-data{{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding:14px 0;border-block:1px solid var(--line)}}
      .pc-data b{{font-size:20px;letter-spacing:-.03em}}
      .pc-data div+div b,.pc-card details a{{color:var(--acc)}}
      .pc-card summary{{cursor:pointer;font-size:13px;font-weight:600}}
      .pc-sale{{display:flex;justify-content:space-between;gap:10px;padding:9px 0;border-bottom:1px solid var(--line);font-size:13px;text-decoration:none}}
      .pc-sale b{{white-space:nowrap;color:var(--ink)}}
      .pc-actions,.pc-controls{{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:16px}}
      .pc-controls>*{{max-width:100%;min-width:0}}.pc-controls input[type=search]{{flex:1 1 190px}}
      .pc-actions a:first-child{{flex:1}}
    </style>
    <section class="card"><form class="pc-controls" method="get" action="/opportunities/sellers">
      <input type="hidden" name="vue" value="pieces">
      {f'<input type="hidden" name="vendeur" value="{seller}">' if seller else ''}
      <input type="search" name="brand" value="{esc(brand)}" placeholder="Rechercher une marque" aria-label="Marque">
      <select aria-label="Période" name="jours">{''.join(f'<option value="{n}" {"selected" if days==n else ""}>{n} jours</option>' for n in (7,14,30))}</select>
      <label class="chk"><input type="checkbox" name="prix" value="1" {'checked' if ready else ''}> Avec simulation</label>
      <button class="btn pri">Appliquer</button><a class="btn" href="{url()}">Réinitialiser</a>
    </form><p class="foot">{len(rows)} résultat(s) sur {days} jours. {scope}</p>
    <details><summary>Comment lire les prix ?</summary>
    <p>Les montants sont les derniers prix affichés, les montants négociés restent inconnus. Le tracker ne voit qu’une partie du marché.
    Chaque annonce vendue compte une fois. Le nombre de ventes observées ne mesure pas la proportion d’annonces vendues.</p>
    <p>Simulation à partir de 5 ventes chez au moins 3 vendeurs, aucun au-dessus de la moitié des ventes.
    L’écart entre les deux quartiles doit rester inférieur ou égal à 60 % de la médiane.
    Le calcul part du quart inférieur, applique ton objectif de ×{float(cfg.get('niche_objectif_coef',2)):g} et tes réserves, puis déduit la protection estimée{f' et {eur(shipping,2)} de livraison' if shipping else ', hors livraison'}.
    Vérifie l’état, la taille et la demande avant d’acheter. Le filtre reste à valider.</p>
    <a class="lk" href="/opportunities/niches">Vérifier la rotation des niches →</a></details></section>
    <div class="pc-grid">{''.join(card(r) for r in rows) or '<p class="empty">Aucune pièce comparable pour cette sélection. Élargis la période ou retire un critère.</p>'}</div>"""
