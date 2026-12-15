"""Accueil local. Conseils en lecture seule, sans commande ni changement de filtre."""
import datetime as dt
import html
from urllib.parse import quote

import carnet as C
import tracker as T
from ui_dashboard import eur, _missing_cost, _stock_age


def esc(value):
    return html.escape(str(value or ""))


def money(items):
    values = [i["buy_price"] for i in items if not _missing_cost(i)]
    return eur(sum(values), 2) if values or not items else "—"


def link(path, title, detail, external=False, photo=None, highlight=""):
    target = ' target="_blank" rel="noopener noreferrer"' if external else ""
    if photo or highlight:
        img = (f'<img src="{esc(photo)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">' if photo else "")
        return (f'<a class="day-photo" href="{esc(path)}"{target}>{img}<div><b>{esc(title)}</b>'
                f'<strong>{esc(highlight)}</strong><span>{esc(detail)}</span></div></a>')
    return (f'<a href="{esc(path)}"{target}><b>{esc(title)}</b>'
            f'<span>{esc(detail)}</span></a>')


def personal(items, today):
    first = today.replace(day=1).isoformat()
    sales = [i for i in items if i["status"] == "vendu" and first <= (i["sold_at"] or "") <= today.isoformat()]
    stock = [i for i in items if i["status"] != "vendu"]
    pending = [i for i in stock if i["status"] == "a_publier"]
    old = [i for i in stock if i["status"] == "en_ligne" and (_stock_age(i,today) or 0) >= 30]
    missing = [i for i in sales if C.profit(i) is None]
    known = [i for i in sales if C.profit(i) is not None]
    gain = round(sum(map(C.profit, known)), 2)
    amount = eur(gain, 2) if known or not sales else "—"
    revenue = eur(sum(i["sale_price"] or 0 for i in sales), 2)
    actions = []
    if missing:
        biggest = max(missing,key=lambda i:i["sale_price"] or 0)
        actions.append(link("/dashboard?tab=ventes&periode=mois&vue=incompletes&tri=montant",
                            f"Compléter les ventes ({len(missing)})",
                            f"Commence par {biggest['name']} · {eur(biggest['sale_price'],2)} hors calcul du bénéfice."))
    for batch, path, title in (
            (pending,"a_publier","Publier"), (old,"en_ligne&vue=ancien","Revoir le prix")):
        if not batch:
            continue
        lead = max(batch,key=lambda i:(-1 if _missing_cost(i) else i["buy_price"],_stock_age(i,today) or 0))
        days = _stock_age(lead,today)
        cost = "achat à renseigner" if _missing_cost(lead) else "achat "+eur(lead["buy_price"],2)
        age = f" · {days} j en stock" if days is not None else ""
        actions.append(link("/dashboard?tab=stock&statut="+path+"&tri=achat",
                            f"{title} ({len(batch)})",f"{lead['name']} · {cost}{age}"))
    unknown = sum(bool(_missing_cost(i)) for i in stock)
    if unknown:
        actions.append(link("/dashboard?tab=stock&vue=inconnu",
                            f"Préciser les achats ({unknown})","Ces articles ne sont pas inclus dans le capital connu."))
    if not items:
        actions.append(link("/dashboard","Démarrer mon carnet","Synchronise tes commandes Vinted ou ajoute ton premier article."))
    return f"""<section class="card briefing">
      <div class="top"><div><h2>Mon activité · {today:%d/%m/%Y}</h2>
      <p class="h2s">Ventes du mois et stock actuel</p></div><a class="lk" href="/dashboard">Mon carnet →</a></div>
      <div class="kpis">
        <div class="kpi hl"><span>Bénéfice {'partiel' if missing else 'du mois'}</span><b>{amount}</b>
          <small id="daily-goal" data-amount="{gain if known or not sales else ''}">{len(known)} sur {len(sales)} ventes prises en compte</small></div>
        <div class="kpi"><span>Chiffre d’affaires</span><b>{revenue}</b><small>{len(sales)} ventes ce mois-ci</small></div>
        <div class="kpi"><span>Capital en stock</span><b>{money(stock)}</b><small>{len(stock)} articles · achats connus</small></div>
        <div class="kpi"><span>Stock à revoir</span><b>{money(old)}</b><small>{len(old)} en ligne, entrés il y a 30 j ou plus</small></div>
      </div>
      <h2>Mes priorités</h2><div class="daily-links">{''.join(actions) or '<span>Aucune action en attente sur tes ventes du mois ou ton stock.</span>'}</div>
    </section>"""


