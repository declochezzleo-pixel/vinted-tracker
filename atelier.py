"""Vues de travail locales, sans identification supplémentaire."""
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs, urlencode, urlsplit
import json
import re
import carnet
import pilotage as P
import centre
from purchase import protection
from purchase.analysis import stock_report

ROOT = Path(__file__).parent
NAV = [("Accueil","/","Accueil"),("Flux direct","/feed","Flux direct"),
       ("Mes filtres","/filters","Filtres"),("Explorer","/opportunities/marques","Marques de niche"),
       ("Mon activité","/dashboard","Carnet de revente"),("Auto Buy","/purchase","Achat automatique"),
       ("Sécurité","/securite","Opportunités"),("Réglages","/settings","Réglages")]
EXPLORE = [("Marques","marques"),("Niches","niches"),("Catégories","categories"),("Modèles","sellers?vue=pieces"),
           ("Vendeurs","sellers"),("Favoris","favorites")]


def e(value):
    return escape(str(value if value is not None else ""))


def view(url):
    u = urlsplit(url)
    q = {k:v[0] for k,v in parse_qs(u.query).items()}
    return u.path,q


def navigation(url):
    import server
    path,q = view(url)
    active = ("/filters" if path in ("/t","/new") or path.startswith("/filters/") else
              "/opportunities/marques" if path.startswith("/opportunities") else path)
    links = []
    for i,(name,href,icon) in enumerate(NAV):
        if i==6:
            links.append('<div class="navg">Préférences</div>')
        cur = 'aria-current="page"' if href==active else ""
        links.append(f'<a class="nav {"on" if cur else ""}" {cur} href="{href}"><span class="t">{server.nav_icon(icon)}{name}</span></a>')
    return "".join(links)


def explorer(path,q):
    part = path.rsplit("/",1)[-1]
    sel = "categories" if part=="categories" else "sellers" if part=="seller" else part
    if sel=="sellers" and q.get("vue")=="pieces":
        sel="sellers?vue=pieces"
    links = "".join(f'<a class="{"on" if sel==href else ""}" href="/opportunities/{href}">{label}</a>'
                    for label,href in EXPLORE)
    return f"""<nav class="work-tabs" aria-label="Explorer le marché">{links}
        </nav>"""


def decorate(body,url):
    import copilot
    path,q = view(url)
    marker = '<nav id="primary"'
    if marker in body:
        start = body.index(">",body.index(marker))+1
        end = body.index("</nav>",start)
        body = body[:start]+navigation(url)+body[end:]
    if path.startswith("/opportunities/"):
        body = body.replace("<main>", "<main>"+explorer(path,q),1)
    if path not in ("/","/feed"):
        body = re.sub(r'<a class="btn pri quick-add".*?</a>',"",body,count=1)
        body = body.replace('<a class="btn pri" href="/filters/new">Nouveau filtre</a></header>',"</header>",1)
    body = body.replace('<form method="post" action="/run">','<form method="post" action="/run" hidden>',1)
    body = body.replace("</head>",'<link rel="stylesheet" href="/atelier.css"></head>',1)
    lock = '<form id="lock-now" action="/securite/stop" method="post"><button id="panic">Verrouiller les achats</button></form>'
    return body.replace("</body>",lock+copilot.WIDGET+'<script src="/atelier.js"></script></body>',1)


def home(con,cfg):
    items = carnet.items(con)
    today = date.fromisoformat(carnet.today())
    summary = carnet.summary(con,month=today.isoformat()[:7])
    stock = stock_report(items,today)
    transfers = P.reconcile(con)
    profit = None if summary["inconnus"] and summary["inconnus"]==summary["n_ventes"] else round(summary["benefice"]*100)
    metrics = [("Bénéfice partiel" if summary["inconnus"] else "Bénéfice",profit,"ventes"),
               ("Chiffre d’affaires",round(summary["ca"]*100),"ventes"),
               ("Stock · coûts connus" if stock["missing"] else "Capital en stock",stock["total"] if not stock["count"] or stock["count"]>stock["missing"] else None,"stock"),
               ("Virements en attente",transfers["waiting"],"virements")]
    cards = "".join(f'<a class="kpi" href="/dashboard?tab={tab}"><span>{label}</span><b>{P.money(value)}</b></a>'
                    for label,value,tab in metrics)
    todo = [f'<a class="taskline" href="/dashboard?tab={e(dest)}">{e(title)} <span>→</span></a>'
            for title,dest in P.priorities(items,today)]
    if not con.execute("SELECT 1 FROM trackers WHERE COALESCE(kind,'filter')='filter' LIMIT 1").fetchone():
        todo.append('<a class="taskline" href="/filters/new">Créer ma première recherche <span>→</span></a>')
    if centre.status(con,cfg)[2]:
        todo.insert(0,'<a class="taskline urgent" href="/securite">Vérifier un paiement en attente <span>→</span></a>')
    tasks = '<section class="card"><h2>À traiter</h2>'+"".join(todo[:3])+'</section>' if todo else ""
    return f"""<div class="top"><div><h1>Aujourd’hui</h1><p class="sub">Activité du mois · stock et virements actuels</p></div>
        <a class="btn" href="/dashboard">Mon activité →</a></div>
        <div class="kpis work-kpis">{cards}</div>
        <div id="work-goal" data-profit="{profit if profit is not None and not summary["inconnus"] else ''}" hidden></div>
        {tasks}<div class="work-row"><h2>À examiner</h2><a href="/feed?mode=pour-moi">Tout voir →</a></div>
        <div id="work-feed" data-home="1"><p role="status">Analyse des dernières annonces…</p></div>"""


