"""Recherche locale de pièces. Les montants sont calculés en centimes et les choix sont revalidés à chaque tour."""
from decimal import Decimal
import re

import copilot
import copilot_market as market
import market_sales
import niches
import pilotage as p

plain = copilot.plain
REQUEST = re.compile(r"\b(?:quoi (?:acheter|chiner|prendre|sourcer|chercher|cibler|surveiller|revendre)|que (?:me conseilles tu|dois je|devrais je|je dois|j achete|prendre|faut il) (?:d |a )?(?:acheter|prendre|chiner|sourcer)|(?:acheter|prendre|chiner|sourcer|trouver|denicher|degoter|chercher) (?:quoi|pour (?:re)?vendre)|(?:j achete|je prends|je chine|je source) quoi|(?:quel|quels|quelle|quelles) (?:articles?|produits?|pieces?|fringues?|vetements?) (?:acheter|chiner|sourcer|viser)|plan d achat|pistes? d achat|ou investir|sur quoi (?:miser|investir|partir)|idees? d achat)\b")
FOLLOW = re.compile(r"\b(?:pourquoi|chez|vite|delai|vitesse|rotation|laquelle|lequel|autre|suivant|suivante|premier|premiere|deuxieme|seconde|troisieme|filtre|moins cher|plus rentable|rapide|malin|calcul|detaille|explique|marge|budget|plafond|combien|prix|homme|femme|enfant|tous publics|toutes marques|hors de mes filtres|uniquement|seulement|montre les annonces|dans le flux|exclu[rs]|sans|encore|plus de choix|les trois)\b")
OTHER = re.compile(r"\b(?:mes ventes|mon (?:bilan|ca|stock|chiffre|benefice|profit|dressing)|mes chiffres|mes benefices|mon objectif|j ai vendu|j ai achete|chiffre d affaires|comment faire|mes filtres actifs|notifications?|redige|simule|simulation|virements?|reglages|photos?|mes marques|achete a ma place|envoie|commande|mes priorites|ma situation|combien j ai|j ai gagne|meilleure? (?:categorie|marque)|achat \d+ revente|je revends \d+|je vends \d+)\b")
MARGIN = r"(?:marge|benefices?|benef|profit|gain|gagner|degager)"
AMOUNT = re.compile(r"(?<![\w.,])(?:\d{1,3}(?:[ \u202f\xa0]\d{3})+|\d+)(?:[,.]\d{1,2})?(?![\d.,]\d)")
DEFAULTS = dict(budget=0,margin=0,kind="",sex="",season="",brand="",order="recent",excluded="",scope="niche",basket=False)
BASKET = re.compile(r"\b(?:au total|en tout|budget (?:global|total)|enveloppe|pour (?:me lancer|commencer|debuter)|je fais quoi avec|fructifier|repartir|repartis|panier|plusieurs pieces)\b")
COMPARE = re.compile(r"\b(?:compare|comparer|entre (?:les|ces)|des (?:deux|trois)|la plus rentable|le plus rentable|la moins chere|le moins cher|la plus rapide|se vend le (?:mieux|plus vite)|le plus de marge)\b")