def deals(rows, now, preferred=()):
    candidates = []
    for r in rows:
        a = r.get("advice") or {}
        age = now-r["seen"]
        if (r["status"] != "active" or r.get("repeat") or not r.get("deal") or not 0 <= age < 86400
                or r["n"] < 5 or a.get("quality") not in ("étendu","intermédiaire")
                or a.get("downside",0) <= 0 or a.get("cap",0) <= 0):
            continue
        familiar = (r.get("brand") or "").casefold() in preferred
        candidates.append((r["price"] <= a["cap"], familiar, a["downside"], r["seen"], r))
    result = []
    for fits, familiar, _, stamp, row in sorted(candidates,key=lambda x:x[:4], reverse=True)[:3]:
        a = row["advice"]
        url = T.item_url("https://www.vinted.fr",row["id"],row.get("url"))
        action = "Dans ton budget" if fits else "Négocier à "+eur(a["cap"],2)+" max."
        minutes = int((now-stamp)//60)
        age = f"{minutes} min" if minutes < 60 else f"{minutes//60} h"
        detail = (f"Marge prudente {eur(a['downside'],2)} "
                  f"· {row['n']} ventes comparables · vu il y a {age}")
        if familiar:
            detail += " · marque rentable dans ton carnet"
        result.append(link(url, row["title"] or row["brand"] or "Voir l’annonce",detail,True, row.get("photo"), eur(row["price"],2)+" · "+action))
    return ''.join(result) or '<span>Aucune annonce récente ne réunit tes critères et assez de ventes comparables.</span>'


def profitable(items, today):
    groups = {}
    for i in items:
        name = (i.get("brand") or "").strip().casefold()
        if not name or not (today-dt.timedelta(days=89)).isoformat() <= (i["sold_at"] or "") <= today.isoformat():
            continue
        profit = C.profit(i)
        if profit is not None:
            groups.setdefault(name,[]).append(profit)
    return {k for k,v in groups.items() if len(v)>=3 and sum(v)>0 and sum(p>0 for p in v)*3>=2*len(v)}


def discoveries(rows):
    from ui_pieces import url
    picks = []
    for r in rows:
        if not r["recent"]:
            continue
        label = f"{r['sold']} ventes · {r['sellers']} vendeurs"
        photo = next((x["photo"] for x in r.get("examples",[]) if x.get("photo")),None)
        picks.append(link(url(r["brand"]), r["name"], label, photo=photo,
                          highlight="Médiane "+eur(r["price"],2)+(" · achat simulé "+eur(r["buy"],2) if r["buy"] else " · à observer")))
        if len(picks) == 3:
            break
    return "".join(picks)


def rising(rows):
    picks = {}
    for row in rows:
        change = (row.get("signals") or {}).get("trend")
        if row["stage"] != "confirmed" or change is None or change < 10:
            continue
        key = row["brand_key"]
        if key not in picks or change > picks[key][0]:
            picks[key] = (change,row)
    best = sorted(picks.values(),key=lambda x:(x[0],x[1]["score"]),reverse=True)[:3]
    return ''.join(link("/opportunities/niches?marque="+quote(r["brand"],safe="")+"&piece="+quote(r["type"],safe=""),
                        r["name"],f"+{change} points · {r['rate']:.0%} vendues en 48 h sur {r['mature']} annonces suivies · plafond {eur(r['buy'],2)}")
                   for change,r in best) or '<span>Aucune niche confirmée en hausse d’au moins 10 points pour le moment.</span>'



MARKET = """
<style>
.briefing .top{margin-bottom:14px}
.daily-links{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:10px;margin-top:10px}
.daily-links a{border:1px solid var(--line);border-radius:var(--r);background:var(--card2);padding:12px 14px;text-decoration:none;overflow-wrap:anywhere}
.daily-links a:is(:hover,:focus-visible){border-color:var(--acc);background:var(--bs)}
.daily-links b{display:block;color:var(--acc2);margin-bottom:4px}
.daily-links span{color:var(--mute);font-size:13px;line-height:1.55}
</style>
<section class="card">
<h2>Annonces à examiner</h2>
<p class="h2s">Parmi les 60 dernières détections, sur 24 h. Au moins 5 ventes comparables. Marge brute au quart inférieur des prix, hors boost. Livraison déduite si configurée.</p>
<div id="daily-deals" class="daily-links" aria-live="polite">Analyse du flux local…</div>
<p class="foot"><a href="/feed" class="lk">Ouvrir le flux direct →</a> · Priorité aux prix sous le plafond, puis aux marques rentables sur 90 jours. Vérifie la disponibilité.</p>
</section>
<section class="card">
<h2>À découvrir hors de tes filtres</h2>
<p class="h2s">Pièces vendues chez plusieurs vendeurs sur 30 jours, dont une vente ces 7 derniers jours. Prix affichés avant vente. Les hausses de rotation comparent deux semaines de suivi.</p>
<div id="daily-rising" class="daily-links" aria-live="polite">Comparaison des deux semaines…</div>
<p class="foot"><a href="/opportunities/sellers?vue=pieces" class="lk">Toutes les pièces vendues →</a> · <a href="/opportunities/niches" class="lk">Explorer les marques de niche →</a></p>
</section>
<script>
(()=>{
 const goal=document.getElementById("daily-goal");
 try{
   const target=Number(localStorage.getItem("vt-month-goal"));
   if(target>0 && goal.dataset.amount!==""){
     const pct=Number(goal.dataset.amount)/target;
     goal.textContent+=" · "+pct.toLocaleString("fr-FR",{style:"percent",maximumFractionDigits:1})+" de l’objectif";
   }
 }catch{}
 async function refresh(key){
   const el=document.getElementById("daily-"+key);
   if(el.dataset.busy || el.contains(document.activeElement) || el.matches(":hover")&&el.dataset.loaded)return;
   el.dataset.busy="1";
   try{
     const response=await fetch("/api/home/"+key,{cache:"no-store",signal:AbortSignal.timeout(45000)});
     if(!response.ok)throw Error();
     const result=await response.json();
     if(typeof result.html!=="string")throw Error();
     if(el.dataset.loaded&&(el.contains(document.activeElement)||el.matches(":hover")))return;
     el.innerHTML=result.html;
     el.dataset.loaded="1";
   }catch{
     el.textContent="Analyse temporairement indisponible. ";
     const retry=document.createElement("button");retry.className="btn";retry.textContent="Réessayer";
     retry.onclick=()=>{retry.remove();el.removeAttribute("data-loaded");refresh(key)};
     el.append(retry);
   }finally{delete el.dataset.busy}
 }
 refresh("deals");refresh("rising");
 setInterval(()=>{if(!document.hidden)refresh("deals")},60000);
 setInterval(()=>{if(!document.hidden)refresh("rising")},300000);
 document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh("deals")});
})();
</script>"""
