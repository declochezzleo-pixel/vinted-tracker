"""Page Tableau de bord : carnet de revente (stock, ventes, virements, bilan, boost, sauvegardes) + sync Vinted."""
import datetime as dt
import html
import json
import unicodedata

import carnet as C
import orders as O
import pilotage as P


def esc(x):
    return html.escape(str(x)) if x is not None else ""


def eur(v, dec=0):
    if v is None:
        return "—"
    s = f"{v:,.{dec}f}".replace(",", " ").replace(".", ",")
    return f"{s} €"


MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
TABS = [("apercu", "Vue d’ensemble"), ("stock", "Mon stock"), ("ventes", "Mes ventes"), ("virements", "Virements"),
        ("bilan", "Bilan mensuel"), ("boost", "Calculateur de boost"), ("sauvegardes", "Sauvegardes")]
PERIODS = [("mois", "Ce mois-ci"), ("30j", "30 derniers jours"), ("mois_prec", "Mois précédent"), ("annee", "Cette année"),
           ("tout", "Depuis le début")]


def period_bounds(p, today=None):
    t = today or dt.date.today()
    if p == "30j":
        return (t - dt.timedelta(days=29)).isoformat(), t.isoformat()
    if p == "mois_prec":
        first = t.replace(day=1)
        last = first - dt.timedelta(days=1)
        return last.replace(day=1).isoformat(), last.isoformat()
    if p == "annee":
        return f"{t.year}-01-01", t.isoformat()
    if p == "tout":
        return None, None
    return t.replace(day=1).isoformat(), t.isoformat()


def dates(q,per):
    if per=="libre":
        a,b=C.day(q.get("de")), C.day(q.get("au"))
        if a and b and a<=b:
            return a,b
    return period_bounds(per)


def range_picker(q,tab):
    a,b=dates(q,q.get("periode","mois"))
    return f"""<details class="work-fold" {'open' if q.get("periode")=="libre" else ''}><summary>Dates personnalisées</summary>
      <form class="work-tools" method="get"><input type="hidden" name="tab" value="{tab}"><input type="hidden" name="periode" value="libre">
      <label>Du <input type="date" name="de" value="{a or ''}" required></label>
      <label>Au <input type="date" name="au" value="{b or ''}" required></label>
      <button class="btn">Appliquer</button></form></details>"""


def comparison(con,s,a,b):
    if not a or not b:
        return ""
    start,end=dt.date.fromisoformat(a),dt.date.fromisoformat(b)
    if start.toordinal()<=1+(end-start).days:
        return ""
    prev_end=start-dt.timedelta(days=1)
    prev_start=prev_end-(end-start)
    prev=C.summary(con,start=prev_start.isoformat(),end=prev_end.isoformat())
    if not prev["n_ventes"]:
        return ""
    diff="Coûts incomplets" if s["inconnus"] or prev["inconnus"] else "Écart de bénéfice · "+eur(s["benefice"]-prev["benefice"],2)
    return f'<p class="hint">{diff} par rapport au {prev_start:%d/%m/%y} – {prev_end:%d/%m/%y}.</p>'


def mlabel(m):
    y, mm = m.split("-")
    return f"{MOIS[int(mm) - 1]} {y[2:]}"


def _kpis(s):
    cls = "pos" if s["benefice"] >= 0 else "neg"
    known = s["n_ventes"] - s["inconnus"]
    label = "Bénéfice partiel" if s["inconnus"] else "Bénéfice"
    amount = eur(s["benefice"], 2) if known or not s["inconnus"] else "—"
    if not known and s["inconnus"]:
        cls = ""
        label = "Bénéfice à calculer"
    return f"""<div class="kpis">
      <div class="kpi hl"><span>Chiffre d’affaires</span><b>{eur(s['ca'])}</b><small>{s['n_ventes']} vente(s)</small></div>
      <div class="kpi"><span>{label}</span><b class="{cls}">{amount}</b>
        <small>{known} sur {s['n_ventes']} ventes prises en compte</small></div>
      <div class="kpi"><span>Achats</span><b>{eur(s['achats'])}</b><small>{s['n_achats']} article(s) entrés</small></div>
      <div class="kpi"><span>Boosts + frais</span><b>{eur(s['boosts'] + s['frais'])}</b><small>boosts {eur(s['boosts'])} · frais {eur(s['frais'])}</small></div>
      <div class="kpi"><span>Stock</span><b>{s['stock']}</b><small>valeur d’achat {eur(s['stock_valeur'])}</small></div>
    </div>"""


def _chart(items):
    # Reuse the current snapshot instead of reading the entire ledger for every month.
    months = {}
    for item in items:
        if item["status"] != "vendu" or not item["sold_at"]:
            continue
        key = C.month_of(item["sold_at"])
        sales, profit, missing = months.get(key, (0, None, False))
        value = C.profit(item)
        if value is not None:
            profit = (profit or 0) + round(value * 100)
        months[key] = (sales + round((item["sale_price"] or 0) * 100), profit, missing or value is None)
    if not months:
        return "<p class='h2s'>Pas encore de ventes datées.</p>"
    rows = [months[m] for m in sorted(months)[-12:]]
    high = max(max(sales, profit or 0) for sales, profit, _ in rows)
    low = min(min(0, profit or 0) for _, profit, _ in rows)
    scale = 100 / max(1, high - low)
    zero = -low * scale
    bars = []
    for month, (sales, profit, missing) in zip(sorted(months)[-12:], rows):
        label = "Bénéfice partiel" if missing else "Bénéfice"
        result = "à calculer" if profit is None else eur(profit / 100, 2)
        title = f"{mlabel(month)} · Ventes {eur(sales / 100, 2)} · {label} {result}"
        color = "loss" if (profit or 0) < 0 else "a"
        bottom = zero + min(0, profit or 0) * scale
        bars.append(f"""<div class="dbm" role="img" aria-label="{esc(title)}" title="{esc(title)}">
          <div class="dbb" style="--zero:{zero:.3f}%">
            <i class="v" style="bottom:var(--zero);height:{sales * scale:.3f}%"></i>
            <i class="{color}" style="bottom:{bottom:.3f}%;height:{abs(profit or 0) * scale:.3f}%"></i>
          </div><em>{esc(mlabel(month))}</em></div>""")
    loss = '<span class="lg dl">Perte</span>' if low < 0 else ""
    return f"""<div class="dbchart">{''.join(bars)}</div>
      <div class="op-legend"><span class="lg dv">Ventes</span><span class="lg da">Bénéfice à coût connu</span>{loss}</div>"""


