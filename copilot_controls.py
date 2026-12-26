"""Commandes locales du Copilote. Les questions ne modifient jamais les filtres."""
import re
from urllib.parse import urlencode

import copilot
import tracker

plain = copilot.plain
VIEWS = {
    "accueil": ("/", "Accueil"), "dashboard": ("/dashboard", "Carnet"),
    "stock": ("/dashboard?tab=stock", "Stock"), "ventes": ("/dashboard?tab=ventes", "Ventes"),
    "virements": ("/dashboard?tab=virements", "Virements"), "flux": ("/feed", "Flux direct"),
    "filtres": ("/filters", "Filtres"), "nouveau filtre": ("/filters/new", "Nouveau filtre"),
    "niches": ("/opportunities/niches", "Marques de niche"),
    "marques": ("/opportunities/marques", "Marques"), "categories": ("/opportunities/categories", "Catégories"),
    "scan": ("/opportunities/scan", "Scan"), "vendeurs": ("/opportunities/sellers", "Top vendeurs"),
    "pieces": ("/opportunities/sellers?vue=pieces", "Pièces"),
    "favoris": ("/opportunities/favorites", "Favoris"), "boost": ("/dashboard?tab=boost","Calculateur de boost"),
    "bilan mensuel": ("/dashboard?tab=bilan","Bilan mensuel"), "sauvegardes": ("/dashboard?tab=sauvegardes","Sauvegardes"),
    "reglages": ("/settings", "Réglages"), "securite": ("/securite", "Sécurité"),
    "achat auto": ("/purchase", "Achat automatique"),
}
ALIASES = {"flux direct":"flux", "direct":"flux", "carnet":"dashboard", "tableau de bord":"dashboard",
           "marques niches":"niches","marques de niche":"niches","top vendeurs":"vendeurs",
           "parametres":"reglages","opportunites":"niches","automatisation":"achat auto",
           "achat automatique":"achat auto","inventaire":"stock","bilan":"dashboard"}
OPEN = r"^(?:peux tu |tu peux |stp |vas y )?(?:ouvre|ouvrir|emmene|va|retourne|affiche|montre|amene|accede)(?: moi)? "
CHANGE = r"\b(desactive|coupe|mets? en pause|suspends|arrete|active|reactive|reprends|relance|remets en marche)\b"


def view(q):
    dest = re.sub(OPEN, "", q)
    if dest == q:
        return
    dest = re.sub(r"^(?:(?:au|sur|dans|a|la|le|l|les|ma|mes|mon|page|onglet|section|du|des|de) )+", "", dest)
    dest = dest.removesuffix(" stp")
    path = VIEWS.get(ALIASES.get(dest, dest))
    if path:
        return dict(message="Accès direct · "+path[1], navigate=path[0], topic="navigation")


