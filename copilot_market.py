"""Questions de demande. Le dialogue choisit les critères, le classement utilise les observations."""
from collections import Counter, defaultdict
from datetime import timedelta
from difflib import get_close_matches
import re
from statistics import median

import copilot
import marche
import tracker

SEASONS = {
    "hiver": {"doudoune","parka","pull","manteau","sweat","polaire","bottes","cardigan","gilet","bonnet","écharpe"},
    "ete": {"short","t-shirt","sandales","robe","maillot de bain","polo","débardeur","jupe"},
    "automne": {"veste","veste en cuir","blouson","pull","sweat","trench","cardigan","bottes","gilet"},
    "printemps": {"trench","veste","chemise","robe","cardigan","gilet","jupe","polo"},
}
KINDS = set.union(*SEASONS.values()) | {"jean","pantalon","sac","baskets","mocassins","blazer","chaussures"}
WORDS = {"marque","categorie","niche","meilleur","laquelle","lequel","hiver","printemps","automne","vendre","revendre"}


def normalize(q):
    words=[]
    for word in q.split():
        # Une relance très courte tolère deux lettres inversées, mais seulement
        # si elle ressemble à un pronom et qu’un classement précède la question.
        if len(q.split())<=3 and word.startswith(("la","le")) and 5<=len(word)<=10 and get_close_matches(word,["laquelle","lequel","lesquels","lesquelles"],cutoff=.61):
            word="laquelle"
        elif len(word)>=5 and word not in WORDS:
            match=get_close_matches(word,WORDS,n=1,cutoff=.85)
            if match:
                word=match[0]
        words.append(word)
    return " ".join(words)