def _item_row(i, today=None):
    age = _stock_age(i, today) if today else None
    badge = ""
    if age is not None:
        cls = "stock-old" if age >= 30 else "mute"
        label = "À publier" if i["status"]=="a_publier" else P.age_label(age)
        badge = f'<small class="{cls}">{age} j en stock · {label or "Récent"}</small>'
    if i.get("forecast"):
        forecast=i["forecast"]
        gap = (" · écart "+P.money(round(i["sale_price"]*100)-forecast)) if i["status"]=="vendu" and i["sale_price"] is not None else ""
        badge+=f'<small>Estimation initiale {P.money(forecast)}{gap}</small>'
    p = C.profit(i)
    pcls = "" if p is None else ("pos" if p >= 0 else "neg")
    st = {"a_publier": "", "en_ligne": "observation", "vendu": "collecte"}[i["status"]]
    buy = "inconnu" if i["buy_unknown"] else eur(i["buy_price"], 2)
    data = esc(json.dumps({k: i.get(k) for k in C.FIELDS}, ensure_ascii=False))
    src = (" <span class='osrc signal' title='Repris de ton compte Vinted'>Vinted</span>"
           if (i.get("vinted_sale_id") or i.get("vinted_buy_id")) else "")
    return f"""<tr><td><b>{esc(i['name'])}</b>{src}{badge}<small class="mute">{esc(i['note'] or '')}</small></td>
      <td><span class="osrc {st}">{esc(C.STATUSES[i['status']])}</span></td>
      <td class="n">{buy}</td><td class="n">{eur(i['sale_price'], 2)}</td><td class="n">{eur(C.boost_cost(i), 2)}</td>
      <td class="n {pcls}">{'—' if p is None else eur(p, 2)}</td>
      <td class="n mute">{esc(i['sold_at'] or i['added_at'])}</td>
      <td class="n"><button class="btn sm" type="button" data-edit="{data}">Modifier</button></td></tr>"""


def _items_table(its, empty, today=None):
    if not its:
        return f"<div class='empty'>{empty}</div>"
    return f"""<div class="table-scroll"><table class="ctab"><thead><tr><th>Article</th><th>Statut</th><th class="n">Achat</th>
      <th class="n">Vente</th><th class="n">Boost</th><th class="n">Bénéfice</th><th class="n">Date</th><th></th></tr></thead>
      <tbody>{''.join(_item_row(i, today) for i in its)}</tbody></table></div>"""


def _item_dialog():
    return """<dialog class="dlg" id="itemdlg"><form method="post" action="/carnet/item" class="form" id="itemform">
  <button class="x" type="button" onclick="this.closest('dialog').close()">×</button>
  <h2 id="itemtitle">Nouvel article</h2>
  <input type="hidden" name="id"><input type="hidden" name="forecast">
  <label>Nom de l’article</label><input name="name" required maxlength="200">
  <div class="prices"><div><label>Prix d’achat (€)</label><input name="buy_price" inputmode="decimal"></div>
  <div><label>Prix de vente (€) <em>vide si encore en stock</em></label><input name="sale_price" inputmode="decimal"></div></div>
  <label class="pick" style="margin-bottom:12px"><input type="checkbox" name="buy_unknown" value="1"> Prix d’achat inconnu</label>
  <div class="prices"><div><label>Statut</label><select name="status"><option value="a_publier">À publier</option>
  <option value="en_ligne">En ligne</option><option value="vendu">Vendu</option></select></div>
  <div><label>Frais (€)</label><input name="fees" inputmode="decimal" placeholder="0"></div></div>
  <div class="prices"><div><label>Date d’entrée</label><input type="date" name="added_at"></div>
  <div><label>Date de vente</label><input type="date" name="sold_at"></div></div>
  <div class="prices"><div><label>Boost international 7 jours</label><select name="boost_mode">
  <option value="estime">Coût estimé</option><option value="reel">Total réellement payé</option><option value="aucun">Aucun boost</option></select></div>
  <div><label>Total payé (€) <em>après −10 %</em></label><input name="boost_paid" inputmode="decimal"></div></div>
  <div class="prices"><label>Marque<input name="brand" maxlength="80"></label><label>Catégorie<input name="category" maxlength="80"></label></div>
  <details class="work-fold"><summary>Simuler un boost sans enregistrer une vente</summary>
  <label>Prix envisagé (€)<input type="number" step="0.01" min="0" id="boost-test"></label>
  <p id="boost-result" aria-live="polite"></p><small>Estimation internationale sur 7 jours · barème du 26/10/2026.</small></details>
  <label>Note</label><input name="note" maxlength="500">
  <div class="formact"><button class="btn pri" type="submit">Enregistrer l’article</button>
  <button class="btn dan" type="submit" formaction="/carnet/item/delete" id="itemdel" hidden formnovalidate
   onclick="return confirm('Supprimer cet article ?')">Supprimer</button></div></form></dialog>"""