def filters(con, cfg, q, previous, prior):
    follow = previous=="controle" and isinstance(prior.get("filter"),str)
    change = re.search(CHANGE, q)
    if q.endswith(" en pause") and "met" in q:
        change = re.search("en pause", q)
    if q in ("mes filtres","filtres","liste des filtres"):
        q="liste mes filtres"
    if not (follow and change) and not re.search(r"\bfiltres?\b",q):
        return
    if not (change or re.search(r"\b(ouvre|montre|affiche|liste|modifie|edite|retrouve|etat|statut|mes filtres actifs|mes filtres inactifs)\b",q)):
        return
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='trackers'").fetchone():
        return
    rows = con.execute("SELECT * FROM trackers WHERE "+tracker.FILTER_SQL+" ORDER BY name COLLATE NOCASE").fetchall()
    if not re.search(r"\bfiltre\b",q) and not change:
        if "inactifs" in q:
            rows=[r for r in rows if not r["active"]]
        elif "actifs" in q:
            rows=[r for r in rows if r["active"]]
        return dict(topic="liste",path="/filters",message=f"{len(rows)} filtres · {sum(bool(r['active']) for r in rows)} actifs\n"+
                    "\n".join(("● " if r["active"] else "○ ")+r["name"] for r in rows[:30]),
                    suggestions=["Ouvre le filtre "+r["name"] for r in rows[:3]])
    target = re.sub(OPEN,"",q)
    target = re.sub(CHANGE,"",target).replace("en pause","")
    target = " ".join(w for w in target.split() if w not in
                      "le la du filtre les filtres mes mon ce celui ci stp moi tu peux mets met modifie edite retrouve statut etat de".split())
    if not target and follow:
        target=plain(prior["filter"])
    matches=[r for r in rows if target and plain(r["name"])==target]
    if not matches and target:
        matches=[r for r in rows if target in plain(r["name"])]
    if len(matches)!=1:
        return dict(message="Quel filtre exactement ? Aucun changement effectué.",path="/filters",
                    suggestions=["Ouvre le filtre "+r["name"] for r in (matches or rows)[:4]])
    row=matches[0]
    name=row["name"]
    active=bool(row["active"])
    out=dict(topic="controle",context={"filter":name},edit=name,
             message=name+" · "+("actif" if active else "en pause")+(" · direct activé" if row["live"] else " · direct coupé"))
    if not change or re.search(r"\b(ne|pas|jamais|sans|si|sauf|pourquoi|comment|tous|tout)\b",q):
        out["suggestions"]=["Mets ce filtre en pause" if active else "Réactive ce filtre"]
        return out
    enable=change[0] in ("active","reactive","reprends","relance","remets en marche")
    if enable==active:
        out["message"]+=". Il est déjà dans cet état."
    elif enable and cfg.get("purchase_enabled"):
        out["message"]+=". L’achat automatique est activé. Vérifie les règles et réactive ce filtre depuis sa fiche."
    else:
        out["action"]=dict(name=name,active=enable,rev=row["rev"] or 1)
        out["message"]+=". Confirme pour "+("réactiver" if enable else "suspendre")+" la surveillance de ce filtre."
    return out


def apply_filter(con,cfg,data):
    """Commande explicite et idempotente. Une proposition périmée ne peut pas inverser l'état."""
    if not isinstance(data,dict) or not isinstance(data.get("name"),str) or type(data.get("active")) is not bool or type(data.get("rev")) is not int:
        return "Commande invalide.",400
    if data["active"] and cfg.get("purchase_enabled"):
        return "Vérifie les règles d’achat avant de réactiver ce filtre.",409
    cur=con.execute("""UPDATE trackers SET active=?,rev=coalesce(rev,1)+1,updated_at=?
        WHERE name=? AND coalesce(kind,'filter')='filter' AND coalesce(rev,1)=? AND coalesce(active,1)<>?""",
        (data["active"],tracker.iso(tracker.now()),data["name"],data["rev"],data["active"]))
    con.commit()
    if not cur.rowcount:
        return "Ce filtre a changé. Vérifie son état avant de réessayer.",409
    return data["name"]+(" · surveillance réactivée." if data["active"] else " · surveillance en pause."),200


def known_brand(con, text, *, conversation=False):
    """Cherche un seul libellé complet et non ambigu dans le référentiel du tracker."""
    import copilot_market as market
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='ref_labels'").fetchone():
        return
    ignored = set(("avec sans autre autres toutes tous taille neuf noir blanc gris rouge bleu vert rose vintage "
                   "cuir coton laine mode femme homme enfant hiver ete pour chez mon des sous marque marques "
                   "prix plafond budget euro euros bon bonne etat piece pieces article articles vente "
                   "acheter achat revendre vendre rapide cher marge profit benefice semaine "
                   "choix filtre filtres plus moins meilleur meilleure offre style quoi que quel quelle "
                   "faire dans cette comment choisir gain bas grand petit petite une les tres prendre").split())
    ignored.update(plain(k) for k in market.KINDS)
    ignored.update(plain(k)+"s" for k in market.KINDS)
    q=" "+plain(text)+" "
    # Dans une phrase, seules les positions qui peuvent indiquer une marque sont retenues.
    # Le référentiel contient aussi des mots courants comme « Qué » et « Avec ».
    triggers={"sans","chez","marque","acheter","sauf","plutot","du","de","sur"}
    triggers.update(plain(k) for k in market.KINDS)
    triggers.update(plain(k)+"s" for k in market.KINDS)
    hits={}
    for vid,name in con.execute("SELECT vid,name FROM ref_labels WHERE kind='brand' AND name IS NOT NULL"):
        b=plain(name)
        if len(b)>=3 and not b.isdigit() and b not in ignored and " "+b+" " in q:
            if conversation and not any(" "+term+" "+b+" " in q for term in triggers):
                continue
            hits.setdefault(b,[]).append((vid,name))
    if hits:
        longest=max(hits,key=len)
        if len(hits[longest])==1 and all(" "+b+" " in " "+longest+" " for b in hits):
            return hits[longest][0]