def intent(q, previous, prior, forced=""):
    """Garder la sélection dans les relances, sans confondre ventes du carnet et marché."""
    q=normalize(q)
    q=re.sub(r"\b(?:griffes?|labels?)\b","marque",q)
    q=re.sub(r"\b(?:saison froide|grand froid|quand il fait froid)\b","hiver",q)
    q=re.sub(r"\b(?:partent|part|tourne|tournent|ecoulent|cartonnent|fonctionnent|performent)\b","vend",q)
    if re.search(r"\b(?:mes ventes|mes (?:meilleures? |meilleurs? )?marques?|mon carnet|mon stock|mes chiffres|mon bilan|j ai vendu|mes filtres|mon meilleur|mes meilleurs|mes categories?|chez moi|ma meilleure?|mon benefice|mes benefices|que j ai vendu|mes articles)\b",q):
        return
    if re.search(r"\b(?:photos?|rediger|ecrire|description|titre|reformule|achat auto|notifications?|ajouter|configurer|modifier|simulation|revente \d+|objectif|comment faire|comment calculer)\b",q):
        return
    old=prior if previous=="marche" else {}
    season=next((x for x in SEASONS if re.search(r"\b"+x+r"\b",q) and (x!="ete" or not re.search(r"\b(?:a|ont|ai) ete\b",q))),"")
    brand=bool(re.search(r"\bmarques?\b",q))
    category=bool(re.search(r"\b(?:categories?|types? de (?:vetements?|pieces?|produits?)|vetements?|pieces?|produits?)\b",q))
    niche=bool(re.search(r"\b(?:niches?|hors de mes recherches|peu connues?|confidentielles?)\b",q))
    broad=bool(re.search(r"\b(?:toutes marques|hors niche|sans niche|grand public|marche entier|en general|toutes les marques)\b",q))
    why=bool(re.search(r"\b(?:pourquoi|justifie|preuves?|explique|sur quoi|fiable|comment tu sais)\b",q))
    one=bool(re.search(r"\b(?:laquelle|lequel|choisis|une seule|un seul|la premiere|en premier|numero 1|tranche)\b",q))
    another=bool(re.search(r"\b(?:autre|suivant|suivante|deuxieme|alternative)\b",q))
    rank=bool(re.search(r"\b(?:meilleurs?|meilleures?|top|classement|plus rentable|vend|marchent|cartonne|perform|marche le mieux|ecoule|revendre|vendre|vendent|rotation|privilegier|cibl[er]+|conseilles|conseille|mieux|choisir|tendance|forte demande|recommande|miser|miserais|parte|surveiller|decouvrir)\b",q))
    kinds=sorted((k for k in KINDS if re.search(r"\b"+re.escape(copilot.plain(k))+r"s?\b",q)),key=len,reverse=True)
    if "veste en cuir" in kinds and "veste" in kinds:
        kinds.remove("veste")
    related=bool(old and (one or another or why or season or broad or niche or
                   re.search(r"\b(?:cette categorie|cette marque|en particulier|plus precis|le prix|quel prix|combien acheter|budget|avec \d+|moins de \d+|autres saisons|toutes saisons)\b",q)
                   or (kinds and len(q.split())<=6)))
    if not forced and not (category or brand or niche or season) and not related and len(kinds)<2 and re.search(r"\b(?:prix|estime|estimer|combien|vaut|acheter|j achete)\b",q):
        return
    if not (forced or related or len(kinds)>1 and re.search(r"\b(ou|entre|compare|vs|contre)\b",q) or niche or (rank and (category or brand or season or kinds))
            or ((category or brand) and (season or "en ce moment" in q))
            or re.search(r"\b(?:quoi (?:re)?vendre|que (?:re)?vendre|qu est ce qui (?:se vend|marche)|ca se vend le mieux)\b",q)):
        return
    if re.search(r"\b(?:trouve|cherche|montre|affiche)\b",q) and not (brand or category or niche or rank):
        return
    if not season and isinstance(old.get("season"),str) and old.get("season") in SEASONS and "toutes saisons" not in q:
        season=old["season"]
    scope=(niche or old.get("niche") is True) and not broad
    axis="brand" if brand else "category" if category or forced=="categories" or len(kinds)>1 else (
         old.get("axis") if old.get("axis") in ("brand","category") else "brand" if niche or forced=="marques_marche" or kinds else "category")
    if season and not brand and not kinds and not related:
        axis="category"
    if len(kinds)==1 and not category:
        axis="brand"
    if "cette categorie" in q and isinstance(old.get("kind"),str) and old.get("kind") in KINDS:
        kinds=[old["kind"]]
        axis="brand"
    elif not kinds and not category and related and isinstance(old.get("selected"),list):
        kinds=[k for k in old["selected"] if isinstance(k,str) and k in KINDS]
    focus=old.get("focus","") if related and (why or one or another or "prix" in q) else ""
    comparison=[]
    if related and not (season or kinds or broad or niche or brand or category) and isinstance(old.get("comparison"),list):
        comparison=[name for name in old["comparison"] if isinstance(name,str)][:6]
    return dict(axis=axis,season=season,niche=scope,selected=kinds,why=why,one=one or why or another,
                comparison=comparison,
                another=another,focus=focus,price=bool(re.search(r"\b(?:prix|combien acheter|plafond|budget|moins de)\b",q)))