def _priorities(items, summary, period):
    if not items:
        return """<div class="card"><h2>Commence ton carnet de revente</h2>
          <p>Utilise « Synchroniser Vinted » pour importer tes commandes ou « Ajouter un article » pour saisir ton premier achat.</p>
          <p class="hint">Renseigne le prix d’achat de chaque article vendu pour connaître ton bénéfice après frais et boosts.</p></div>"""
    today = dt.date.today()
    pending = sum(i["status"] == "a_publier" for i in items)
    old = sum((_stock_age(i, today) or 0) >= 30 for i in items)
    actions = []
    missing = summary["inconnus"]
    if missing:
        excluded = eur(summary["ca"] - summary["ca_connu"], 2)
        actions.append((f"ventes&amp;periode={period}&amp;vue=incompletes&amp;tri=montant",
                        "Compléter les ventes", f"{missing} sur la période choisie · {excluded} de CA hors calcul du bénéfice"))
    if pending:
        actions.append(("stock&amp;statut=a_publier", "Préparer les annonces", f"À publier actuellement · {pending}"))
    if old:
        actions.append(("stock&amp;vue=ancien&amp;tri=achat", "Revoir les prix", f"En stock depuis 30 jours ou plus · {old}"))
    if not actions:
        return ""
    links = "".join(f'<a href="/dashboard?tab={url}"><strong>{title}</strong><span>{detail}</span></a>'
                    for url, title, detail in actions)
    return f'<section class="card"><h2>À traiter</h2><div class="db-actions">{links}</div></section>'


def _performance(items, start, end, today=None):
    import calendar
    today = today or dt.date.today()
    sales = [i for i in items if i["status"] == "vendu" and i["sold_at"] and
             (not start or i["sold_at"] >= start) and (not end or i["sold_at"] <= end)]
    known = [i for i in sales if C.profit(i) is not None]
    durations = []
    for i in sales:
        # Imported sales have the sale date as placeholder until the seller enters the purchase date.
        if i.get("vinted_sale_id") and not i.get("vinted_buy_id") and i["sold_at"] == i["added_at"]:
            continue
        try:
            days = (dt.date.fromisoformat(i["sold_at"]) - dt.date.fromisoformat(i["added_at"])).days
            if days >= 0:
                durations.append(days)
        except (ValueError, TypeError):
            pass
    def cost(i):
        return i["buy_price"] + i["fees"] + C.boost_cost(i)
    def roi(group):
        paid = sum(map(cost, group))
        return f"{sum(map(C.profit, group))/paid:.1%}".replace(".", ",") if paid else "—"
    delay = f"{sum(durations)/len(durations):.1f} j".replace(".", ",") if durations else "—"
    month = [C.profit(i) for i in items if i["status"] == "vendu" and
             today.replace(day=1).isoformat() <= (i["sold_at"] or "") <= today.isoformat()]
    complete = [p for p in month if p is not None]
    total = round(sum(complete), 2)
    projection = "—"
    if today.day >= 7 and len(complete) >= 3 and len(complete) == len(month):
        projection = eur(total * calendar.monthrange(today.year, today.month)[1] / today.day)
    groups = []
    personal = ""
    for field, title in (("brand", "Marques"), ("category", "Catégories")):
        buckets = {}
        for item in known:
            name = (item.get(field) or "").strip() or "Non renseigné"
            buckets.setdefault(name.casefold(), []).append(item)
        rows = ""
        for name, group in sorted(buckets.items(), key=lambda b: -sum(map(C.profit,b[1]))):
            label = group[0].get(field) or "Non renseigné"
            if field == "brand" and group[0].get(field) and len(group) >= 3 and not personal:
                gain = sum(map(C.profit, group))
                positive = sum(C.profit(i) > 0 for i in group)
                if gain > 0 and positive * 3 >= 2 * len(group):
                    from urllib.parse import quote
                    personal = (f'<p><b>{esc(label)}</b> · {eur(gain,2)} de bénéfice sur la période, '
                                f'{positive} ventes bénéficiaires sur {len(group)} à coût connu. '
                                f'<a class="lk" href="/opportunities/niches?marque={quote(label,safe="")}">Rechercher cette marque</a></p>')
            rows += f'<tr><td>{esc(label)}</td><td>{len(group)}</td><td>{eur(sum(map(C.profit,group)),2)}</td><td>{roi(group)}</td></tr>'
        if rows:
            groups.append(f'<details><summary>{title} · {len(buckets)}</summary><div class="table-scroll"><table><thead><tr><th>{title}</th><th>Ventes</th><th>Bénéfice</th><th>Rendement</th></tr></thead><tbody>{rows}</tbody></table></div></details>')
    old = [i for i in items if (_stock_age(i,today) or 0) >= 30 and not _missing_cost(i)]
    advice = ""
    if old:
        lead = max(old, key=lambda i:i["buy_price"])
        locked = eur(sum(i["buy_price"] for i in old),2)
        advice = f'<p><a class="lk" href="/dashboard?tab=stock&amp;vue=ancien&amp;tri=achat">{locked} en stock depuis au moins 30 jours</a> · Vérifie en priorité {esc(lead["name"])} ({eur(lead["buy_price"],2)}).</p>'
    actual = eur(total, 2) if complete or not month else "—"
    return f"""<div class="card"><h2>Mon objectif · {esc(mlabel(today.isoformat()[:7]))}</h2>
      <div class="dbmini"><div><b>{actual}</b><span>Bénéfice connu · {len(complete)}/{len(month)} ventes</span></div>
      <div><b>{projection}</b><span>Projection à rythme constant</span></div></div>
      <p class="hint">Projection dès 7 jours et 3 ventes, si tous les coûts du mois sont renseignés.</p>
      <div class="stock-tools"><label for="vt-goal">Objectif mensuel (€)</label><input id="vt-goal" type="number" min="1" step="1" placeholder="Montant" data-total="{total}" data-known="{int(bool(complete) or not month)}">
      <progress id="vt-progress" max="100" value="0" style="accent-color:var(--acc)" hidden></progress><span id="vt-result" role="status"></span></div>
      {advice}<h2>Rentabilité de la période sélectionnée</h2>
      {personal}<p>Rendement sur coûts connus · <b>{roi(known)}</b> ({len(known)} ventes) · Détention moyenne · <b>{delay}</b> ({len(durations)} dates exploitables)</p>
      <p class="hint">Bénéfice rapporté aux achats, frais et boosts des ventes renseignées. Les boosts peuvent être estimés. Les ventes importées sans date d’entrée distincte sont exclues de la durée moyenne.</p>{''.join(groups)}</div>"""