def is_request(q,previous):
    funds=bool(re.search(r"\b(?:j ai|avec|budget|placer|enveloppe|il me reste|je dispose)\b",q))
    if funds and re.search(r"\b(?:placer|investir|bascule|faire un flip|flipper|fructifier|sourcer|tu partirais sur quoi|je fais quoi avec|se positionner)\b",q):
        return True
    if funds and re.search(r"\b(?:commencer|me lancer|debuter|demarrer|me positionner)\b",q) and not re.search(r"\b(?:photos?|annonce|titre|description|objectif|benefices?|j ai vendu|j ai gagne|mon stock)\b",q):
        return True
    if OTHER.search(q) or q.startswith(("achete ","commande ","passe commande ")):
        return False
    if re.search(r"\b(?:tu|je|on) (?:me )?(?:denicherais|denicherait|deniche|prendrais|acheterais|chinerais|prends|achete|conseilles|conseille|sourcerais) quoi\b",q) and not re.search(r"\b(?:photos|stock|mon|ma|mes|description|titre|negocier)\b",q):
        return True
    if REQUEST.search(q) or re.search(r"\b(?:acheter|chiner|sourcer|investir|revendre|revente|pepite|pepites)\b",q) and re.search(r"\b(?:cette semain[e]?|en ce moment|budget|avec \d+|je peux|je devrais|tu acheterais|tu me conseilles|tu prendrais|tu me recommandes)\b",q):
        return True
    if BASKET.search(q) and re.search(r"\b(?:achats?|acheter|chiner|investir|sourcer|revendre|budget|repartis|repartir)\b",q):
        return True
    if previous=="pistes":
        if BASKET.search(q) or COMPARE.search(q):
            return True
        if re.search(r"\b(?:je l ai|je le touche|il me le fait|je l achete|je le prends|je la prends|offre|propose|je peux l avoir|je la touche|j en trouve|a combien|ce prix|si je le paie|si je paie|je negocie|a ce tarif)\b",q):
            return True
        if re.search(r"\b(?:creer?|fais|prepare|ajoute)\b.*\bfiltre (?:pour|sur|avec|de) (?!cette|ce |celle|celui|la premiere|la deuxieme|la troisieme)",q):
            return False
        return bool(FOLLOW.search(q) or re.search(r"^(?:(?:et|avec|pour|plutot|a|sous|max|ok|la|le|moins de) )*(?:\d+|une autre|celui la|celle la|toutes categories|en hiver|en ete)\b",q)
                    or any(re.search(r"\b"+re.escape(plain(k))+r"s?\b",q) for k in market.KINDS))
    return False


def spoken_money(text):
    """Transcriptions françaises courantes, uniquement dans les demandes de sourcing."""
    words={w:i for i,w in enumerate("zero un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize".split())}
    for base,s in ((20,"vingt"),(30,"trente"),(40,"quarante"),(50,"cinquante"),(60,"soixante"),(80,"quatre vingt")):
        words[s]=base
        for w,n in list(words.items()):
            if 1<=n<=(16 if base in (60,80) else 9):
                words[s+(" et " if n in (1,11) and base!=80 else " ")+w]=base+n
    words.update({"cent":100,"deux cents":200,"trois cents":300,"cinq cents":500,"mille":1000,
                  "une cinquantaine":50,"une centaine":100,"une trentaine":30,"une vingtaine":20})
    # Préserver les centimes saisis et les symboles monétaires.
    s=re.sub(r"(?<=[a-z])-(?=[a-z])"," ",text.lower())
    pattern=r"\b("+"|".join(sorted(words,key=len,reverse=True))+r")(?=\s*(?:d[e’']?\s*)?(?:€|euros?\b|balles\b|budget\b|marge\b|benef\b))"
    def convert(m):
        if m[1]=="un" and not re.match(r"\s*(?:€|euros?\b)",s[m.end():]):
            return m[1]
        return str(words[m[1]])
    return re.sub(pattern,convert,s)


