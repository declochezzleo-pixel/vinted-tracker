"""Page Opportunités : les marques d'abord, absentes de tes filtres, en cartes interactives.

Une marque peut venir de quatre sources, de la plus solide à la plus fragile :
  pepite       ventes vérifiées sur un échantillon suivi (pepites.py), offre mesurée
  collecte     ventes observées dans les annonces de tes filtres et de l'exploration
  observation  suivie par le moteur des pépites, pas encore assez d'annonces résolues
  signal       vue dans l'exploration publique : offre et favoris seulement, aucune vente mesurée
  exclue       écartée par les filtres anti-bruit (onglet « Exclues », avec la raison)
Une marque n'apparaît qu'une fois, sous sa source la plus solide.
"""
import html
import json
import math
from urllib.parse import quote

import pepites as P

SOURCES = {"pepite": ("Pépite", "Ventes vérifiées sur un échantillon suivi, offre mesurée sur Vinted"),
           "collecte": ("Vendue dans ta collecte", "Ventes observées dans les annonces collectées"),
           "observation": ("En observation", "Suivie : pas encore assez d'annonces vendues ou résolues pour conclure"),
           "signal": ("Signal", "Repérée dans l'exploration : offre et favoris, aucune vente mesurée"),
           "exclue": ("Exclue", "Écartée par les filtres anti-bruit avant toute mesure")}


def esc(x):
    return html.escape(str(x)) if x is not None else ""


def _links(name, brand_id):
    if brand_id:
        return (f"/filters/new?discover={quote(name)}&brand_id={int(brand_id)}",
                f"https://www.vinted.fr/catalog?brand_ids[]={int(brand_id)}&order=newest_first")
    return (f"/filters/new?discover={quote(name)}",
            f"https://www.vinted.fr/catalog?search_text={quote(name)}&order=newest_first")


def rarity(supply, cfg):
    """0 = au plafond grand public, 1 = juste au-dessus du plancher. None si l'offre n'est pas mesurée."""
    if supply is None:
        return None
    lo = math.log1p(float(cfg.get("pepite_offre_min", 300)))
    hi = math.log1p(float(cfg.get("pepite_offre_max", 15000)))
    return max(0.0, min(1.0, (hi - math.log1p(supply)) / (hi - lo))) if hi > lo else None


def _pep_extra(m):
    """Champs communs aux pépites et aux marques en observation : vendeurs, sources, composantes du score."""
    return {"cooc_n": m.get("cooc_n") or 0, "via": m.get("via") or [], "sellers": m.get("sellers"),
            "components": m.get("components") or [], "low_conf": bool(m.get("low_confidence")),
            "resolved": m.get("resolved"), "pep": True}