def tab_apercu(con, q):
    per = q.get("periode", "mois")
    if per not in dict(PERIODS) and per!="libre":
        per = "mois"
    start, end = dates(q,per)
    s = C.summary(con, start=start, end=end)
    sel = "".join(f"<option value='{k}' {'selected' if k == per else ''}>{v}</option>" for k, v in PERIODS)
    if per=="libre":
        sel+=f'<option value="libre" selected>{start} au {end}</option><option disabled>────────</option>'
    items = C.items(con)
    o = O.stats(con)
    return f"""<form class="ftools" method="get"><input type="hidden" name="tab" value="apercu">
      <select name="periode" onchange="this.form.submit()" aria-label="Période">{sel}</select></form>
    {range_picker(q,"apercu")}{_kpis(s)}{comparison(con,s,start,end)}
    {_priorities(items, s, per if per!="libre" else "libre&amp;de="+start+"&amp;au="+end)}
    {_performance(items,start,end)}
    <div class="two">
      <div class="card"><h2>Ventes et bénéfice par mois</h2><p class="h2s">Le bénéfice déduit les achats, les frais et les boosts. Les ventes sans prix d’achat sont exclues de ce calcul.</p>{_chart(items)}</div>
      <div class="card"><h2>Sur Vinted en ce moment</h2><p class="h2s">D’après la dernière synchronisation.</p>
        <div class="dbmini"><div><b>{o['en_cours']['ventes']}</b><span>vente(s) en cours</span></div>
        <div><b>{o['en_cours']['achats']}</b><span>achat(s) en cours</span></div>
        <div><b>{s['attente']}</b><span>virement(s) en attente</span></div>
        <div><b>{eur(s['virements'])}</b><span>virés sur la période</span></div></div></div>
    </div>
    <details class="card" {'open' if q.get("mois") or q.get("tab")=="bilan" else ""}><summary>Bilan mensuel et répartition du chiffre d’affaires</summary>{tab_bilan(con,q)}</details>
    <div class="card"><h2>Derniers articles</h2>{_items_table(items[:5], 'Aucun article. Ajoute-en un ou synchronise Vinted.')}
      <p class="foot"><a class="lk" href="/dashboard?tab=stock">Tout le stock</a> · <a class="lk" href="/dashboard?tab=ventes">Toutes les ventes</a></p></div>"""


def _stock_age(item, today):
    if item["status"] == "vendu":
        return None
    try:
        days = (today - dt.date.fromisoformat(item["added_at"])).days
    except (ValueError, TypeError):
        return None
    return days if days >= 0 else None


def _stock_text(value):
    return "".join(c for c in unicodedata.normalize("NFD", value.casefold()) if not unicodedata.combining(c))


def _missing_cost(item):
    return item["buy_unknown"] or item["buy_price"] is None


def tab_stock(con, q):
    today = dt.date.today()
    statuses = {"tout": "Tout le stock", **C.STATUSES}
    status = q.get("statut", "tout")
    if status not in statuses:
        status = "tout"
    sold = status == "vendu"
    search = q.get("q", "").strip()
    terms = _stock_text(search).split()
    rows = []
    for item in C.items(con):
        if status == "tout" and item["status"] == "vendu":
            continue
        if status != "tout" and item["status"] != status:
            continue
        haystack = _stock_text(" ".join(item.get(k) or "" for k in ("name","note","brand","category")))
        if all(word in haystack for word in terms):
            rows.append(item)

    def cost(items):
        known = [i["buy_price"] for i in items if not _missing_cost(i)]
        return eur(sum(known), 2) if known or not items else "—"

    old = [i for i in rows if (_stock_age(i, today) or 0) >= 30]
    missing = [i for i in rows if _missing_cost(i)]
    groups = {"tous": (rows, "Achats connus" if sold else "Capital en stock", cost(rows))}
    if not sold:
        groups["ancien"] = (old, "En stock depuis 30 j ou plus", cost(old))
    groups["inconnu"] = (missing, "Prix d’achat à compléter", str(len(missing)))
    view = q.get("vue", "tous")
    if view not in groups:
        view = "tous"
    selected = groups[view][0]
    sorts = {"recent": "Plus récents", "ancien": "Plus anciens", "achat": "Prix d’achat décroissant", "nom": "Nom A → Z"}
    order = q.get("tri", "recent")
    if order == "ancien":
        selected.sort(key=lambda i: i["sold_at"] if sold and i["sold_at"] else i["added_at"])
    elif order == "achat":
        selected.sort(key=lambda i: -1 if _missing_cost(i) else i["buy_price"], reverse=True)
    elif order == "nom":
        selected.sort(key=lambda i: _stock_text(i["name"]))

    options = "".join(f'<option value="{k}" {"selected" if k == order else ""}>{v}</option>' for k, v in sorts.items())
    chips = "".join(f'<button class="chipf {"on" if k == status else ""}" type="submit" name="statut" '
                    f'value="{k}" aria-pressed="{str(k == status).lower()}">{v}</button>' for k, v in statuses.items())
    cards = "".join(f'<button type="submit" name="vue" value="{k}" aria-pressed="{str(k == view).lower()}">'
                    f'<span>{label}</span><strong>{value}</strong>'
                    f'<span>{len(items)} article{"s" if len(items) != 1 else ""}</span></button>'
                    for k, (items, label, value) in groups.items())
    # Each submitter replaces one filter. Keep the others without duplicate query parameters.
    fields = f'<input type="hidden" name="tab" value="stock">'
    current = f'<input type="hidden" name="statut" value="{status}">'
    active = f'<input type="hidden" name="vue" value="{view}">'
    query = f'<input type="hidden" name="q" value="{esc(search)}"><input type="hidden" name="tri" value="{esc(order)}">'
    table = _items_table(selected, "Aucun article pour cette sélection.", today)
    return f"""<form class="stock-tools" method="get">{fields}{current}{active}
      <input type="search" name="q" value="{esc(search)}" aria-label="Article ou note" placeholder="Rechercher un article ou une note…">
      <select name="tri" aria-label="Tri" onchange="this.form.submit()">{options}</select>
      <button class="btn" type="submit">Rechercher</button><a class="mute" href="/dashboard?tab=stock">Réinitialiser</a></form>
      <form class="stock-tools" method="get">{fields}{query}{active}{chips}</form>
      <form class="stock-cards" method="get">{fields}{query}{current}{cards}</form>
      <p class="hint">Montants calculés sur les prix d’achat connus, hors frais et boosts. L’ancienneté part de la date d’entrée au carnet.</p>
      {table}"""