def draft(text,con=None):
    """Le texte libre reste une recherche modifiable tant que les critères ne sont pas validés."""
    q=plain(text)
    if not re.search(r"\b(cree|creer|prepare|fais|ajoute|nouveau)\b.*\bfiltre\b",q):
        return
    search=re.split(r"\bfiltre\b",text,flags=re.I)[-1].strip(" :?!")
    search=re.sub(r"^(?:(?:pour|sur|avec|de|les|des|du|un|une|la|le)\s+)+","",search,flags=re.I)
    price=re.search(r"(?:sous|moins de|max(?:imum)?|jusqu.?[àa]|[àa]|plafond|budget)\s*(\d{1,5})\s*(?:€|euros?)?(?:\s*max)?$|\b(\d{1,5})\s*(?:€|euros?)\s*(?:max)?$",search,re.I)
    params={}
    if price and price.start() and search[price.start()-1] not in ',.':
        params["niche_max"]=price[1] or price[2]
        search=search[:price.start()].strip()
    if not search:
        return dict(message="Indique la marque, le type de pièce et le prix maximum.",navigate="/filters/new")
    import copilot_market as market
    import niches
    brand=known_brand(con,search) if con is not None else None
    criteria=[]
    query=plain(search)
    if brand:
        params.update(brand_id=brand[0],niche_brand=brand[1])
        criteria.append(brand[1])
        query=re.sub(r"\b"+re.escape(plain(brand[1]))+r"\b","",query).strip()
    sex=re.findall(r"\b(homme|femme|enfant)s?\b",query)
    if len(sex)<=1:
        gender=sex[0] if sex else ""
        cats=[]
        for kind in sorted(market.KINDS,key=len,reverse=True):
            hit=re.search(r"\b"+re.escape(plain(kind))+r"s?\b",query)
            if hit:
                cats=niches.kind_catalogs(kind,gender)
                if niches.covers(kind,cats):
                    criteria.append(kind)
                    query=query[:hit.start()]+" "+query[hit.end():]
                break
        if gender:
            criteria.append(gender)
            query=re.sub(r"\b"+gender+r"s?\b","",query)
            cats=cats or [niches.ROOT_IDS[gender]]
        if cats:
            params["niche_catalog"]=",".join(cats)
    query=" ".join(w for w in query.split() if w not in ("pour","de","du","la","marque","des","les"))
    if not query and not brand:
        query=search
    params.update(discover=search[:60], niche_query=query)
    if query:
        criteria.append("Mots-clés « "+query+" »")
    if params.get("niche_max"):
        criteria.append("Prix vendeur maximal "+params["niche_max"]+" €")
    return dict(message="Filtre à vérifier · "+" · ".join(criteria)+". Rien n’est enregistré.",
                draft="/filters/new?"+urlencode(params))



def help_menu():
    return dict(topic="pilotage",message="Je peux chiffrer un achat, comparer tes ventes, trouver des pièces à surveiller et préparer tes filtres. Pour changer la surveillance, je te montre le filtre concerné et j’attends ton clic.",
                suggestions=["Quoi acheter avec 60 € ?","Mes filtres actifs","Mon bilan ce mois",
                             "Quels vendeurs suivre ?","Ouvre mon stock","Mes notifications sont-elles actives ?"])


def sellers(con):
    import vendeurs
    rows,total=vendeurs.ranking(con,min_sales=3,sort="ventes",limit=60)
    chosen=[]
    seen=set()
    for r in rows:
        key=plain(r["niche_brand"] or "")
        if not key or key in seen:
            continue
        seen.add(key)
        chosen.append(f"{r['login']} · {r['sales']} ventes détectées · {copilot.eur(r['avg'])} affichés en moyenne · marque dominante {r['niche_brand']}")
        if len(chosen)==3:
            break
    return dict(topic="vendeurs",navigate="/opportunities/sellers",
                message=f"{total} vendeurs avec au moins 3 ventes détectées sur 30 jours dans ta collecte. Une sélection par volume, avec des marques dominantes différentes.\n\n"+
                ("\n\n".join(chosen) or "Pas encore de profils avec une marque identifiable."))