def feed(cfg):
    shipping = cfg.get("niche_livraison_eur",0)
    return f"""<div class="top"><div><h1>Flux direct</h1><p id="work-state" role="status">Lecture du flux…</p></div>
      <button class="btn" id="work-freeze" type="button" aria-pressed="false">Figer</button></div>
      <nav class="work-tabs" aria-label="Affichage du flux">
      <button data-mode="direct">Direct</button><button data-mode="opportunites">Opportunités</button>
      <button data-mode="pour-moi">Pour toi</button></nav>
      <div class="work-tools"><input id="work-query" type="search" placeholder="Article, marque, filtre…" aria-label="Rechercher">
      <input id="work-budget" type="number" step=".01" min="0" placeholder="Budget total €" aria-label="Coût estimé maximal en euros"></div>
      <p class="hint" id="work-info"></p><p class="hint">Coût estimé avec protection et {e(shipping)} € de livraison.
      <a href="/settings#preferences">Ajuster</a> · Prix affichés avant vente, offres négociées inconnues.</p>
      <details class="work-more"><summary>Tri, marge et alertes</summary>
      <div class="work-tools"><select id="work-sort" aria-label="Trier"><option value="recent">Plus récentes</option><option value="gain">Marge prudente</option><option value="roi">Rendement</option></select>
      <label>Marge mini € <input type="number" id="work-min" min="0"></label>
      <label>Rendement mini % <input type="number" id="work-roi" min="0"></label>
      <label><input id="work-repeat" type="checkbox"> Masquer les republications</label>
      <label><input id="work-sound" type="checkbox"> Son</label>
      <label><input id="work-notify" type="checkbox"> Alertes navigateur</label></div>
      <p class="hint">Ces choix s’appliquent à l’affichage et aux alertes de cet onglet. Ils ne modifient aucune règle d’achat.</p></details>
      <div id="work-feed"><p role="status">Chargement…</p></div>"""


def preferences(con,cfg):
    import ui_settings, ui_dashboard, server
    fields = [("niche_livraison_eur","Livraison estimée (€)",0), ("frais_protection_pct","Protection (%)",5),
              ("frais_protection_fixe","Protection fixe (€)",.7), ("alerte_marge_min_eur","Marge mini (€)",15),
              ("alerte_marge_min_pct","Rendement mini (%)",25)]
    inputs = "".join(f'<label>{label}<input required type="number" name="{key}" value="{e(cfg.get(key,base))}" step="0.01" min="{base if key.startswith("alerte") else 0}" max="{100 if key.endswith("pct") else 10000}"></label>'
                     for key,label,base in fields)
    return ui_settings.page_settings(con,cfg)+f"""
    <section class="card" id="preferences"><h2>Coûts et objectifs</h2>
    <p class="h2s">Protection estimée si le total manque. La sélection prudente exige au moins 15 € et 25 % de marge sur le coût estimé.</p>
    <form method="post" class="work-tools" action="/atelier/preferences">{inputs}<button class="btn pri">Enregistrer</button></form></section>
    <section class="card"><h2>Notifications</h2><label><input type="checkbox" id="work-master" {"checked" if cfg.get("notifications",True) else ""}> Autoriser les notifications du tracker</label>
    <p class="hint">Les alertes de la grille se règlent dans <a href="/feed">Flux direct</a>.</p></section>
    <details class="card" id="saves"><summary>Sauvegarde, export et restauration du carnet</summary>{ui_dashboard.tab_sauvegardes(con,dict())}</details>
    <details class="card"><summary>Diagnostic et analyse manuelle</summary>
    <form method="post" action="/run"><button class="btn">Analyser maintenant</button></form>{server.logs_card()}</details>"""