def tab_ventes(con, q):
    per = q.get("periode", "tout")
    start, end = dates(q,per)
    its = [i for i in C.items(con) if i["status"] == "vendu" and (not start or (i["sold_at"] or "") >= start)
           and (not end or (i["sold_at"] or "") <= end)]
    order = q.get("tri", "recent")
    keys = {"recent": lambda i: i["sold_at"] or "", "ancien": lambda i: i["sold_at"] or "",
            "montant": lambda i: i["sale_price"] or 0, "benefice": lambda i: C.profit(i) if C.profit(i) is not None else -1e9,
            "nom": lambda i: i["name"].lower()}
    its.sort(key=keys.get(order, keys["recent"]), reverse=order in ("recent", "montant", "benefice"))
    sel = "".join(f"<option value='{k}' {'selected' if k == per else ''}>{v}</option>" for k, v in PERIODS)
    if per=="libre":
        sel+=f'<option value="libre" selected>{start} au {end}</option><option disabled>────────</option>'
    tri = "".join(f"<option value='{k}' {'selected' if k == order else ''}>{v}</option>" for k, v in
                  (("recent", "Plus récentes"), ("ancien", "Plus anciennes"), ("montant", "Montant"), ("benefice", "Bénéfice"),
                   ("nom", "Nom A → Z")))
    incomplete = q.get("vue") == "incompletes"
    missing = [i for i in its if C.profit(i) is None]
    if incomplete:
        its = missing
    hint = ""
    if incomplete:
        hint = "<p class='hint'>Les indicateurs couvrent toute la période. La liste affiche uniquement les ventes à compléter.</p>"
    if missing:
        hint += "<p class='hint'>Clique sur « Modifier » pour renseigner le prix d’achat ou de vente manquant.</p>"
    empty = "Toutes les ventes de cette période sont complètes." if incomplete else "Aucune vente sur cette période."
    return f"""<form class="ftools" method="get"><input type="hidden" name="tab" value="ventes">
      <select name="periode" onchange="this.form.submit()" aria-label="Période">{sel}</select>
      {f'<input type="hidden" name="de" value="{start}"><input type="hidden" name="au" value="{end}">' if per=="libre" else ''}
      <select name="tri" onchange="this.form.submit()" aria-label="Tri">{tri}</select>
      <select name="vue" onchange="this.form.submit()" aria-label="Ventes à afficher">
        <option value="toutes">Toutes les ventes</option>
        <option value="incompletes" {'selected' if incomplete else ''}>À compléter ({len(missing)})</option>
      </select></form>
      {range_picker(q,"ventes")}{_kpis(C.summary(con, start=start, end=end))}{hint}{_items_table(its, empty)}"""


def tab_virements(con, q):
    trs = C.transfers(con)
    rows = "".join(f"""<tr><td>{esc(t['date'])}</td><td class="n">{eur(t['amount'], 2)}</td><td>{esc(t['note'] or '')}</td>
      <td>{('<span class="osrc collecte">Reçu le ' + esc(t['received_at']) + '</span>') if t['received_at'] else '<span class="osrc observation">En attente</span>'}</td>
      <td class="n"><form method="post" action="/carnet/transfer/received" class="inl"><input type="hidden" name="id" value="{esc(t['id'])}">
      <input type="date" name="received_at" value="{esc(t['received_at'] or C.today())}" aria-label="Date de réception">
      <button class="btn sm" type="submit">{'Corriger' if t['received_at'] else 'Reçu'}</button></form>
      <form method="post" action="/carnet/transfer/delete" class="inl" onsubmit="return confirm('Supprimer ce virement ?')">
      <input type="hidden" name="id" value="{esc(t['id'])}"><button class="btn sm dan" type="submit" aria-label="Supprimer">×</button></form></td></tr>"""
                   for t in trs)
    table = (f"""<div class="table-scroll"><table class="ctab"><thead><tr><th>Date</th><th class="n">Montant</th><th>Note</th>
      <th>Réception</th><th></th></tr></thead><tbody>{rows}</tbody></table></div>""" if trs else
             "<div class='empty'>Aucun virement enregistré.</div>")
    check=P.reconcile(con)
    signals=[]
    if check["duplicates"]:
        signals.append(f'{check["duplicates"]} doublon(s) possible(s) à vérifier')
    if check["invalid"]:
        signals.append("Date reçue antérieure à la demande")
    return f"""<p class="work-flags">En attente · {P.money(check['waiting'])} &nbsp; / &nbsp; Reçus · {P.money(check['received'])}
        {' · '.join(signals)}</p><div class="card"><h2>Virement vers ton compte</h2><p class="h2s">Suivi à part : un virement n’est pas une nouvelle vente.</p>
      <form method="post" action="/carnet/transfer" class="form inlform"><div><label>Date</label><input type="date" name="date" value="{C.today()}"></div>
      <div><label>Montant (€)</label><input name="amount" inputmode="decimal" required></div>
      <div><label>Note</label><input name="note"></div><button class="btn pri" type="submit">Ajouter</button></form></div>{table}"""