def sample(con,cfg,state):
    """Le contrôle nommé st48 est effectué entre 48 et 72 h. Aucune vente déduite d'un retrait."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='mk_sample'").fetchone():
        return []
    axis=state["axis"]
    groups=defaultdict(list)
    now=tracker.now()
    for r in con.execute("""SELECT brand,kind,price,st48,seller_id FROM mk_sample
            WHERE first_seen BETWEEN ? AND ? AND st48 IN ('sold','active','reserved')""",
            (tracker.iso(now-timedelta(days=14)),tracker.iso(now-timedelta(hours=48)))):
        kind=r["kind"] or ""
        if state["season"] and kind not in SEASONS[state["season"]]:
            continue
        if state["selected"] and kind not in state["selected"]:
            continue
        key=(r["brand"] or "").strip() if axis=="brand" else kind
        if state.get("comparison") and copilot.plain(key) not in state["comparison"]:
            continue
        if key and copilot.plain(key) not in ("sans marque","autre","inconnu"):
            groups[key.casefold()].append(r)
    ranked=[]
    minimum=20 if axis=="brand" else max(20,marche.cfg_get(cfg,"categorie_echantillon_min"))
    for rows in groups.values():
        sales=[r for r in rows if r["st48"]=="sold"]
        sellers=Counter(r["seller_id"] for r in sales if r["seller_id"])
        n,k=len(rows),len(sales)
        if n<minimum or k<4 or len(sellers)<3 or max(sellers.values())>k/2:
            continue
        label=rows[0]["brand"].strip() if axis=="brand" else rows[0]["kind"]
        prices=[r["price"] for r in sales if r["price"] and r["price"]>0]
        kinds=Counter(r["kind"] for r in sales if r["kind"])
        ranked.append(dict(label=label,score=marche.wilson(k,n),n=n,k=k,sellers=len(sellers),
                           price=median(prices) if len(prices)>=5 else None,
                           kind=label if axis=="category" else kinds.most_common(1)[0][0] if kinds else ""))
    return sorted(ranked,key=lambda r:(-r["score"],-r["n"],r["label"]))


def line(r):
    rate=f"{100*r['k']/r['n']:.1f}".replace(".",",")
    return f"{r['label']} · {r['k']}/{r['n']} vendues ({rate} %) · {r['sellers']} vendeurs"


def respond(con,cfg,state):
    import server
    category=state["axis"]=="category"
    scope=state["niche"]
    season=state["season"]
    requested=state["selected"]
    labels=["Catégories" if category else "Marques"]
    if season:
        labels.append("été" if season=="ete" else season)
    if requested:
        labels.append(" / ".join(requested))
    if scope:
        labels.append("niches hors de tes filtres")
    ranked=sample(con,cfg,state) if category or not scope else []
    niches=[]
    if scope and con.execute("SELECT 1 FROM sqlite_master WHERE name='pep_brands'").fetchone():
        for r in server.niche_results(con,cfg):
            if r["stage"] not in ("confirmed","early") or not r["sold"]:
                continue
            if (season and r["type"] not in SEASONS[season]) or (requested and r["type"] not in requested):
                continue
            niches.append(r)
    lines=[]
    kind=focus=""
    chosen=None
    suggestions=["Pourquoi ce choix ?","Une autre piste"]
    if ranked:
        idx=next((i for i,r in enumerate(ranked) if r["label"]==state["focus"]),0)
        if state["another"]:
            idx+=1
        if idx>=len(ranked):
            lines.append("Plus d’autre résultat avec un suivi suffisant. Voici le premier du classement.")
            idx=0
        best=ranked[idx]
        focus,kind=best["label"],best["kind"]
        if scope:
            lines.append("Repère toutes marques confondues, faute de taux fiable pour les seules niches.")
        lines.append(("À privilégier dans l’échantillon · " if not idx else "Alternative · ")+line(best))
        if best["price"]:
            lines.append(f"Prix affiché médian des ventes observées · {copilot.eur(best['price'])}.")
        if not state["one"] or state["why"]:
            others=[line(r) for r in ranked if r!=best][:2]
            if others:
                lines.append("Pour comparer\n"+"\n".join(others))
        if state["why"]:
            lines.append("Je classe le taux de vente avec la borne basse de Wilson. Elle pénalise les petits échantillons. Je demande aussi au moins quatre ventes chez trois vendeurs distincts. Ces écarts ne prouvent pas qu’une marque dominera demain.")
        lines.append("Annonces repérées sur 14 jours, vérifiées après 48 à 72 h. Retraits et statuts inconnus exclus.")
        if category and not scope:
            suggestions.append("Quelles marques pour cette catégorie ?")
        if not category:
            suggestions.append("À quel prix acheter ?")
    elif not scope:
        lines.append("Échantillon insuffisant pour départager les résultats. Je n’ai pas de gagnant fiable avec ces critères.")
    if state.get("comparison"):
        missing=set(state["comparison"])-{copilot.plain(r["label"]) for r in ranked}
        if missing:
            lines.insert(0,"Comparaison incomplète. Suivi insuffisant pour "+", ".join(sorted(missing))+".")
    if state["selected"] and len(state["selected"])>1:
        missing=set(requested)-{r["label"] for r in ranked}
        if missing:
            lines.append("Suivi insuffisant pour comparer " + ", ".join(sorted(missing))+".")
    if scope:
        matching=[r for r in niches if not kind or r["type"]==kind]
        if not matching and kind:
            lines.append(f"Aucune niche assez documentée en {kind}.")
        if matching:
            idx=next((i for i,r in enumerate(matching) if r["name"]==state["focus"]),0)
            if state["another"] and not ranked:
                idx+=1
            if idx>=len(matching):
                lines.append("Je n’ai pas d’autre piste comparable.")
                idx=0
            chosen=matching[idx]
            if not ranked:
                focus,kind=chosen["name"],chosen["type"]
            if chosen["stage"]=="confirmed":
                lines.append(f"Niche confirmée · {chosen['name']} · {chosen['sold']}/{chosen['closed']} ventes détectées sous 48 h.")
            else:
                lines.append(f"Piste à vérifier · {chosen['name']} · {chosen['sold']} ventes rapides détectées parmi {chosen['closed']} annonces vues sur 7 jours. Suivi encore incomplet, aucun taux confirmé.")
            lines.append("Prix affiché médian · "+copilot.eur(chosen["price"])+". " + (
                "Plafond simulé avec tes frais · "+copilot.eur(chosen["buy"])+"." if chosen["buy"] else "Pas de plafond d’achat fiable."))
            if state["why"]:
                lines.append("Les favoris seuls ne comptent pas. Une piste doit avoir des ventes rapides chez plusieurs vendeurs. Les annonces encore trop récentes empêchent de conclure.")
        elif not ranked:
            lines.append("Aucune niche avec des ventes rapides chez plusieurs vendeurs pour ces critères.")
        suggestions.append("Toutes marques confondues")
    else:
        suggestions.append("Et dans les niches ?")
        if state["price"]:
            if ranked and not category:
                pieces=server.pieces(con,cfg,brand=focus)
                comparable=next((r for r in pieces if r["type"]==kind and r["buy"] and copilot.plain(r["brand"])==copilot.plain(focus)),None)
                if comparable:
                    chosen=comparable
                    lines.insert(0,f"{chosen['name']} · plafond simulé {copilot.eur(chosen['buy'])} avant frais, avec tes réglages. Médiane affichée {copilot.eur(chosen['price'])} sur {chosen['sold']} ventes détectées en 30 jours chez {chosen['sellers']} vendeurs. Prix négociés inconnus.")
                else:
                    lines.insert(0,f"Pas assez de ventes comparables et stables pour fixer un plafond sur {focus} · {kind}.")
            else:
                lines.insert(0,"Un taux de vente global ne suffit pas pour fixer un plafond. Précise la marque et le type de pièce.")
    if season:
        lines.append("Sélection de pièces de saison, d’après les observations récentes. Pas de prévision saisonnière.")
    context={k:state[k] for k in ("axis","niche","season","selected","comparison")}
    context.update(kind=kind,focus=focus)
    out=dict(topic="marche",message=" · ".join(labels)+"\n\n"+"\n\n".join(lines),context=context,
             suggestions=suggestions if focus else ["Meilleure catégorie toutes saisons","Meilleure marque en ce moment"],
             path="/opportunities/niches" if scope else "/opportunities/categories" if category else "/opportunities/marques")
    if state["one"] and not state["why"] and ranked and not state["another"] and not state["comparison"] and not state["price"]:
        out["message"]=line(best)+" au contrôle à 48–72 h."
        if category and scope:
            out["message"]+=" Ce taux porte sur toutes les marques."
        if chosen:
            out["message"]+="\n\n"+next(t for t in lines if t.startswith(("Piste à vérifier","Niche confirmée")))
        elif scope:
            out["message"]+=" Aucun signal de niche suffisamment suivi pour cette catégorie."
    if chosen and chosen.get("create"):
        out["draft"]=chosen["create"]
    return out


def compare_brands(con,q):
    """Limiter une comparaison explicite aux marques nommées, sans inventer le second terme."""
    if not re.search(r"\b(?:entre|compare|versus|vs|ou|contre)\b",q):
        return
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='mk_sample'").fetchone():
        return
    names={copilot.plain(r[0]) for r in con.execute("SELECT DISTINCT brand FROM mk_sample WHERE brand IS NOT NULL")}
    remaining=" "+q+" "
    selected=[]
    for name in sorted(names,key=len,reverse=True):
        if len(name)>2 and " "+name+" " in remaining:
            selected.append(name)
            remaining=remaining.replace(" "+name+" "," ")
    if len(selected)>=2:
        state=intent(q,"",{},forced="marques_marche")
        if state:
            state.update(axis="brand",comparison=selected,niche=False)
            return state