def unify(con, cfg, mine, big, pmin, rows, candidates, pep, pep_watch, excluded=()):
    """Liste unique de marques, sans celles de tes filtres, des grandes marques ni des trop bon marché."""
    supply = {r["key"]: r for r in con.execute("SELECT key, supply, supply_exact, brand_id FROM pep_brands")}
    out = {}

    banned = {x["key"] for x in excluded}
    try:
        banned |= {r[0] for r in con.execute(f"""SELECT key FROM pep_brands WHERE status IN
                                                ({','.join('?' * len(P.EXCLUES))})""", P.EXCLUES)}
    except Exception:
        pass

    def keep(name):
        key = P.norm(name)
        return (key and key != "sans marque" and key not in big and name not in mine and key not in out
                and key not in banned and not P.imitation(name, cfg))

    for m in pep:
        if not keep(m["name"]):
            continue
        out[m["key"]] = {"name": m["name"], "source": "pepite", "score": m["score"], "demand": m["rate"],
                         "rate": m["rate"], "sold": m["sold7"], "observed": m["resolved"], "days": m["days"],
                         "price": m["price"], "price_low": m["price_low"], "price_high": m["price_high"],
                         "price_kind": "vendu" if m["price_reliable"] else None, "listed": m.get("listed"),
                         "supply": m["supply"], "supply_exact": m["supply_exact"], "favs": m["favs"],
                         "confidence": m["confidence"], "brand_id": m["brand_id"], **_pep_extra(m)}
    for r in rows:
        if r["kind"] != "marque" or not keep(r["name"]):
            continue
        key = P.norm(r["name"])
        s = supply.get(key)
        out[key] = {"name": r["name"], "source": "collecte", "score": r["score"], "demand": r["rate"],
                    "rate": r["rate"], "sold": r["sold"], "observed": r["total"], "days": r["days"],
                    "price": r["price"], "price_low": None, "price_high": None, "price_kind": "vendu",
                    "supply": s["supply"] if s else None, "supply_exact": bool(s["supply_exact"]) if s else True,
                    "favs": None, "confidence": min(100, round(100 * min(1, r["sold"] / 10))),
                    "brand_id": s["brand_id"] if s else None}
    for m in pep_watch:
        if not keep(m["name"]):
            continue
        if m.get("listed") is not None and m["listed"] < pmin:
            continue
        out[m["key"]] = {"name": m["name"], "source": "observation", "score": None, "demand": None,
                         "rate": m["rate"], "sold": m["sold"], "observed": m["resolved"], "days": m["days"],
                         "price": m.get("listed"), "price_low": None, "price_high": None,
                         "price_kind": "affiché" if m.get("listed") is not None else None,
                         "supply": m["supply"], "supply_exact": m["supply_exact"], "favs": m["favs"],
                         "confidence": m["confidence"], "brand_id": m["brand_id"], "needed": m["needed"],
                         "tracked": m["tracked"], **_pep_extra(m)}
    by_brand = {}
    for c in candidates:
        by_brand.setdefault(c["brand"], []).append(c)
    for name, cs in by_brand.items():
        if not keep(name):
            continue
        key = P.norm(name)
        s = supply.get(key)
        count = sum(c["count"] for c in cs)
        favs = sum(c["avg_favs"] * c["count"] for c in cs) / count if count else 0
        prices = sorted(c["price"] for c in cs if c["price"] is not None)
        out[key] = {"name": name, "source": "signal", "score": max(c.get("rank", c["score"]) for c in cs), "demand": None,
                    "rate": None, "sold": 0, "observed": count, "days": None,
                    "price": prices[len(prices) // 2] if prices else None, "price_low": None, "price_high": None,
                    "price_kind": "affiché", "supply": s["supply"] if s else None,
                    "supply_exact": bool(s["supply_exact"]) if s else True, "favs": favs,
                    "confidence": min(100, round(100 * min(1, count / 40))), "brand_id": s["brand_id"] if s else None,
                    "types": sorted({c["type"] for c in cs})}
    for x in excluded:
        if x["key"] in out:
            continue
        out[x["key"]] = {"name": x["name"], "source": "exclue", "score": None, "demand": None, "rate": None, "sold": 0,
                         "observed": None, "days": None, "price": None, "price_low": None, "price_high": None,
                         "price_kind": None, "supply": x["supply"], "supply_exact": x["supply_exact"], "favs": None,
                         "confidence": None, "brand_id": x["brand_id"], "reason": x["reason"], "status": x["status"],
                         "cooc_n": x["cooc_n"]}
    rank = {"pepite": 0, "collecte": 1, "observation": 2, "signal": 3, "exclue": 4}
    res = []
    for key, b in out.items():
        b["key"] = key
        b["rarity"] = rarity(b["supply"], cfg)
        b["create"], b["vinted"] = _links(b["name"], b["brand_id"])
        b["source_label"], b["source_help"] = SOURCES[b["source"]]
        res.append(b)
    res.sort(key=lambda b: (rank[b["source"]], -(b["score"] or 0), -(b["observed"] or 0)))
    return res


def _eur(x):
    return "—" if x is None else f"{x:,.0f} €".replace(",", "\u202f")


def _num(x):
    return f"{int(x or 0):,}".replace(",", "\u202f")


def _days(x):
    if x is None:
        return "—"
    return f"{max(1, round(x * 24))} h" if x < 1 else f"{x:.1f} j".replace(".", ",")


def sales_feed(sales):
    """Ventes récentes : une carte par vente détectée (photo, marque, prix, délai)."""
    if not sales:
        return '<div class="empty">Aucune vente détectée ces 7 derniers jours.</div>'
    labels = {"pepite": "Pépite", "observation": "Observation", "collecte": "Collecte"}
    cards = []
    for v in sales:
        img = (f'<img src="{esc(v["photo"])}" alt="" loading="lazy">' if v.get("photo") else "")
        cards.append(f'''<a class="rt-sale" href="{esc(v["url"] or "#")}" target="_blank" rel="noopener">
          <div class="rt-ph">{img}<span class="rt-tag {v["source"]}">{labels[v["source"]]}</span></div>
          <div class="rt-sb"><b>{esc(v["brand"])}</b><span>{esc(v["title"] or "")}</span>
          <div class="rt-sf"><em>{_eur(v["price"])}</em><small>vendue en {_days(v["days"])}</small></div></div></a>''')
    return '<div class="rt-feed">' + "".join(cards) + "</div>"


def render(cfg, brands, counts, pmin, include_big, secondary_html, primary_html="", head=None, sales=()):
    data = json.dumps(brands, ensure_ascii=False, default=str).replace("</", "<\\/")
    n = {k: sum(1 for b in brands if b["source"] == k) for k in SOURCES}
    n_all = len(brands) - n["exclue"]
    head = head or {}
    toggle = ('<a class="lk" href="/opportunities">Masquer les grandes marques</a>' if include_big else
              '<a class="lk" href="/opportunities?grandes=1">Afficher aussi les grandes marques</a>')
    return f"""<div class="opx">
    <div class="top"><div><h1>Opportunités</h1>
      <p class="sub">Les marques pointues qui se vendent, <b>absentes de tes filtres</b>, avec un prix médian
      d’au moins {pmin:.0f} €. {'Grandes marques incluses.' if include_big else 'Grandes marques exclues.'} {toggle}</p></div>
      <a class="btn" href="/filters/new">+ Créer un filtre</a></div>
    <div class="rt-kpis">
      <div class="rt-kpi"><span>Pépites confirmées</span><b>{head.get("pepites", n["pepite"])}</b>
        <small>{head.get("observation", n["observation"])} marques en observation</small></div>
      <div class="rt-kpi"><span>Ventes détectées · 7 j</span><b>{_num(head.get("ventes", 0))}</b>
        <small>pépites et collecte</small></div>
      <div class="rt-kpi"><span>Prix médian vendu · 7 j</span><b>{_eur(head.get("prix"))}</b><small>sur ces ventes</small></div>
      <div class="rt-kpi"><span>Requêtes économisées</span><b>{_num(head.get("economisees", 0))}</b>
        <small>{head.get("dressings", 0)} dressings lus · {head.get("vendeurs_gout", 0)} vendeurs de goût</small></div>
    </div>
    <section class="card rt-sec"><div class="rt-h"><h2>Pépites</h2>
      <p class="h2s">Marques pointues trouvées chez les vendeurs de tes marques de référence. Score sur 100, expliqué dans le détail.</p></div>
    <div class="op-tools">
      <div class="tabs" role="tablist" id="optabs">
        <button data-f="all" aria-selected="true">Toutes <span>{n_all}</span></button>
        <button data-f="pepite" aria-selected="false">Pépites <span>{n['pepite']}</span></button>
        <button data-f="collecte" aria-selected="false">Collecte <span>{n['collecte']}</span></button>
        <button data-f="observation" aria-selected="false">Observation <span>{n['observation']}</span></button>
        <button data-f="signal" aria-selected="false">Signaux <span>{n['signal']}</span></button>
        <button data-f="exclue" aria-selected="false" class="op-excl" title="Marques écartées par les filtres, avec la raison">Exclues <span>{n['exclue']}</span></button></div>
      <input id="opq" type="search" placeholder="Rechercher une marque…" aria-label="Rechercher une marque">
      <select id="opsort" aria-label="Trier"><option value="score">Meilleur score</option><option value="demand">Plus demandées</option>
        <option value="rarity">Plus rares</option><option value="price">Prix le plus haut</option><option value="speed">Vente la plus rapide</option></select>
      <label class="op-range">Prix médian ≥ <b id="oppv">{pmin:.0f} €</b>
        <input id="opp" type="range" min="{pmin:.0f}" max="200" step="5" value="{pmin:.0f}"></label>
    </div>
    <div class="op-cards" id="opcards"></div>
    <div class="empty" id="opempty" hidden>Aucune marque ne correspond. L’outil en cherche de nouvelles en continu :
      reviens plus tard ou élargis les critères.</div>
    <div class="op-grid">
      <div class="card op-map"><h2>Demande × rareté</h2>
        <p class="h2s">À droite : plus rare sur Vinted. En haut : se vend mieux. Clique un point pour voir la marque.</p>
        <div id="opmap"></div>
        <div class="op-legend"><span class="lg pepite">Pépite</span><span class="lg collecte">Collecte</span>
          <span class="lg observation">Observation</span><span class="lg signal">Signal</span></div></div>
      <div class="card op-detail" id="opdetail"><p class="h2s">Choisis une marque (carte ou point) pour voir le détail.</p></div>
    </div>
    <p class="foot">{esc(counts)}</p></section>
    <section class="card rt-sec"><div class="rt-h"><h2>Ventes récentes</h2>
      <p class="h2s">Chaque vente détectée ces 7 derniers jours, la plus récente d’abord.</p></div>
      {sales_feed(sales)}</section>
    {primary_html}
    {secondary_html}
<script>window.OP_DATA={data};</script><script>{JS}</script></div>"""


JS = r"""(()=>{
const D=window.OP_DATA||[],$=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const e=s=>(s??'').toString().replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const eur=x=>x==null?'—':Math.round(x).toLocaleString('fr-FR')+' €';
const pct=x=>x==null?'—':Math.round(x*100)+' %';
const days=x=>x==null?'—':(x<1?Math.max(1,Math.round(x*24))+' h':(Math.round(x*10)/10).toString().replace('.',',')+' j');
const num=x=>x==null?'—':Math.round(x).toLocaleString('fr-FR');
let F='all',Q='',S='score',PMIN=+($('#opp')?.value||0),SEL=null;
function visible(){return D.filter(b=>(F==='all'?b.source!=='exclue':b.source===F)&&(!Q||b.name.toLowerCase().includes(Q))
  &&(b.price==null||b.price>=PMIN)).sort((a,c)=>{
  const k={score:x=>x.score??-1,demand:x=>x.demand??x.rate??-1,rarity:x=>x.rarity??-1,price:x=>x.price??-1,speed:x=>x.days==null?-1e9:-x.days}[S];
  return k(c)-k(a);});}
function ring(v,cls){const r=22,C=2*Math.PI*r,f=v==null?0:Math.max(0,Math.min(1,v/100));
  return `<svg class="ring ${cls}" viewBox="0 0 56 56" aria-hidden="true"><circle cx="28" cy="28" r="${r}" class="rb"/>
  <circle cx="28" cy="28" r="${r}" class="rf" stroke-dasharray="${C*f} ${C}" transform="rotate(-90 28 28)"/>
  <text x="28" y="32" text-anchor="middle">${v==null?'…':v}</text></svg>`;}
function bar(v,label,val){const w=v==null?0:Math.max(3,Math.min(100,v*100));
  return `<div class="ob"><span>${label}</span><i><b style="width:${w}%"></b></i><em>${val}</em></div>`;}
function post(action,key,label,cls,confirmTxt){return `<form method="post" action="${action}"${confirmTxt?` onsubmit="return confirm('${e(confirmTxt)}')"`:''}>
  <input type="hidden" name="key" value="${e(key)}"><button class="btn ${cls}" type="submit">${label}</button></form>`;}
function viaLine(b){if(!b.pep)return '';
  const who=b.cooc_n?`Vendue par ${b.cooc_n} vendeur${b.cooc_n>1?'s':''} de goût`:(b.sellers?`Vendue par ${b.sellers} vendeurs`:'');
  const src=(b.via||[]).length?` · trouvée via vendeurs de ${e(b.via.join(', '))}`:'';
  return who||src?`<div class="ovia">${who}${src}</div>`:'';}
function comps(b,full){const L=(b.components||[]);if(!L.length)return '';
  if(!full)return `<div class="ocomp">${L.map(c=>`<span title="${e(c.detail)}">${e(c.label)} <b>${c.key==='rarete'?'+'+String(c.points).replace('.',','):Math.round(c.value*100)}</b></span>`).join('')}</div>`;
  return `<table class="ocomp-t"><tbody>${L.map(c=>`<tr><td>${e(c.label)}</td><td class="n">${c.weight==null?'':c.weight}</td>
   <td class="n"><b>${c.key==='rarete'?'+':''}${String(c.points).replace('.',',')}</b></td><td>${e(c.detail)}</td></tr>`).join('')}</tbody></table>
   <p class="h2s">Poids réglables dans config.json (pepite_poids). Colonne 2 : poids, colonne 3 : points apportés au score.</p>`;}
function feedback(b){if(!b.pep)return '';
  return `<div class="ofb">${post('/pepites/reference',b.key,'Ajouter aux références','')}${post('/pepites/rejeter',b.key,'Ce n’est pas une bonne marque','dan','Exclure '+b.name+' et baisser la note des vendeurs qui l’ont fait remonter ?')}</div>`;}
function excl(b){return `<article class="ocard exclue" data-k="${e(b.key)}" tabindex="0">
   <header><div><h3>${e(b.name)}</h3><span class="osrc exclue">${e(({non_reference:'Non référencée',boutique:'Boutique',generique:'Générique',rejetee:'Rejetée',contrefacon:'Contrefaçon / dropshipping'})[b.status]||'Exclue')}</span></div></header>
   <div class="onote">${e(b.reason||'')}</div>
   ${b.cooc_n?`<div class="ovia">Vendue par ${b.cooc_n} vendeur(s) de goût</div>`:''}
   <footer><a class="btn" href="${e(b.vinted)}" target="_blank" rel="noopener">Vinted ↗</a></footer></article>`;}
function card(b){if(b.source==='exclue')return excl(b);
  const price=b.price==null?'prix non fiable':`${eur(b.price)}<small>${b.price_kind==='affiché'?' affiché':' vendu'}</small>`;
  const extra=b.source==='observation'?`<div class="onote">${b.needed ? `Encore ${b.needed} annonce(s) à suivre pour atteindre le seuil de volume` : 'Les ventes rapides ou le niveau de prix restent insuffisants'}</div>`:
    b.source==='signal'?`<div class="onote">${e((b.types||[]).join(', '))} · aucune vente mesurée</div>`:'';
  return `<article class="ocard ${b.source}${SEL===b.key?' sel':''}" data-k="${e(b.key)}" tabindex="0">
   ${b.photo?`<div class="oph"><img src="${e(b.photo)}" alt="" loading="lazy"></div>`:''}
   <header><div><h3>${e(b.name)}</h3><span class="osrc ${b.source}" title="${e(b.source_help)}">${e(b.source_label)}</span></div>
   ${ring(b.score,b.source)}</header>
   ${bar(b.rate,'Vendues &lt; 7 j',b.rate==null?'—':pct(b.rate))}
   ${bar(b.rarity,'Rareté',b.supply==null?'offre ?':num(b.supply)+(b.supply_exact?'':' ≈')+' ann.')}
   <div class="ostats"><div><b>${price}</b><span>prix médian</span></div><div><b>${days(b.days)}</b><span>délai de vente</span></div>
   <div><b>${b.favs==null?'—':String(Math.round(b.favs*10)/10).replace('.',',')}</b><span>favoris / annonce</span></div></div>
   ${viaLine(b)}${comps(b,false)}${b.low_conf&&b.source==='pepite'?`<div class="onote lowc">Confiance faible : ${b.resolved} annonces résolues (moins de 40)</div>`:''}
   ${extra}${feedback(b)}
   <footer><a class="btn pri" href="${e(b.create)}">Créer le filtre</a><a class="btn" href="${e(b.vinted)}" target="_blank" rel="noopener">Vinted ↗</a></footer>
  </article>`;}
function map(list){
  const W=560,H=300,P=34,pts=list.filter(b=>b.rarity!=null&&(b.demand!=null||b.rate!=null));
  const x=v=>P+v*(W-2*P),y=v=>H-P-v*(H-2*P);
  let g=`<svg viewBox="0 0 ${W} ${H}" class="opsvg" role="img" aria-label="Demande selon la rareté">
   <rect x="${x(.5)}" y="${P}" width="${W-P-x(.5)}" height="${y(.5)-P}" class="zone"/>
   <text x="${W-P-6}" y="${P+16}" text-anchor="end" class="zt">rares et demandées</text>
   <line x1="${P}" y1="${H-P}" x2="${W-P}" y2="${H-P}" class="ax"/><line x1="${P}" y1="${P}" x2="${P}" y2="${H-P}" class="ax"/>
   <text x="${W/2}" y="${H-8}" text-anchor="middle" class="at">rareté →</text>
   <text x="12" y="${H/2}" text-anchor="middle" class="at" transform="rotate(-90 12 ${H/2})">demande →</text>`;
  for(const b of pts){const d=b.demand??b.rate,r=4+(b.confidence||0)/25;
   g+=`<g class="pt ${b.source}${SEL===b.key?' sel':''}" data-k="${e(b.key)}" tabindex="0"><circle cx="${x(b.rarity)}" cy="${y(d)}" r="${r}"/>
   <title>${e(b.name)} · ${pct(d)} vendues < 7 j · ${num(b.supply)} annonces</title></g>`;}
  if(!pts.length)g+=`<text x="${W/2}" y="${H/2}" text-anchor="middle" class="at">Aucune marque mesurée pour l’instant</text>`;
  return g+'</svg>';}
function detail(b){const el=$('#opdetail');if(!b){el.innerHTML='<p class="h2s">Choisis une marque (carte ou point) pour voir le détail.</p>';return;}
  const range=(b.price_low!=null&&b.price_high!=null)?`<div class="orange"><span>${eur(b.price_low)}</span><i><b></b></i><span>${eur(b.price_high)}</span></div>
   <p class="h2s">Fourchette des prix de vente (moitié centrale des ventes)</p>`:'';
  el.innerHTML=`<div class="odh"><h2>${e(b.name)}</h2><span class="osrc ${b.source}">${e(b.source_label)}</span></div>
   <p class="h2s">${e(b.source_help)}.</p>
   <div class="odk"><div><b>${b.score??'—'}</b><span>score /100</span></div><div><b>${pct(b.rate)}</b><span>vendues &lt; 7 j</span></div>
   <div><b>${days(b.days)}</b><span>délai médian</span></div><div><b>${b.price==null?'—':eur(b.price)}</b><span>prix médian ${b.price_kind||''}</span></div>
   <div><b>${num(b.supply)}${b.supply_exact===false?' ≈':''}</b><span>annonces sur Vinted</span></div><div><b>${b.confidence??'—'} %</b><span>confiance</span></div></div>
   ${range}
   <p class="h2s">${b.sold??0} vendue(s) sur ${b.observed??0} annonce(s) observée(s).${b.low_conf?' <b>Confiance faible</b> (moins de 40 annonces résolues).':''}</p>
   ${viaLine(b)}${b.source==='exclue'?`<p class="h2s"><b>Exclue :</b> ${e(b.reason||'')}</p>`:''}${comps(b,true)}${feedback(b)}
   <div class="formact"><a class="btn pri" href="${e(b.create)}">Créer le filtre</a><a class="btn" href="${e(b.vinted)}" target="_blank" rel="noopener">Voir sur Vinted ↗</a></div>`;}
function select(k){SEL=SEL===k?null:k;draw();detail(D.find(b=>b.key===SEL));
  const c=document.querySelector(`.ocard[data-k="${CSS.escape(k)}"]`);if(c&&SEL)c.scrollIntoView({block:'nearest',behavior:'smooth'});}
function draw(){const L=visible();$('#opcards').innerHTML=L.map(card).join('');$('#opempty').hidden=!!L.length;$('#opmap').innerHTML=map(L);
  $$('[data-k]').forEach(n=>{n.onclick=ev=>{if(ev.target.closest('a,button,form'))return;select(n.dataset.k);};
   n.onkeydown=ev=>{if(ev.key==='Enter'||ev.key===' '){ev.preventDefault();select(n.dataset.k);}};});}
$$('#optabs [data-f]').forEach(t=>t.onclick=()=>{F=t.dataset.f;$$('#optabs [data-f]').forEach(x=>x.setAttribute('aria-selected',x===t));draw();});
$$('.op-k').forEach(k=>k.onclick=()=>{const t=document.querySelector(`#optabs [data-f="${k.dataset.src}"]`);if(t)t.click();});
// Les contrôles peuvent être absents pendant une restauration de page.
// Une référence manquante ne doit pas empêcher toute la page de s'ouvrir.
const opq=$('#opq'), opsort=$('#opsort'), opp=$('#opp'), oppv=$('#oppv');
if(opq)opq.oninput=ev=>{Q=ev.target.value.toLowerCase().trim();draw();};
if(opsort)opsort.onchange=ev=>{S=ev.target.value;draw();};
if(opp)opp.oninput=ev=>{PMIN=+ev.target.value;if(oppv)oppv.textContent=PMIN+' €';draw();};
draw();})();"""


CSS = """
/* --- Opportunités : style clair, cartes arrondies, accent violet du thème --- */
.opx{--lime:var(--acc);--lime2:var(--acc2);--limei:var(--acci)}
.opx .card{border-radius:22px;border-color:#e6e8ee;box-shadow:0 1px 2px rgba(16,20,30,.04)}
.opx .btn.pri,.opx .ocard footer .btn.pri{background:var(--lime);border-color:var(--lime);color:var(--limei)!important}
.opx .btn.pri:hover{background:var(--lime2)}
.opx .ring .rf{stroke:var(--lime2)}.opx .ring.observation .rf{stroke:#f2c14e}
.opx .osrc.pepite{background:var(--lime);color:var(--limei)}
.rt-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin:0 0 22px}
.rt-kpi{background:var(--card);border:1px solid #e6e8ee;border-radius:22px;padding:20px 22px}
.rt-kpi span{font-size:12.5px;color:var(--mute)}.rt-kpi small{display:block;font-size:12px;color:var(--mute);margin-top:4px}
.rt-kpi b{display:block;font-size:30px;letter-spacing:-.03em;margin-top:6px;color:var(--ink);font-variant-numeric:tabular-nums}
.rt-kpi:first-child{background:var(--lime);border-color:var(--lime)}.rt-kpi:first-child *{color:var(--limei)!important}
.rt-sec{padding:26px 28px;margin-bottom:22px}.rt-h{margin-bottom:14px}.rt-h h2{font-size:21px;margin:0 0 4px}
.opx .op-cards{grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:18px}
.opx .ocard{border-radius:20px;padding:0 0 14px;overflow:hidden;gap:10px}
.opx .ocard>*:not(.oph){margin-left:16px;margin-right:16px}.opx .ocard>header{margin-top:14px}
.oph{height:190px;background:#eef0f4;overflow:hidden}.oph img{width:100%;height:100%;object-fit:cover;display:block}
.opx .ocard.pepite{background:var(--card);border:2px solid var(--lime)}
.rt-feed{display:grid;grid-auto-flow:column;grid-auto-columns:180px;gap:14px;overflow-x:auto;padding-bottom:6px}
.rt-sale{display:flex;flex-direction:column;border:1px solid #e6e8ee;border-radius:18px;overflow:hidden;text-decoration:none;
background:var(--card);transition:transform .15s}.rt-sale:hover{transform:translateY(-2px)}
.rt-ph{position:relative;height:200px;background:#eef0f4}.rt-ph img{width:100%;height:100%;object-fit:cover;display:block}
.rt-tag{position:absolute;left:8px;top:8px;font-size:10.5px;font-weight:700;border-radius:8px;padding:2px 7px;background:#fff;color:#333}
.rt-tag.pepite{background:var(--lime);color:var(--limei)}
.rt-sb{padding:10px 12px 12px;display:flex;flex-direction:column;gap:2px;min-width:0}
.rt-sb b{font-size:13.5px;color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rt-sb>span{font-size:11.5px;color:var(--mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rt-sf{display:flex;justify-content:space-between;align-items:baseline;margin-top:6px}
.rt-sf em{font-style:normal;font-weight:750;font-size:15px;color:var(--ink)}.rt-sf small{font-size:11px;color:var(--mute)}
.rt-niche{display:flex;gap:12px;align-items:center}
.rt-thumb{width:46px;height:46px;border-radius:12px;object-fit:cover;background:#eef0f4;display:inline-block;flex:none}
.rt-score{display:inline-block;min-width:38px;padding:4px 9px;border-radius:999px;background:var(--lime);color:var(--limei);font-weight:750}
@media(max-width:900px){.rt-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}
/* --- Opportunités : marques en cartes, carte demande × rareté --- */
.opk{grid-template-columns:repeat(5,minmax(0,1fr))}
.op-k{font:inherit;text-align:left;color:inherit;cursor:pointer}.op-k:hover{border-color:var(--line2)}
.op-grid{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(280px,1fr);gap:20px;margin-bottom:20px}
.op-grid .card{margin:0}
.opsvg{width:100%;height:auto;display:block}.opsvg .ax{stroke:#3a404d}.opsvg .at{fill:var(--mute);font-size:11px}
.opsvg .zone{fill:rgba(78,70,163,.05);stroke:rgba(78,70,163,.18);stroke-dasharray:4 4}.opsvg .zt{fill:var(--acc);font-size:11px}
.pt{cursor:pointer}.pt circle{stroke:#0b0d12;stroke-width:1.5;transition:r .15s}
.pt:hover circle,.pt:focus circle{stroke:#fff}.pt.sel circle{stroke:#fff;stroke-width:3}
.pt.pepite circle{fill:var(--acc)}.pt.collecte circle{fill:#43c22b}.pt.observation circle{fill:#f2c14e}.pt.signal circle{fill:#8fb0ff}
.op-legend{display:flex;gap:14px;font-size:11.5px;color:var(--mute);margin-top:6px}
.lg:before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px;vertical-align:middle}
.lg.pepite:before{background:var(--acc)}.lg.collecte:before{background:#43c22b}.lg.observation:before{background:#f2c14e}.lg.signal:before{background:#8fb0ff}
.op-detail .odh{display:flex;align-items:center;gap:10px;justify-content:space-between}.op-detail h2{font-size:20px}
.odk{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:12px 0}
.odk div{background:#13161d;border:1px solid var(--line);border-radius:10px;padding:9px 10px}
.odk b{display:block;font-size:16px;color:#fff;font-variant-numeric:tabular-nums}.odk span{font-size:11px;color:var(--mute)}
.orange{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--mute)}.orange i{flex:1;height:8px;border-radius:8px;background:#20242d;position:relative}
.orange i b{position:absolute;left:25%;right:25%;top:0;bottom:0;border-radius:8px;background:linear-gradient(90deg,#43c22b,var(--acc))}
#optabs{overflow-x:auto;max-width:100%;flex-wrap:nowrap}
.op-more{overflow-x:auto}
.op-tools{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 14px}
.op-tools input[type=search]{flex:1;min-width:200px;padding:10px 13px;font-size:14px}
.op-range{display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--mute)}.op-range b{color:#fff;min-width:44px}
.op-range input{accent-color:var(--acc);width:140px}
.op-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:14px;margin-bottom:22px}
.ocard{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:15px 16px;display:flex;flex-direction:column;gap:10px;
cursor:pointer;transition:transform .15s,border-color .15s,box-shadow .15s;animation:in .3s ease}
.ocard:hover{transform:translateY(-2px);border-color:var(--line2)}.ocard:focus-visible{outline:2px solid var(--acc)}
.ocard.sel{border-color:var(--acc);box-shadow:0 0 0 2px #334c20}
.ocard.pepite{background:linear-gradient(180deg,#1a2112,var(--card) 55%)}
.ocard header{display:flex;justify-content:space-between;gap:10px;align-items:flex-start}
.ocard h3{margin:0 0 5px;font-size:17px;color:#fff;letter-spacing:-.01em}
.osrc{font-size:10.5px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;border-radius:6px;padding:2px 7px;background:#20242d;color:var(--mute)}
.osrc.pepite{background:var(--acc);color:var(--acci)}.osrc.collecte{background:#1d2b12;color:#9ef01a}
.osrc.observation{background:#2e2714;color:var(--warn)}.osrc.signal{background:var(--bs);color:var(--blue)}
.ring{width:56px;height:56px;flex:none}.ring .rb{fill:none;stroke:#242832;stroke-width:6}
.ring .rf{fill:none;stroke-width:6;stroke-linecap:round;stroke:var(--acc)}.ring.collecte .rf{stroke:#43c22b}.ring.observation .rf{stroke:#f2c14e}
.ring.signal .rf{stroke:#8fb0ff}.ring text{fill:#fff;font-size:14px;font-weight:700}
.ob{display:grid;grid-template-columns:92px 1fr auto;gap:8px;align-items:center;font-size:11.5px;color:var(--mute)}
.ob i{height:6px;border-radius:6px;background:#242832;overflow:hidden}.ob i b{display:block;height:100%;border-radius:6px;background:var(--g)}
.ob em{font-style:normal;color:var(--ink);font-variant-numeric:tabular-nums}
.ostats{display:grid;grid-template-columns:repeat(3,1fr);gap:6px}.ostats div{background:#13161d;border-radius:9px;padding:7px 8px}
.ostats b{display:block;font-size:13.5px;color:#fff;white-space:nowrap}.ostats b small{font-size:10px;color:var(--mute);font-weight:500}
.ostats span{font-size:10.5px;color:var(--mute)}
.onote{font-size:11.5px;color:var(--mute);border-top:1px dashed var(--line2);padding-top:8px}
.onote.lowc{color:var(--warn)}
.ovia{font-size:11.5px;color:var(--ink)}
.ocomp{display:flex;flex-wrap:wrap;gap:4px}.ocomp span{font-size:10.5px;color:var(--mute);background:#13161d;border-radius:6px;padding:2px 6px}
.ocomp b{color:var(--ink);font-weight:650}
.ocomp-t{width:100%;font-size:12px;margin:8px 0}.ocomp-t td{padding:3px 6px;vertical-align:top}
.ofb{display:flex;gap:6px;flex-wrap:wrap}.ofb form{margin:0}.ofb .btn{font-size:11.5px;padding:5px 8px}
.ocard.exclue{opacity:.85}.osrc.exclue{background:#2b1d1d;color:var(--mute)}
#optabs .op-excl{opacity:.7}
.ocard footer{display:flex;gap:8px;margin-top:auto}.ocard footer .btn{flex:1;justify-content:center;font-size:12.5px;padding:8px}
.op-more{margin-top:8px}.op-more>summary{cursor:pointer;font-weight:650;color:#fff;padding:10px 0;list-style:none}
.op-more>summary::-webkit-details-marker{display:none}.op-more>summary:before{content:"▸ ";color:var(--mute)}
.op-more[open]>summary:before{content:"▾ "}
@media(max-width:1100px){.opk{grid-template-columns:repeat(3,minmax(0,1fr))}.op-grid{grid-template-columns:1fr}}
@media(max-width:640px){.opk{grid-template-columns:repeat(2,minmax(0,1fr))}.odk{grid-template-columns:repeat(2,1fr)}}
"""