def tab_bilan(con, q):
    its = C.items(con)
    ms = sorted({C.month_of(i["sold_at"]) for i in its if i["sold_at"]} | {C.month_of(i["added_at"]) for i in its}
                | {C.today()[:7]}, reverse=True)
    m = q.get("mois") if q.get("mois") in ms else ms[0]
    s = C.summary(con, month=m)
    sel = "".join(f"<option value='{k}' {'selected' if k == m else ''}>{esc(mlabel(k))}</option>" for k in ms)
    ca = s["ca_connu"] or 0
    known_sold = [i for i in its if i["status"] == "vendu" and (i["sold_at"] or "").startswith(m) and C.profit(i) is not None]
    achat = sum(i["buy_price"] for i in known_sold)
    boosts = sum(C.boost_cost(i) for i in known_sold)
    frais = sum(i["fees"] or 0 for i in known_sold)
    parts = [("Prix d’achat", achat), ("Boosts", boosts), ("Frais", frais), ("Bénéfice", s["benefice"])]
    tot = sum(max(v, 0) for _, v in parts) or 1
    rep = ("".join(f"<div class='rp'><span>{lab}</span><i><b style='width:{max(v, 0) / tot * 100:.0f}%'></b></i><em>{eur(v)}</em></div>"
                   for lab, v in parts) if ca else "<p class='h2s'>Pas de vente à coût connu ce mois-ci.</p>")
    return f"""<form class="ftools" method="get"><input type="hidden" name="tab" value="apercu">
      <select name="mois" onchange="this.form.submit()" aria-label="Mois">{sel}</select></form>{_kpis(s)}
    <div class="two"><div class="card"><h2>Évolution</h2>{_chart(its)}</div>
      <div class="card"><h2>Où va ton chiffre d’affaires ?</h2><p class="h2s">Ventes à coût connu du mois.</p>{rep}</div></div>
    <div class="card"><h2>Repères</h2><ul class="steps">
      <li><b>Bénéfice</b> = ventes à coût connu − prix d’achat − frais − boosts internationaux 7 jours. Les articles au prix d’achat
      inconnu sont exclus ; coche « Prix d’achat inconnu » pour les anciens articles entrés à 0 €.</li>
      <li><b>Boosts</b> : un pass par article vendu ou en ligne, −10 % déjà appliqué. Sans prix connu, base provisoire de 55 €.</li>
      <li>Achats datés par leur date d’entrée, ventes par leur date de vente. Marges avant impôts et cotisations.
      Les virements sont suivis à part.</li></ul></div>"""


def tab_boost(con, q):
    pts = "".join(f"<tr><td class='n'>{eur(p)}</td><td class='n'>{eur(c, 2)}</td></tr>" for p, c in C.BOOST_POINTS)
    quick = "".join(f"<button class='chipf' type='button' data-p='{p}'>{p} €</button>" for p in (30, 55, 100, 155))
    return f"""<div class="two"><div class="card"><h2>Calculateur de boost</h2>
      <p class="h2s">Boost international 7 jours, réduction de 10 % déjà incluse.</p>
      <div class="form"><label for="bprice">Prix de l’article (€)</label><input id="bprice" inputmode="decimal" placeholder="ex. 55"></div>
      <div class="chips">{quick}</div>
      <div class="dbmini"><div><b id="bcost">—</b><span>coût estimé du boost</span></div><div><b id="bshare">—</b><span>part du prix de l’article</span></div></div></div>
      <div class="card"><h2>Barème de référence</h2><p class="h2s">Relevé le 26 octobre 2026. Entre deux points : interpolation.
      Sous 15 € : 1,89 €. Au-delà de 155 € : prolongé.</p><table><thead><tr><th class="n">Prix</th><th class="n">Boost</th></tr></thead>
      <tbody>{pts}</tbody></table></div></div>
<script>(()=>{{const P={json.dumps(C.BOOST_POINTS)};
const est=p=>{{if(p<=P[0][0])return P[0][1];for(let i=1;i<P.length;i++){{if(p<=P[i][0]){{const[a,b]=P[i-1],[c,d]=P[i];return b+(d-b)*(p-a)/(c-a);}}}}
 const[a,b]=P[P.length-2],[c,d]=P[P.length-1];return d+(d-b)/(c-a)*(p-c);}};
const f=v=>v.toFixed(2).replace('.',',')+' €',i=document.getElementById('bprice'),bc=document.getElementById('bcost'),bs=document.getElementById('bshare');
const run=()=>{{const p=parseFloat((i.value||'').replace(',','.'));if(!(p>0)){{bc.textContent=bs.textContent='—';return;}}
 const c=est(p);bc.textContent=f(c);bs.textContent=(c/p*100).toFixed(1).replace('.',',')+' %';}};
i.oninput=run;document.querySelectorAll('[data-p]').forEach(b=>b.onclick=()=>{{i.value=b.dataset.p;run();}});}})();</script>"""