def amounts(text):
    """Distingue le coût tout compris du gain visé sans attribuer un montant ambigu."""
    if re.search(r"[$£%]|\b(?:dollars?|usd|chf|gbp|pour cent)\b|[-−]\s*\d",text,re.I):
        raise ValueError("Donne ton budget et ta marge minimum en euros, par exemple « 80 € de budget et 25 € de marge ».")
    text=spoken_money(text)
    amounts={}
    for m in AMOUNT.finditer(text):
        before=plain(text[:m.start()])
        tail=re.split(r"[,;!?]",text[m.end():],maxsplit=1)[0]
        after=re.sub(r"^(?:euros?|balles?)\b *","",plain(tail))
        if re.match(r"(?:jours?|semaines?|mois|heures?|ans|pieces?|articles?|filtres?|pistes?)\b",after):
            continue
        if before.endswith(("numero","piste","choix","filtre","option","la","le")) and m[0] in ("1","2","3"):
            continue
        value=int(Decimal("".join(m[0].split()).replace(",","."))*100)
        if after.startswith("k ") or after=="k":
            value*=1000
        suffix=re.match(r"(?:(?:de|du|en|minimum|min|net|nets) )*("+MARGIN+r"|budget|plafond)\b",after)
        profit=bool(re.search(r"\b"+MARGIN+r"(?: (?:de|d au moins|minimum|minimale|min|visee|a|au moins|au minimum|nette))*$",before))
        if suffix:
            profit=suffix[1] not in ("budget","plafond")
        k="margin" if profit else "budget"
        if k in amounts or not 0<value<=100000000:
            raise ValueError("Précise un budget par pièce et, si tu veux, une marge minimum en euros.")
        amounts[k]=value
    return amounts


def criteria(text,previous,prior):
    state=DEFAULTS.copy()
    if previous=="pistes":
        for key,default in DEFAULTS.items():
            value=prior.get(key)
            if type(value) is type(default) and (0<=value<=100000000 if isinstance(value,int) else len(value)<100):
                state[key]=value
    q=plain(text)
    state.update(amounts(text))
    if BASKET.search(q):
        state["basket"]=True
    if "par piece" in q or "par article" in q:
        state["basket"]=False
    if "sans budget" in q or "sans plafond" in q:
        state.update(budget=0,basket=False)
    if "sans marge" in q:
        state["margin"]=0
    for key,options in (("season",market.SEASONS),("sex",("homme","femme","enfant")),("kind",market.KINDS)):
        for opt in sorted(options,key=len,reverse=True):
            if re.search(r"\b"+re.escape(plain(opt))+r"s?\b",q):
                state[key]=opt
                break
    if "toutes categories" in q:
        state["kind"]=""
    if "tous publics" in q:
        state["sex"]=""
    if "toutes saisons" in q:
        state["season"]=""
    if re.search(r"\b(?:rentable|gros benefice|meilleure marge|plus de marge)\b",q):
        state["order"]="gain"
    elif re.search(r"\b(?:moins cher|petit budget|moins chere)\b",q):
        state["order"]="cost"
    elif re.search(r"\b(?:vite|rapide|rapidement|rotation|cette semain[e]?)\b",q):
        state["order"]="recent"
    if "toutes marques" in q:
        state.update(scope="all",brand="",excluded="")
    if "niche" in q or "hors de mes filtres" in q:
        state.update(scope="niche",brand="")
    return state


def priced(row,state,cfg):
    """Le plafond du filtre est un prix vendeur, distinct du budget livraison comprise."""
    if not row.get("buy") or not row["stable"] or not row["diverse"] or row["sold"]<5 or not row["recent"]:
        return
    if state["sex"] and state["sex"]!=row["sex"]:
        return
    if state["kind"] and not row["type"].startswith(state["kind"]):
        return
    if state["season"] and row["type"] not in market.SEASONS.get(state["season"],()):
        return
    if state["brand"] and plain(row["brand"])!=state["brand"]:
        return
    if state["excluded"] and state["excluded"] in plain(row["brand"]):
        return
    floor=p.cents(row["floor"])
    cap=min(state["budget"] or floor, floor-state["margin"], p.ceilings(floor,cfg)[0])
    lo,hi=0,int(row["buy"])
    while lo<hi:
        mid=(lo+hi+1)//2
        if p.cost(dict(currency="EUR",price=mid),cfg)<=cap:
            lo=mid
        else:
            hi=mid-1
    # Éviter les pseudo-bonnes affaires qui supposeraient un vendeur à une fraction du plafond habituel.
    if not lo or lo*2<int(row["buy"]):
        return
    paid=p.cost(dict(currency="EUR",price=lo),cfg)
    return dict(row,buy=lo,paid=paid,gain=floor-paid)


