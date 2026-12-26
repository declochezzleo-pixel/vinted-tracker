"""Vues de travail locales, sans identification supplémentaire."""
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs, urlencode, urlsplit
import re
import carnet
import pilotage as P
import centre
from purchase.analysis import stock_report

ROOT = Path(__file__).parent
NAV = [("Accueil","/","Accueil"),("Copilote","/copilote","Copilote"),("Flux direct","/feed","Flux direct"),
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
    for name,href,icon in NAV:
        if href=="/securite":
            links.append('<div class="navg">Préférences</div>')
        cur = 'aria-current="page"' if href==active else ""
        links.append(f'<a class="nav {"on" if cur else ""}" {cur} href="{href}"><span class="t">{server.nav_icon(icon)}{name}</span></a>')
    return "".join(links)


def explorer(path,q):
    part = path.rsplit("/",1)[-1]
    sel = "categories" if part=="categories" else "sellers" if part=="seller" else part
    if sel=="sellers" and q.get("vue")=="pieces":
        sel="sellers?vue=pieces"
    links = "".join(f'<a class="{"on" if sel==href else ""}" aria-current="{"page" if sel==href else "false"}" href="/opportunities/{href}">{label}</a>'
                    for label,href in EXPLORE)
    return f"""<nav class="work-tabs" aria-label="Explorer le marché">{links}
        </nav>"""


def decorate(body,url):
    import copilot_service
    path,q = view(url)
    marker = '<nav id="primary"'
    if marker in body:
        start = body.index(">",body.index(marker))+1
        end = body.index("</nav>",start)
        body = body[:start]+navigation(url)+body[end:]
    if path.startswith("/opportunities/"):
        body = re.sub(r'<span class="location">[^<]*</span>',lambda _:explorer(path,q),body,count=1)
        body = body.replace('class="workspace-head"', 'class="workspace-head vt-explore-head"',1)
    if path not in ("/","/feed"):
        body = re.sub(r'<a class="btn pri quick-add".*?</a>',"",body,count=1)
        body = body.replace('<a class="btn pri" href="/filters/new">Nouveau filtre</a></header>',"</header>",1)
    body = banner(body)
    body = body.replace('<form method="post" action="/run">','<form method="post" action="/run" hidden>',1)
    body = body.replace("</head>",'<link rel="stylesheet" href="/atelier.css"></head>',1)
    lock = '<form id="lock-now" action="/securite/stop" method="post"><button id="panic">Verrouiller les achats</button></form>'
    return body.replace("</body>",lock+copilot_service.WIDGET+'<script src="/atelier.js"></script></body>',1)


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
    intro = mast("Aujourd’hui", "Activité du mois · stock et virements actuels", "/dashboard", "Mon activité")
    return f"""{intro}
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
    intro = f"""<div class="top"><div><p class="crumb"><a href="/filters">← Filtres</a></p><h1>{e(name)}</h1><p class="sub">{e(result)}</p></div>
      <div class="tactions"><a href="/feed?recherche={url}" class="btn">Voir les annonces</a>
      <a href="/purchase?filtre={url}" class="btn">Préparer une règle</a>
      <a href="/filters/edit?name={url}" class="btn pri">Modifier</a></div></div>"""
    before,rest = html.split("<main>",1)
    inner,tail = rest.split("</main>",1)
    return before+"<main>"+intro+'<details class="card"><summary>Statistiques et gestion du filtre</summary>'+inner.replace("Prix médian vendu","Dernier prix médian affiché")+"</details></main>"+tail

def ribbon():
    """Motif décoratif, distinct des courbes de ventes."""
    lines = "".join(
        f'<path d="M0 {170-i*2} C160 {208-i*4} 220 {-92+i*6} 410 {43+i*3} S650 {195-i*8} 820 {-150+i*6}"/>'
        for i in range(44))
    return f"""<svg class="vt-ribbon" aria-hidden="true" viewBox="0 0 760 160" preserveAspectRatio="none">
      <defs><linearGradient id="vt-silk"><stop stop-color="#b89fff" stop-opacity="0"/>
      <stop offset=".48" stop-color="#d8d1ff"/><stop offset="1" stop-color="#aacfff"/></linearGradient></defs>
      <g fill="none" stroke="url(#vt-silk)" stroke-width=".85">{lines}</g></svg>"""


TOP = re.compile(r"""<div class=(["'])top\b([^"']*)\1>""")


def banner(body):
    """Bandeau violet unique : le premier en-tête de page devient le bandeau."""
    if "<main>" not in body:
        return body
    head,main = body.split("<main>",1)
    if "vt-mast" in main:
        return body
    found = TOP.search(main)
    if found:
        q = found.group(1)
        main = main[:found.start()]+f"<div class={q}top vt-mast{found.group(2)}{q}>"+ribbon()+main[found.end():]
    else:
        title = re.search(r'<span class="location">([^<]*)</span>',head)
        if not title:
            return body
        top = f'<div class="top vt-mast">{ribbon()}<div><h1>{title.group(1)}</h1></div></div>'
        msg = re.match(r'\s*<div class="msg[^"]*"[^>]*>.*?</div>',main,re.S)
        cut = msg.end() if msg else 0
        main = main[:cut]+top+main[cut:]
    return head+"<main>"+main


def mast(title, sub, href, action):
    return f"""<div class="top vt-mast">{ribbon()}<div><h1>{e(title)}</h1><p class="sub">{e(sub)}</p></div>
        <a href="{e(href)}" class="btn pri">{e(action)} <span aria-hidden="true">→</span></a></div>"""


def movement(recent, prior):
    if prior < 5:
        return ("quiet", "Peu de recul", None)
    delta = (recent-prior)*100/prior
    sign = "up" if delta>0 else "down" if delta<0 else "flat"
    pct = f"{abs(delta):.0f}" if abs(delta)>=1 else "<1"
    return (sign, ("↗ " if delta>0 else "↘ ")+pct+" %" if delta else "Stable", delta)


def spark(rows, now):
    # Quatorze tranches glissantes de 24 h, de la plus ancienne à la plus récente.
    counts = [0]*14
    for row in rows:
        try:
            sold = datetime.fromisoformat(row["sold_at"].replace("Z","+00:00"))
            seconds = (now-sold).total_seconds()
        except (ValueError,TypeError):
            continue
        if 0 <= seconds < 14*86400:
            counts[13-int(seconds//86400)] += 1
    recent, prior = sum(counts[7:]), sum(counts[:7])
    style, label, delta = movement(recent,prior)
    chart = ""
    if delta is not None:
        scale = 23/max(counts)
        points = " ".join(f"{i*7},{27-n*scale:.1f}" for i,n in enumerate(counts))
        chart = f"""<svg class="vt-spark" viewBox="-2 0 95 32" aria-hidden="true">
            <polygon points="0,32 {points} 91,32" fill="currentColor" opacity=".09"/>
            <polyline points="{points}" stroke="currentColor" fill="none" stroke-width="1.8"
             stroke-linejoin="round" stroke-linecap="round"/></svg>"""
    return delta, f"""<div class="vt-trend {style}">{chart}<div><b>{e(label)}</b>
       <small aria-label="{recent} ventes sur les 7 derniers jours contre {prior} les 7 jours précédents">{recent} vs {prior}</small></div></div>"""


def brand_row(entry):
    name,n,vendors,price,trend = entry
    model_link = "/opportunities/sellers?"+urlencode({"vue":"pieces","brand":name})
    create_link = "/filters/new?"+urlencode({"discover":name})
    initials = "".join(w[0] for w in name.split()[:2]).upper()[:2]
    tone = sum(ord(c) for c in name.lower())%7
    return f"""<tr>
      <td><a class="vt-name" href="{e(model_link)}"><span aria-hidden="true" class="vt-stamp c{tone}">{e(initials)}</span><strong>{e(name)}</strong></a></td>
      <td data-label="Ventes">{n}</td><td data-label="Vendeurs">{vendors}</td>
      <td data-label="Prix médian" class="vt-price">{e(price)}</td>
      <td>{trend}</td><td><a class="vt-create" href="{e(create_link)}" aria-label="Créer un filtre pour {e(name)}"><span aria-hidden="true">+</span> Créer un filtre</a></td></tr>"""


def brands(con,cfg,q):
    import server,pepites
    big = server.big_brands(con,cfg)
    now = datetime.now(timezone.utc)
    start = (now-timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = con.execute("""SELECT id,brand,price,sold_at,seller_id FROM items
        WHERE status='sold' AND currency='EUR' AND price>0 AND brand IS NOT NULL AND sold_at>=?
        AND sold_at<=? ORDER BY sold_at DESC LIMIT 20000""",(start,now.strftime("%Y-%m-%dT%H:%M:%SZ")))
    groups={}
    for r in data:
        key=pepites.norm(r["brand"])
        if key and key!="sans marque":
            groups.setdefault(key,{}).setdefault(r["id"],r)
    result=[]
    term=pepites.norm(q.get("q",""))
    level=q.get("niveau","")
    sort=q.get("tri","ventes")
    for key,table in groups.items():
        if term and term not in key:
            continue
        rows=list(table.values())
        n=len(rows)
        vendors=len({r["seller_id"] for r in rows if r["seller_id"]})
        tier="large" if key in big else "moyen" if vendors>=5 else "rare"
        if level and tier!=level:
            continue
        value = round(median(r["price"] for r in rows)*100) if n>=5 and vendors>=3 else None
        delta,trend = spark(rows,now)
        rank = {"prix":value, "hausse":delta}.get(sort,n)
        result.append(((rank is not None,rank or 0,n,vendors), (rows[0]["brand"],n,vendors,
                       P.money(value) if value is not None else "À confirmer",trend)))
    result.sort(key=lambda t:t[0], reverse=True)
    total=sum(item[1][1] for item in result)
    intro = mast("Explorer le marché", f"{len(result)} marque{'s' if len(result)!=1 else ''} · {total:,} vente{'s' if total!=1 else ''} détectée{'s' if total!=1 else ''} sur 30 jours".replace(","," "),
                 "/opportunities/scan", "Analyser une recherche")
    def options(choices, selected):
        return "".join(f'<option value="{k}" {"selected" if k==selected else ""}>{v}</option>' for k,v in choices)
    levels = options([("","Toutes les marques"),("large","Grand public"),("moyen","Intermédiaires"),("rare","Confidentielles")],level)
    sorts = options([("ventes","Plus de ventes"),("hausse","Plus forte hausse"),("prix","Prix médian élevé")],sort)
    table="".join(brand_row(row) for _,row in result[:100])
    if not table:
        table = '<tr class="vt-empty"><td colspan="6">Aucun résultat sur cette période. <a href="/opportunities/marques">Réinitialiser</a> ou <a href="/opportunities/niches">voir les niches</a></td></tr>'
    note = "100 premières marques affichées. " if len(result)>100 else ""
    return f"""{intro}
    <section class="vt-market" aria-label="Classement des marques">
      <form class="work-tools vt-tools" role="search">
        <label><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
        <input type="search" aria-label="Marque" name="q" value="{e(q.get('q',''))}" placeholder="Chercher une marque"></label>
        <select name="niveau" aria-label="Diffusion">{levels}</select>
        <select name="tri" aria-label="Trier par">{sorts}</select>
        <button class="btn pri">Appliquer</button>
      </form>
      <table><thead><tr><th>Marque</th><th>Ventes</th><th>Vendeurs</th>
        <th>Prix affiché médian</th><th>Évolution · 7 j</th><th>Action</th></tr></thead><tbody>{table}</tbody></table>
      <details class="work-fold"><summary>{note}Comment lire ces résultats ?</summary>
        Les courbes montrent les ventes détectées chaque jour sur 14 jours. La variation compare les 7 derniers jours aux 7 précédents.
        Elle reste masquée si la semaine précédente compte moins de 5 ventes. Ces marques sont placées après les tendances mesurables. Les prix affichés avant vente peuvent différer des montants négociés.
        Médiane dès 5 ventes et 3 vendeurs. Jusqu’à 20 000 observations locales, dédupliquées par marque et annonce.
        Hors liste grand public, le groupe intermédiaire commence à 5 vendeurs observés. Ces groupes reflètent ton échantillon.</details>
    </section>"""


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
    if article and ("€" in question or any(k in text for k in ("article","coup","cette annonce","ce prix","cette piece","plafond","maximum","delai","combien","negocier","marge","offre","prix max","confiance"))):
        row=next((x for x in P.stream(con,cfg) if str(x["id"])==str(article)),None)
        if not row:
            return dict(message="Cette annonce ne figure plus dans la sélection active.",path="/feed")
        prices=list(re.finditer(r"(?<![\d.,+-])(\d+(?:[.,]\d{1,2})?)\s*(?:€|euros?\b)",question.lower()))
        if ("€" in question or re.search(r"\beuros?\b",question.lower())) and (len(prices)!=1 or
                re.search(r"\d\s+\d|[+-]\s*\d",question)):
            return dict(message="Indique un seul prix au format 75,50 €.")
        price=prices[0] if prices else None
        try:
            paid=P.cost(dict(price=price[1].replace(",","."),currency="EUR"),cfg) if price else row["paid"]
        except (ValueError,ArithmeticError):
            return dict(message="Indique un prix positif en euros, avec deux décimales au maximum.",path="/feed")
        lines=[row["title"],"Coût estimé · "+P.money(paid)]
        ref=row.get("indicative") or row
        if ref["floor"] is not None:
            lines.append("Revente prudente · "+P.money(ref["floor"])+" · marge avant frais de revente · "+P.money(ref["floor"]-paid))
        if row.get("max_total") is not None:
            lines.append("Plafond hors frais · "+P.money(row["max_price"])+" · total maximal · "+P.money(row["max_total"]))
            if paid>row["max_total"] or (price and P.cents(price[1].replace(",","."))>row["max_price"]):
                lines.append("Cette offre dépasse ton plafond.")
        else:
            lines.append("Pas de plafond fiable.")
        if row.get("timing"):
            d=row["timing"]
            lines.append(f'Détection à vente · médiane {d["middle"]} j sur {d["n"]} ventes datées.')
        if row.get("indicative"):
            lines.append(f'Estimation indicative · confiance {ref["confidence"].lower()} · {ref["count"]} ventes chez autant de vendeurs sur 30 jours.')
            lines.append("Même taille." if ref["exact_size"] else "Tailles mélangées. Vérifie les mesures.")
        elif ref["floor"] is not None:
            lines.append(f'Confiance {row["confidence"].lower()} · {row["count"]} comparables · {row["sellers"]} vendeurs.')
        else:
            lines.append(row.get("estimate_reason") or "Ventes insuffisantes pour estimer la revente.")
        reasons=[x for x in row["reasons"] if not row.get("indicative") or not x.startswith(("Fiche incomplète","Moins de 5","Ventes trop","Marge"))]
        if reasons:
            lines.append("Points à vérifier au prix affiché · "+" · ".join(reasons))
        if not row["shipping"]:
            lines.append("Livraison comptée à 0 €.")
        return dict(message="\n".join(lines),path="/feed")
    return copilot.insights(con,question,cfg)