def tab_sauvegardes(con, q):
    n = len(C.items(con))
    return f"""<div class="two"><div class="card"><h2>Exporter</h2><p class="h2s">{n} article(s). Tes données restent sur ton Mac (tracker.db).</p>
      <div class="formact"><a class="btn pri" href="/carnet/export.json">Sauvegarde JSON</a>
      <a class="btn" href="/carnet/export.csv">Export CSV (Excel, Google Sheets)</a></div></div>
      <div class="card"><h2>Importer</h2><p class="h2s">Une sauvegarde JSON de ce carnet ou de ton « Studio Revente », ou un CSV.
      Les articles sont <b>ajoutés</b> : rien n’est supprimé.</p>
      <input type="file" id="impfile" accept=".json,.csv,application/json,text/csv"><p class="h2s" id="impmsg"></p></div></div>
<script>document.getElementById('impfile').onchange=async e=>{{const f=e.target.files[0];if(!f)return;const m=document.getElementById('impmsg');
m.textContent='Import…';const r=await fetch('/api/carnet/import?name='+encodeURIComponent(f.name),{{method:'POST',body:await f.text()}});
const j=await r.json();m.textContent=r.ok?(j.items+' article(s) et '+j.transfers+' virement(s) importés.'):('Erreur : '+j.error);}};</script>"""


def page_dashboard(con, cfg, q=None):
    q = q or {}
    C.ensure(con)
    tab = q.get("tab", "apercu")
    if tab not in dict(TABS):
        tab = "apercu"
    info = O.sync_info(con)
    last = esc(str(info["last_ok"] or "")[:16].replace("T", " à ")) if info["last_ok"] else "jamais"
    running = O.STATE["running"]
    nav = "".join(f"<a href='/dashboard?tab={k}' class='{'on' if k == tab else ''}'>{v}</a>" for k, v in TABS[:4])
    if tab=="bilan":
        tab="apercu"
    body = {"apercu": tab_apercu, "stock": tab_stock, "ventes": tab_ventes, "virements": tab_virements, "bilan": tab_bilan,
            "boost": tab_boost, "sauvegardes": tab_sauvegardes}[tab](con, q)
    msg = esc(O.STATE["message"] or info["message"] or
              "La synchronisation ouvre « Mes commandes » dans la fenêtre Chrome du tracker et la parcourt doucement. "
              "Tes ventes et achats Vinted arrivent dans le carnet : il ne te reste qu’à compléter les prix d’achat.")
    return f"""<div class="top"><div><h1>Mon activité</h1>
      <p class="sub">Ton carnet de revente. Synchronisation Vinted : {last}.</p></div>
      <div class="tactions"><button class="btn" id="dbsync" {'disabled' if running else ''}>{'Synchronisation…' if running else 'Synchroniser Vinted'}</button>
      <button class="btn pri" type="button" id="additem">+ Ajouter un article</button></div></div>
    <details class="work-fold"><summary>État de la synchronisation</summary><p class="hint" id="dbmsg">{msg}</p></details>
    <nav class="dtabs">{nav}</nav>
    {body}
    {_item_dialog()}
<script>
(()=>{{const d=document.getElementById('itemdlg'),f=document.getElementById('itemform');
const bp=document.getElementById('boost-test'),br=document.getElementById('boost-result'),points={json.dumps(C.BOOST_POINTS)};
function previewBoost(){{
 let price=bp.valueAsNumber;
 if(!(price>0)){{br.textContent='';return;}}
 let i=1;while(i<points.length-1&&price>points[i][0])i++;
 const [a,b]=points[i-1],[x,y]=points[i],fee=price<=a?b:b+(price-a)*(y-b)/(x-a);
 const amount=v=>v.toLocaleString('fr-FR',{{style:'currency',currency:'EUR'}});
 const buy=Number(f.elements.buy_price.value.replace(',','.')),charges=Number(f.elements.fees.value.replace(',','.'));
 br.textContent='Coût estimé '+amount(fee);
 if(f.elements.buy_price.value&&!f.elements.buy_unknown.checked&&Number.isFinite(buy+charges))br.textContent+=' · marge avant '+amount(price-buy-charges)+' · après '+amount(price-buy-charges-fee);
}}
f.addEventListener('input',previewBoost);
const open=data=>{{f.reset();br.textContent='';f.elements.id.value='';document.getElementById('itemtitle').textContent=data?'Modifier l’article':'Nouvel article';
 document.getElementById('itemdel').hidden=!data;
 if(data)for(const[k,v]of Object.entries(data)){{const el=f.elements[k];if(!el||v===null)continue;
  if(el.type==='checkbox')el.checked=!!v;else el.value=v;}}
 d.showModal();}};
document.getElementById('additem').onclick=()=>open(null);
const goal=document.getElementById('vt-goal');
if(goal){{
 const bar=document.getElementById('vt-progress'),label=document.getElementById('vt-result');
 try{{goal.value=localStorage.getItem('vt-month-goal')||''}}catch{{}}
 goal.oninput=()=>{{
  const v=goal.valueAsNumber,percent=100*Number(goal.dataset.total)/v;
  bar.hidden=!(v>0&&goal.dataset.known==='1');
  if(!bar.hidden)bar.value=Math.max(0,Math.min(100,percent));
  label.textContent=bar.hidden?'':percent.toLocaleString('fr-FR',{{maximumFractionDigits:1}})+' % de l’objectif';
  try{{localStorage.setItem('vt-month-goal',goal.value)}}catch{{}}
 }};goal.oninput();
}}
const draft=new URLSearchParams(location.hash.slice(1));
if(draft.get('stock')==='1'&&draft.get('name')){{
 open(null);
 for(const k of ['name','brand','category','note'])f.elements[k].value=(draft.get(k)||'').slice(0,f.elements[k].maxLength);
 if(/^[0-9]{{1,8}}$/.test(draft.get('forecast')||''))f.elements.forecast.value=draft.get('forecast');
 f.elements.buy_unknown.checked=true;
 f.elements.buy_price.oninput=()=>{{if(f.elements.buy_price.value)f.elements.buy_unknown.checked=false}};
 history.replaceState(null,'',location.pathname+location.search);
}}
document.querySelectorAll('[data-edit]').forEach(b=>b.onclick=()=>open(JSON.parse(b.dataset.edit)));
const s=document.getElementById('dbsync'),m=document.getElementById('dbmsg');
const syncFailed=()=>{{m.closest("details").open=true;s.disabled=false;s.textContent='Synchroniser Vinted';m.textContent='Synchronisation non confirmée. Vérifie la connexion locale puis réessaie.';}};
const poll=async()=>{{try{{const response=await fetch('/api/orders/status?_='+Date.now(),{{signal:AbortSignal.timeout(15000)}});if(!response.ok)throw Error();const r=await response.json();m.textContent=r.message||'';
 if(r.running)setTimeout(poll,3000);else if(d.open)d.addEventListener('close',()=>location.reload(),{{once:true}});else location.reload();}}catch(_){{syncFailed();}}}};
s.onclick=async()=>{{s.disabled=true;s.textContent='Synchronisation…';try{{const response=await fetch('/api/orders/sync',{{method:'POST',signal:AbortSignal.timeout(15000)}});if(!response.ok)throw Error();poll();}}catch(_){{syncFailed();}}}};
if(s.disabled)setTimeout(poll,3000);}})();
</script>"""