def filter_detail(con,cfg,name):
    import server
    from urllib.parse import quote
    html = server.page_tracker(con,cfg,name)
    if not html:
        return None
    samples = P.stream(con,cfg,168,200,name)
    good = [i for i in samples if not i["reasons"]]
    why = P.Counter(r["reasons"][0] for r in samples if r["reasons"])
    result = f"{len(good)} piste(s) sur {len(samples)} annonces encore actives vues sur 7 jours · 200 maximum."
    if good:
        result += " Marge prudente médiane de "+P.money(round(median(r["gain"] for r in good)))+"."
    if why:
        reason,count = why.most_common(1)[0]
        result += f" Premier motif d’exclusion · {reason} ({count})."
    url = quote(name,safe="")
    intro = f"""<section class="card"><h2>{e(name)}</h2><p>{e(result)}</p>
      <div class="work-tools"><a href="/filters/edit?name={url}" class="btn pri">Modifier</a>
      <a href="/feed?recherche={url}" class="btn">Voir les annonces</a>
      <a href="/purchase?filtre={url}" class="btn">Préparer une règle</a></div></section>"""
    before,rest = html.split("<main>",1)
    inner,tail = rest.split("</main>",1)
    return before+"<main>"+intro+'<details class="card"><summary>Statistiques et gestion du filtre</summary>'+inner.replace("Prix médian vendu","Dernier prix médian affiché")+"</details></main>"+tail

def brands(con,cfg,q):
    import server,pepites
    big = server.big_brands(con,cfg)
    now = datetime.now(timezone.utc)
    stamps = [(now-timedelta(days=n)).strftime("%Y-%m-%dT%H:%M:%SZ") for n in (30,14,7)]
    data = con.execute("""SELECT id,brand,price,sold_at,seller_id FROM items
        WHERE status='sold' AND currency='EUR' AND price>0 AND brand IS NOT NULL AND sold_at>=?
        ORDER BY sold_at DESC LIMIT 20000""",(stamps[0],))
    groups={}
    for r in data:
        key=pepites.norm(r["brand"])
        if key and key!="sans marque":
            groups.setdefault(key,{}).setdefault(r["id"],r)
    result=[]
    term=pepites.norm(q.get("q",""))
    level=q.get("niveau","")
    for key,table in groups.items():
        if term and term not in key:
            continue
        rows=list(table.values())
        n=len(rows)
        vendors=len({r["seller_id"] for r in rows if r["seller_id"]})
        tier="large" if key in big else "moyen" if vendors>=5 else "rare"
        if level and tier!=level:
            continue
        recent=sum(r["sold_at"]>=stamps[2] for r in rows)
        prior=sum(stamps[1]<=r["sold_at"]<stamps[2] for r in rows)
        price=P.money(round(median(r["price"] for r in rows)*100)) if n>=5 and vendors>=3 else "À confirmer"
        trend=f"{recent} vs {prior}" if prior+recent>=5 else "Peu de recul"
        name=rows[0]["brand"]
        target="/opportunities/sellers?"+urlencode({"vue":"pieces","brand":name})
        result.append((n,vendors,f'<tr><td><a href="{e(target)}">{e(name)}</a></td><td>{n}</td><td>{vendors}</td><td>{price}</td><td>{trend}</td><td><a href="/filters/new?{e(urlencode(dict(discover=name)))}">Créer un filtre</a></td></tr>'))
    result.sort(key=lambda t:(t[0],t[1]),reverse=True)
    opts="".join(f'<option value="{k}" {"selected" if k==level else ""}>{v}</option>'
                 for k,v in (("","Toutes les marques"),("large","Grand public"),("moyen","Intermédiaires"),("rare","Confidentielles")))
    table="".join(x[2] for x in result[:100])
    return f"""<div class="top"><div><h1>Explorer le marché</h1>
    <p class="sub">Ventes détectées sur 30 jours · {len(result)} marques · 100 résultats maximum</p></div>
    <a class="btn" href="/opportunities/scan">Analyser une recherche</a></div>
    <form class="work-tools"><input type="search" aria-label="Marque" name="q" value="{e(q.get('q',''))}" placeholder="Chercher une marque">
    <select name="niveau" aria-label="Diffusion">{opts}</select><button class="btn pri">Appliquer</button></form>
    <section class="card"><div class="table-scroll"><table><thead><tr><th>Marque</th><th>Ventes</th><th>Vendeurs</th>
    <th>Médiane affichée</th><th>7 jours vs avant</th><th></th></tr></thead><tbody>
    {table or '<tr><td colspan="6">Aucune vente correspondante. Essaie une autre marque ou consulte les niches.</td></tr>'}</tbody></table></div>
    <details class="work-fold"><summary>Comment lire ces résultats ?</summary>Le classement utilise jusqu’à 20 000 observations locales, dédupliquées par annonce.
    Hors liste grand public, le groupe intermédiaire commence à cinq vendeurs observés. Ces groupes reflètent ton échantillon, pas une mesure de notoriété nationale.
    Prix affichés avant vente, médiane dès cinq ventes et trois vendeurs. La dernière semaine est comparée aux sept jours précédents.</details></section>"""