def candidates(con,cfg,state):
    import server
    if state["brand"]:
        rows=server.pieces(con,cfg,brand=state["brand"])
    elif state["scope"]=="all":
        rows=market_sales.pieces(con,cfg,(),())
    else:
        rows=server.pieces(con,cfg)
    return [pick for r in rows if (pick:=priced(r,state,cfg))]


def source(con,cfg,text,previous,prior):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='items'").fetchone():
        return dict(message="La collecte locale n’a pas encore de ventes à comparer.",path="/feed")
    q=plain(text)
    offer=None
    retry=prior.get("offer") and re.fullmatch(r"(?:et |a |pour |plutot )*\d+(?: \d{1,2})?(?: euros?)?",q)
    if previous=="pistes" and prior.get("focus") and (retry or re.search(r"\b(?:je l ai|je le touche|il me le fait|je l achete|je le prends|je la prends|offre|propose|je peux l avoir|je la touche|j en trouve|si je le paie|si je paie|je negocie|a ce tarif)\b",q)):
        import coach
        offer=coach.amount(spoken_money(text))
        if not offer or re.search(r"[-−]\s*\d",text):
            return dict(message="Quel prix vendeur en euros veux-tu tester pour cette pièce ?",topic="pistes",context=dict(prior,offer=True))
    try:
        state=criteria("" if offer else text,previous,prior)
    except ValueError as e:
        return dict(message=str(e),topic="pistes",context=prior if previous=="pistes" else {})
    if not offer and (state["kind"] or re.search(r"\b(?:sur|chez|sans|acheter|sauf|plutot|de|du|marque)\b",q)):
        import copilot_controls
        named=copilot_controls.known_brand(con,q,conversation=True)
        if named:
            brand=plain(named[1])
            if re.search(r"\b(?:sauf|sans) "+re.escape(brand)+r"\b",q):
                state.update(excluded=brand,brand="")
            else:
                state.update(brand=brand,excluded="")
        elif "chez " in q or "marque " in q:
            return dict(message="Je ne reconnais pas une marque unique dans cette demande. Précise son nom, par exemple « chez Moncler ».",topic="pistes",context=state)
    if state["basket"] and not state["budget"]:
        return dict(message="De combien disposes-tu au total pour tes achats, en euros ?",topic="pistes",context=state)
    rows=candidates(con,cfg,state)
    stats=market.sample(con,cfg,dict(axis="category",season="",selected=[]))
    rates={x["label"]:x for x in stats}
    def rank(r):
        speed=rates.get(r["type"],{}).get("score",0)
        first={"gain":r["gain"],"cost":-r["paid"]}.get(state["order"],speed)
        return first,r["recent"],r["sellers"],r["gain"],r["name"]
    rows.sort(key=rank,reverse=True)
    label=[state["brand"] or ("Hors de tes filtres" if state["scope"]=="niche" else "Marques suivies incluses")]
    label.extend(state[k] for k in ("kind","sex","season") if state[k])
    if state["excluded"]:
        label.append("sans "+state["excluded"])
    if state["budget"]:
        label.append(p.money(state["budget"])+(" au total" if state["basket"] else " max par pièce")+", frais configurés inclus")
    if state["margin"]:
        label.append(p.money(state["margin"])+" de marge minimum")
    out=dict(topic="pistes",context=state,path="/opportunities/sellers?vue=pieces")
    if not rows:
        out.update(message=" · ".join(label)+"\n\nAucune piste assez étayée. Je cherche au moins 5 ventes sur 30 jours, dont une sur 7 jours, chez 3 vendeurs ou plus avec des prix cohérents. Je vérifie aussi les frais et la marge. J’écarte les pistes qui exigeraient de payer moins de la moitié du plafond habituel.",
                   suggestions=["Toutes catégories","Toutes marques","Sans plafond","Voir le flux direct"])
        return out
    # Une relance par numéro désigne la pièce montrée, même si les données changent.
    options=prior.get("options") if previous=="pistes" else None
    options=options if isinstance(options,list) and all(isinstance(s,str) for s in options) else []
    focus=prior.get("focus") if options else ""
    select=re.search(r"\b(premiere?|premier|deuxieme|seconde?|troisieme|(?:piste|numero|option|la|le) [123])\b",q)
    compare=bool(COMPARE.search(q) and len(options)>=2 and not offer)
    target=focus if offer else ""
    if compare:
        # Comparer la liste vue, jamais un nouveau classement du marché.
        by_name={r["name"]:r for r in rows}
        if len(options)>3 or any(name not in by_name for name in options):
            return dict(out,message="La sélection a changé. Redemande les pistes pour comparer les prix actuels.",suggestions=["Plus de choix"])
        rows=[by_name[name] for name in options]
        if state["basket"] and sum(r["paid"] for r in rows)>state["budget"]:
            return dict(out,message="Ces pièces dépassent ensemble le budget actuel. Je peux refaire la sélection dans cette enveloppe.",suggestions=["Plus de choix"])
        if re.search(r"\b(?:rentable|marge|profit|benefice|rapporte)\b",q):
            state["order"]="gain"
        elif "cher" in q or "cout" in q:
            state["order"]="cost"
        else:
            state["order"]="recent"
    elif select:
        s=select[0]
        index=0 if s.startswith("prem") else 1 if s.startswith(("deux","sec")) else 2 if s.startswith("trois") else int(s[-1])-1
        if index>=len(options):
            return dict(out,message="Cette option ne figure pas dans la sélection. Demande-moi les pistes disponibles.",context=prior)
        target=options[index]
    elif re.search(r"\b(?:autre|suivant|suivante|encore)\b",q) and options:
        pos=next((i for i,r in enumerate(rows) if r["name"]==focus),-1)
        if pos+1>=len(rows):
            return dict(out,message="Tu as parcouru toutes les pistes compatibles.",context=prior,suggestions=["La première","Toutes marques"])
        target=rows[pos+1]["name"]
    elif re.search(r"\b(?:pourquoi|vite|vitesse|delai|rotation|explique|filtre|calcul|celle la|celui la|cette piste|detaille|dans le flux)\b",q) and options:
        target=focus
    shown=rows[:3]
    if state["basket"] and not target and not compare:
        rest=state["budget"]
        shown=[]
        for r in rows:
            if r["paid"]<=rest and not any(x["brand"]==r["brand"] for x in shown):
                shown.append(r)
                rest-=r["paid"]
                if len(shown)==3:
                    break
    if target:
        chosen=next((r for r in rows if r["name"]==target),None)
        if not chosen:
            return dict(out,message="La pièce choisie ne remplit plus ces critères. Aucun filtre préparé.",suggestions=["Plus de choix"])
        shown=[chosen]
    chosen=max(shown,key=rank) if compare else shown[0]
    state.update(focus=chosen["name"],options=options if target else [r["name"] for r in shown])
    cards=[]
    for r in shown:
        stat=rates.get(r["type"])
        demand=(f"Catégorie · {stat['k']}/{stat['n']} ventes à 48–72 h, toutes marques" if stat else "Vitesse de vente non établie")
        cards.append(dict(name=r["name"],price=p.money(100*r["buy"]),cost=p.money(r["paid"]),
                         floor=p.money(p.cents(r["floor"])),margin=p.money(r["gain"]),
                         evidence=f"{r['sold']} ventes sur 30 j · {r['sellers']} vendeurs · {r['recent']} ventes sur 7 j. {demand}.",
                         draft=niches.links(r)[0]))
    order={"gain":"Marge simulée la plus élevée","cost":"Coût le plus bas"}.get(state["order"],"Priorité aux catégories avec une rotation mesurée, puis aux ventes récentes")
    intro=("Filtre prêt à vérifier" if "filtre" in q else "Piste retenue" if target else order)
    if not target and len(shown)>1:
        intro="Je surveillerais d’abord "+chosen["name"]+". "+intro
    if compare:
        reason={"gain":"la marge en euros","cost":"le coût le plus bas"}.get(state["order"],"la rotation de la catégorie et les ventes récentes")
        intro="Parmi ces pièces, je retiens "+chosen["name"]+" pour "+reason+"."
        if state["order"]=="recent" and not all(r["type"] in rates for r in shown):
            intro+=" Impossible de comparer précisément les délais de vente."
    if state["basket"] and not target:
        total=sum(r["paid"] for r in shown)
        gain=sum(r["gain"] for r in shown)
        port="" if cfg.get("niche_livraison_eur") else " hors port"
        intro=(f"Un exemplaire de chaque · coût {p.money(total)}{port} · reste {p.money(state['budget']-total)}. "
               f"Marge simulée si tout se vend au prix prudent · {p.money(gain)}.\n"+intro)
    suggestions=["Pourquoi ce choix ?","Une autre piste","Et dans le flux ?","Prépare le filtre"]
    if len(shown)>1:
        suggestions.insert(0,"La plus rentable ?")
    chosen_card=cards[shown.index(chosen)]
    out.update(message=intro+" · "+" · ".join(label),cards=cards,draft=chosen_card["draft"],suggestions=suggestions)
    if re.search(r"\b(?:pourquoi|calcul|explique|detaille|prix|combien)\b",q):
        out["message"]+=("\n\n"+chosen["name"]+" · médiane affichée "+copilot.eur(chosen["price"])+
            ". Je retiens le quartile bas à "+chosen_card["floor"]+" et je retire "+chosen_card["cost"]+
            " de coût estimé. La marge simulée est de "+chosen_card["margin"]+". Le plafond tient compte de tes réglages de prudence.")
    if re.search(r"\b(?:vite|delai|vitesse|rotation)\b",q):
        stat=rates.get(chosen["type"])
        out["message"]+="\n\n"+chosen["name"]+" · "+(
            f"{stat['k']} ventes détectées sur {stat['n']} annonces contrôlées à 48–72 h pour la catégorie. Ce taux ne mesure pas la vitesse de cette marque."
            if stat else "Je ne peux pas mesurer la vitesse de cette pièce. Le nombre d’exemplaires vendus seul ne suffit pas.")
    if offer:
        paid=p.cost(dict(currency="EUR",price=Decimal(offer)/100),cfg)
        gain=p.cents(chosen["floor"])-paid
        state["offer"]=True
        cards[0].update(price=p.money(offer),cost=p.money(paid),margin=p.money(gain),offer=True)
        verdict=("Dans le plafond simulé." if offer<=chosen["buy"]*100 else
                 "Au-dessus du plafond de "+p.money(chosen["buy"]*100)+".")
        out["message"]=(f"{chosen['name']} · offre de {p.money(offer)}. {verdict}\n"
                        f"Coût estimé {p.money(paid)} pour une revente prudente à {cards[0]['floor']}. "
                        f"{'Marge' if gain>=0 else 'Perte'} simulée de {p.money(abs(gain))}. Aucune offre envoyée.")
    if "flux" in q or "montre les annonces" in q:
        stream=p.stream(con,cfg)
        matches=[r for r in stream if plain(r["brand"])==plain(chosen["brand"]) and r["kind"]==chosen["type"]
                 and r["paid"]<=chosen["paid"] and r["price"]<=100*chosen["buy"] and r["url"]
                 and (not chosen["detail"] or plain(chosen["detail"])==plain(r["model"]))]
        out["message"]+=f"\n\n{len(matches)} annonce(s) de même marque et type sous le plafond sur les {len(stream)} du flux. Vérifie le modèle, la taille et l’état."
        out.update(path="/feed",picks=[dict(label=r["title"]+" · "+p.money(r["paid"]),url=r["url"]) for r in matches[:3]])
    out["footnote"]="Prix affichés sur les ventes détectées. Marge simulée avant frais de revente et impôts. "+(
        "Port à ajouter." if not cfg.get("niche_livraison_eur") else "Port configuré inclus.")
    return out