CSS = """
.db-actions{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:12px;margin-top:12px}
.db-actions a{padding:14px;border:1px solid var(--line);border-radius:12px;text-decoration:none;background:#171b23}
.db-actions a:is(:hover,:focus-visible){border-color:var(--acc)}
.db-actions strong{display:block;color:var(--ink);margin-bottom:6px}
.db-actions span{font-size:13px;color:var(--mute)}

.stock-tools,.stock-cards{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:0 0 14px}
.stock-tools input,.stock-tools select{width:auto;min-width:0;max-width:100%;margin:0}
.stock-tools input[type=search]{flex:1 1 270px}
.stock-cards{align-items:stretch}
.stock-cards button{flex:1 1 190px;background:#171b23;color:var(--mute);border:1px solid var(--line);border-radius:14px;padding:14px;text-align:left;font:inherit;cursor:pointer}
.stock-cards button:hover,.stock-cards button[aria-pressed=true]{border-color:var(--acc)}
.stock-cards button[aria-pressed=true]{background:#222833;box-shadow:inset 4px 0 var(--acc)}
.stock-cards strong{display:block;color:white;font-size:22px;margin:5px 0;font-variant-numeric:tabular-nums}
.stock-cards span{font-size:13px}
.stock-old{color:#ffc579;font-weight:600}
@media(max-width:540px){.stock-cards button{display:grid;grid-template-columns:1fr auto;align-items:center;flex-basis:100%;padding:10px 14px}.stock-cards strong{grid-column:2;grid-row:1/3;font-size:18px}}

/* --- Tableau de bord / carnet --- */
.kpi b.pos,td.pos{color:var(--gok)}.kpi b.neg,td.neg{color:var(--red)}
.dtabs{display:flex;gap:4px;overflow-x:auto;border-bottom:1px solid var(--line);margin:0 0 18px}
.dtabs a{padding:10px 14px;color:var(--mute);text-decoration:none;font-weight:550;white-space:nowrap;border-bottom:2px solid transparent;margin-bottom:-1px}
.dtabs a:hover{color:#fff}.dtabs a.on{color:#fff;border-bottom-color:var(--acc)}
.chips{display:flex;gap:6px;flex-wrap:wrap}
.chipf{font:inherit;font-size:12.5px;padding:6px 12px;border-radius:20px;border:1px solid #303642;color:#c3c8d2;background:none;text-decoration:none;cursor:pointer}
.chipf.on,.chipf:hover{border-color:var(--acc);color:#fff}.chipf.on{background:#242832}
.two>.card{min-width:0}
.dbchart{display:flex;align-items:flex-end;gap:8px;height:170px;padding-top:8px;overflow-x:auto}
.dbm{flex:1;min-width:38px;display:flex;flex-direction:column;align-items:center;gap:6px;height:100%}
.dbb{position:relative;flex:1;width:100%;display:flex;align-items:flex-end;justify-content:center;gap:3px}
.dbb:before{content:"";position:absolute;bottom:var(--zero);width:100%;height:1px;background:var(--line)}
.dbb i.loss,.lg.dl:before{background:#ff8088}
.dbb i{position:relative;display:block;width:42%;max-width:16px;border-radius:5px 5px 2px 2px}.dbb i.v{background:var(--acc)}.dbb i.a{background:#43c22b}
.dbm em{font-style:normal;font-size:10.5px;color:var(--mute);white-space:nowrap}
.lg.dv:before{background:var(--acc)}.lg.da:before{background:#43c22b}
.dbmini{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin-top:10px}
.dbmini div{background:#13161d;border:1px solid var(--line);border-radius:12px;padding:12px}
.dbmini b{display:block;font-size:20px;color:#fff;font-variant-numeric:tabular-nums}.dbmini span{font-size:12px;color:var(--mute)}
.ctab td b{color:#fff}.ctab td small{display:block}.btn.sm{padding:5px 10px;font-size:12px}
.inl{display:inline-flex;gap:6px;align-items:center;margin:0}.inl input{padding:5px 8px;font-size:12px}
.inlform{display:grid;grid-template-columns:160px 140px 1fr auto;gap:12px;align-items:end}.inlform input{margin-bottom:0}
.formact{display:flex;gap:8px;flex-wrap:wrap;margin-top:6px}
.rp{display:grid;grid-template-columns:110px 1fr 90px;gap:10px;align-items:center;font-size:13px;margin:8px 0}
.rp i{height:8px;border-radius:8px;background:#242832;overflow:hidden}.rp i b{display:block;height:100%;background:var(--acc);border-radius:8px}
.rp em{font-style:normal;text-align:right;font-variant-numeric:tabular-nums}
@media(max-width:640px){.inlform{grid-template-columns:1fr}}
"""