def review_filter(con,cfg):
    import filtres
    records=con.execute("SELECT * FROM trackers WHERE COALESCE(kind,'filter')='filter' AND COALESCE(active,1)=1 ORDER BY name LIMIT 100").fetchall()
    notes=[]
    for r in records:
        rec=filtres.recommend(con,cfg,r)
        if rec.get("ok") and rec.get("action") in ("raise","lower","set"):
            notes.append(r["name"]+" · "+dict(raise_="plafond à revoir",lower="envisager une baisse",set="fixer un plafond").get(rec["action"],"vérifier le plafond"))
    return dict(message="\n".join(notes[:4]) or "Aucune suggestion suffisamment étayée sur tes filtres actifs.",path="/filters")


def query(con,cfg,question,article):
    from purchase.analysis import norm
    import copilot
    text=norm(question)
    if "priorit" in text or "que faire" in text:
        tasks=P.priorities(carnet.items(con),date.fromisoformat(carnet.today()))
        return dict(message="\n".join(v[0] for v in tasks) or "Aucune priorité détectée dans le carnet.",path="/dashboard")
    if "filtre" in text and ("revoir" in text or "ajuster" in text or "inefficace" in text):
        return review_filter(con,cfg)
    if "refus" in text or "dernier incident" in text:
        row=con.execute("""SELECT error_message FROM purchase_jobs WHERE status IN ('failed','skipped','action_requise')
            ORDER BY updated_at DESC LIMIT 1""").fetchone()
        return dict(message=("Dernier incident · "+str(row[0] or "À vérifier")[:135]) if row else "Aucun incident enregistré.",path="/securite")
    if "progressent" in text:
        rows=con.execute("""SELECT brand,COUNT(DISTINCT CASE WHEN julianday(sold_at)>=julianday('now','-7 days') THEN id END) AS recent,
          COUNT(DISTINCT CASE WHEN julianday(sold_at)<julianday('now','-7 days') THEN id END) AS prior
          FROM items WHERE status='sold' AND brand<>'' AND julianday(sold_at)>=julianday('now','-14 days')
          GROUP BY brand COLLATE NOCASE HAVING recent>=5 AND prior>=3 AND recent>prior
          ORDER BY recent-prior DESC LIMIT 3""").fetchall()
        return dict(message="Ventes observées sur 7 jours comparées à la semaine précédente\n"+"\n".join(
            f"{r[0]} · {r[1]} vs {r[2]}" for r in rows) if rows else "Pas encore de hausse assez documentée.",path="/opportunities/marques")
    if article and any(k in text for k in ("article","coup","cette annonce","ce prix","cette piece")):
        row=next((x for x in P.stream(con,cfg) if str(x["id"])==str(article)),None)
        if not row:
            return dict(message="Cette annonce ne figure plus dans la sélection active.",path="/feed")
        price=re.search(r"(?<![0-9])([0-9]+(?:[.,][0-9]{1,2})?)\\s*(?:€|euros?)",question.lower())
        try:
            paid=P.cost(dict(price=price[1].replace(",","."),currency="EUR"),cfg) if price else row["paid"]
        except (ValueError,ArithmeticError):
            return dict(message="Indique un prix positif en euros, avec deux décimales au maximum.",path="/feed")
        detail="Estimation indisponible" if not row["floor"] else "Marge prudente · "+P.money(row["floor"]-paid)
        return dict(message=row["title"]+"\nCoût estimé · "+P.money(paid)+"\n"+detail+"\n"+
                    ("Points de vigilance au prix actuel · "+" · ".join(row["reasons"]) if row["reasons"] else f'{row["count"]} ventes comparables. Vérifie le total sur Vinted.'),path="/feed")
    return copilot.insights(con,question,cfg)
