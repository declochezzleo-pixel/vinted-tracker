"""Lecture des questions de gestion. Aucune commande, aucun montant généré."""
import re
import os
from difflib import get_close_matches
from datetime import timedelta

import carnet
import coach
from commandes_copilote import NUMBERS
from copilot import plain


# Ces termes ne sont reconnus qu'après avoir isolé les marques et les dates.
METRICS = {
    "sales":"ventes", "revenue":"chiffre d affaires", "profit":"benefice",
    "basket":"panier moyen", "ratio":"pourcentage", "fees":"frais",
    "boost":"boosts", "purchases":"achats", "summary":"bilan",
    "stock":"stock", "listed":"en ligne", "draft":"a publier",
    "received":"virements recus", "pending":"virements en attente",
}
CURRENT = {"stock","draft","listed"}
TRANSFERS = {"received","pending"}
HISTORIC = set(METRICS)-CURRENT-TRANSFERS
WORDS = coach.GRAMMAR | set("""
achetees ceux ecoulees laquelle ecoulee vendus demande demandes donnes sors sortir donner dire indiques indiquer regardes sais dire indiquer laisses laisse mettre mises recues recu recues ecoules montre cherche voudrais redonnes infos niveau vaut gens signifie connaitre as avais faire recuperer fait faites concerner me afficher reponds ecouler actif actifs actives activite actuel actuellement ah aie aimerais aller allez annonce
annonces apres arrive arrives attend attendent attends autour avons bah balles base basee
beaucoup ben benefs besoin billet bloque bloquee bloques bnf bon bonjour boosting brouillon
brouillons brut bruts calcul calcule calculer carnet ceci cela celle celles change changement
chez chiffrer chose chui classe classement classer commandes compare complet compris comprises
comptant concernant confondu confondues confondus consacres contre correction correspond
correspondent coucou coute coutees cumule debourse deduction deduire deduis deduisant deduit
deduits degage degagee degagees depenser derniere desole detaille deux devant dire direct
disponible disponibles dit dites donnez dont dorment dors dort dressing durant ecoule ecouler
ecoules elle elles eme encaissees encaissement encaissements enfin enlevant enleve enleves
ensemble entier entiere envoi etais eur exact exacte excepte excluant exclue exclure
exploitable exploitables faire final finalement franchement fringues gain gains garde garder
gardes general generees globalement habits hello hey hors ici ils immobilisation immobilisee
immobilises incluant inclure invendu invendus investie investir investissement jme journee l
laisse laissees laquelle leur leurs lui maintenant manque marges marque meilleur meilleure
meilleures meilleurs meme merci met mets mettre mi mieux mis mise mises moyennes moyens nb nbr
nette nettes nos numero objets obtenu occupe ok on ont ou oui paiement paiements paniers pardon
parlais parle partent parti parties partis passant payees payes pendant pensais pense
performante perso personnel petit petite peut plait poche poches point possible postee postees
poster postes pourrais pourriez pouvez pr precedemment precise premier premiere pris produit
produits ptit publie publiee publiees publier publies puis quantite question qui rapidement
rappeler rappelle rapportee rapportees rapportes recalcule recap recapitulatif recette recettes
redire redis redonne redonner reel reellement refais refait regarde regarder regardes remplace
rentable rentables rentree rentrees rentres reprendre reprends represente respective ressortir
restants restees restent restes resultat resultats retirant retire retirer retires retour
retrait retraits retrouve reventes reviens salut salutations sauf saurais savoir semaine si
simplement sinon situation situe somme sommes sors sorti sorties souhaite souhaiterais sous
soustraction st statistiques stats stocks strictement suis suite sujet surtout synthese taille
te tenant tenir termes tete thunes ticket tire toi top totale totalisent totalite touche
toujours tourne tous transaction transactions transfert transferts unitaire unite unites
valaient valent valeur vendez vendre vends vendue vers verse versement versements verses versus
vetements veux vite voir volume voudrai voudrais voulais vrai vraies vs
""".split())
SPELLING = ("chiffre","affaires","benefice","benefices","ventes","vendus",
            "virements","panier","moyen","marge","stock","profits","achats","boosts")
OTHER_INTENTS = re.compile(
    r"\b(?:supprim\w*|efface\w*|ajout\w*|modifie\w*|enregistr\w*|annul\w*|cree\w*|"
    r"corrige\w*|valide\w*|confirm\w*|sauvegarde\w*|commande|paie|paye moi|achete moi|"
    r"envoie|active|desactive|auto buy|autobuy|deverrouille|cherche|trouve|analyse|"
    r"parametre|filtre|parametres|ouvre\w*|navigue|affiche|montre|emmene|amene|redirige|"
    r"mot de passe|secret|token|budget|objectif|strategie|profil|liquider|dormants?|"
    r"pourquoi|diagnostic|projection|prevision|prevoir|estime|estimer|simule|simulation|"
    r"impots?|cotisations?|urssaf|fiscalite|taxes?|tva|net apres impots|charges sociales|"
    r"perte|perdu|perds|perdantes?|moins de|plus de|au moins|au dessus|taille|couleur|"
    r"baisse|hausse|progresse|evolution|par mois|mensuel|par jour|par euro|dollars?|usd|gbp|chf|"
    r"signifie|veut dire|definition|c est quoi un|si je vends|revends?|revendu|vendrais|"
    r"derniere vente|premiere vente|derniere piece|combien de temps|top \d+ articles?)\b")
FOLLOW = re.compile(
    r"^(?:et|mais|alors|donc|sinon|aussi|non|plutot|seulement|juste|pareil|idem|uniquement|"
    r"pardon|toujours|la meme|sur|pour|avec|sans|hors|sauf|chez|finalement|refais|meme|en)\b")
DATE = re.compile(r"(?<!\d)(?:(20\d\d)-(\d{1,2})-(\d{1,2})|(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?)(?![/\d])")
MONTH = "(?:"+"|".join(coach.MONTHS)+")"


def expand_dates(text):
    """Traduire les formats calendaires avant de supprimer la ponctuation."""
    def readable(match):
        year,month,day,d,m,y=match.groups()
        day,month,year=d or day,int(m or month),y or year or ""
        if month<1 or month>12 or year and len(year)==4 and not year.startswith("20"):
            raise ValueError("Vérifie le mois et l’année des dates demandées.")
        if len(year)==2:
            year="20"+year
        return f"{int(day)} {coach.MONTHS[month-1]} {year}".strip()
    return DATE.sub(readable,text)


def periods(q,today):
    """Les dates restent réutilisables par coach.period_for et par la mémoire."""
    def duration(m):
        words=m[1].split()
        for start in range(len(words)):
            n=NUMBERS.get(" ".join(words[start:]))
            if n is not None:
                return " ".join(words[:start]+[str(n)])+" "
        return m[0]
    q=re.sub(r"\b((?:[a-z]+ ){1,7})(?=(?:derniers? |dernieres? )?(?:jours?|semaines?|jrs?)\b)",duration,q)
    q=re.sub(r"\b(\d+) (?:derniers? |dernieres? )?(?:jours?|jrs?)\b",r"\1 jours",q)
    q=re.sub(r"\b(\d+) (?:dernieres? )?semaines?\b",lambda m:f"{int(m[1])*7} jours",q)
    q=re.sub(r"\b(?:sur |pendant )?(?:les |ces )?(?:derniers |derniers? )?(\d+) jours(?: passes| glissants)?\b",r"\1 jours",q)
    q=re.sub(r"\b(?:depuis|il y a) (\d+) jours\b",
             lambda m:m[1]+" jours" if m[0].startswith("depuis") else specific_day(today,int(m[1])),q)
    q=re.sub(r"\b(?:la |cette )?semaine (?:passee|d avant)\b","semaine derniere",q)
    q=re.sub(r"\b(?:le )?mois passe\b","mois dernier",q)
    q=re.sub(r"\bdepuis (?:ce )?lundi\b|\bdepuis le debut de (?:cette|la) semaine\b|\bcette semaine ci\b","cette semaine",q)
    q=re.sub(r"\b(?:depuis le debut de ce mois|depuis le 1er du mois|mois actuel|mois en cours)\b","ce mois",q)
    q=re.sub(r"\b(?:sur |pour |de )?(?:la )?journee (?:d |de )?(?=hier|aujourd hui)", "", q)
    q=re.sub(r"\b(?:ce jour|aujdhui|aujdh|ajdh|ajourd hui|aujourdhui|aujrd)\b","aujourd hui",q)
    q=re.sub(r"\b(?:depuis le lancement|depuis le depart|sur toute la periode|depuis mes debuts|tout l historique)\b","depuis toujours",q)
    q=re.sub(r"\b(?:de |du |entre )(?:le )?(\d{1,2}(?: "+MONTH+r"(?: 20\d\d)?)?) (?:et|a|au|jusqu au) (?:le )?(\d{1,2} "+MONTH+r")\b",r"du \1 au \2",q)
    q=re.sub(r"\b(?:debut|premier|1er) (?:du mois de |de |d )?("+MONTH+r")\b",r"1 \1",q)
    q=re.sub(r"\b(?:1er|premier) (?=au |et le )","1 ",q)
    q=re.sub(r"\b(?:au |du |le |sur le |pour le )?mois (?:de |d )(?="+MONTH+r"\b)","",q)
    # « En tout sur la semaine » ne remplace pas la semaine par tout l'historique.
    without_total=re.sub(r"\b(?:en tout|au total)\b","",q)
    if without_total!=q and coach.period_for(without_total,today):
        q=without_total
    return " ".join(q.split())


def specific_day(today,days):
    if days>3660:
        raise ValueError("Indique une période de moins de dix ans.")
    d=today-timedelta(days=days)
    return f"{d.day} {coach.MONTHS[d.month-1]} {d.year}"


def spelling(s):
    if s in WORDS or len(s)<5:
        return s
    candidates=get_close_matches(s,SPELLING,n=2,cutoff=.80)
    if len(candidates)==1:
        return candidates[0]
    if len(candidates)==2 and candidates[0].rstrip("s")==candidates[1].rstrip("s"):
        return candidates[0]
    return s


def intent(text,previous):
    tokens=set(text.split())
    def has(pattern):
        return re.search(r"\b(?:"+pattern+r")\b",text)
    if has("argent en attente|paiements? en attente"):
        return "pending"
    if tokens & {"virements","virement","versement","versements","retraits","transferts","transfert","retrait"}:
        if has("non recus?|pas .*recu|pas recu|attente|attends?"):
            return "pending"
        return "received" if has("recus?|arrives?|encaisses?|touches?|verses?") else "pending"
    if previous in TRANSFERS and has("recus?|attente|arrives?"):
        return "pending" if has("attente|non recus?|pas recu") else "received"
    if has("a publier|a poster|a mettre en ligne|pas (?:encore )?(?:mises? )?(?:en ligne|publie\\w*|poste\\w*)|non publie\\w*|brouillons?|reste .*publier"):
        return "draft"
    if has("en ligne|deja publie\\w*|annonces? actives?|publie[e]?s?|postees?|postes"):
        return "listed"
    if has("reste (?:a |encore a )?(?:vendre|ecouler)|encore (?:a vendre|disponibles?)"):
        return "stock"
    if has("stocks?|invendus?|immobilise\\w*|capital bloque|argent (?:dort|bloque)|reste (?:de |comme )?(?:pieces|articles)"):
        return "stock"
    if has("bilan|recap\\w*|resume|synthese|resultats|stats|statistiques"):
        return "summary"
    sold=has("vend\\w*|ventes?|ecoule\\w*|transactions?|parti[e]?s?")
    revenue=has("chiffre(?: d)? affaires?|ca|bruts?|recettes?|encaisse\\w*|revenus?|montant des ventes|rentrees? d argent")
    profit=has("benef\\w*|bnf|gagn\\w*|gains?|profits?|marges?|nets?|nettes?|poche\\w*|rapporte\\w*|degag\\w*|il (?:me )?reste|garde|laisse")
    if has("pourcentage|taux de (?:marge|marque)|ratio|pourcent|part du ca"):
        return "ratio"
    if has("moyen\\w*|par vente|par piece|par article|unitaire"):
        return "profit_avg" if profit else "basket"
    if has("apres (?:les |mes )?(?:frais|couts|achats|boosts)|apres deduction|une fois .*deduit|en (?:retirant|enlevant|deduisant)|deduction faite|frais deduits"):
        return "profit"
    if sold and profit and has("ventes et|ventes puis|et mes ventes|et les ventes"):
        return "summary"
    if profit and revenue and has("et (?:le |la |mon |ma |mes |les )?(?:ca|chiffre|benefice|marge|profit)"):
        return "summary"
    if profit:
        return "profit"
    if revenue or sold and has("euros?|eur|montant|pour combien|somme|combien d argent|valeur"):
        return "revenue"
    if has("boosts?"):
        return "boost"
    if has("frais"):
        return "fees"
    if has("achats?|achete\\w*|investi\\w*|depens\\w*|debourse"):
        return "purchases"
    if sold or has("nombre de pieces|nombre d articles"):
        return "sales"
    if previous in ("sales","revenue") and has("combien de pieces|nombre de ventes|quantite"):
        return "sales"
    if previous=="sales" and has("euros?|eur|argent|montant"):
        return "revenue"
    if previous in METRICS and has("global|meme|idem|pareil|plutot|juste|uniquement|seulement"):
        return previous
    return ""


def resolve(con,cfg,payload,today):
    """Réduire une demande orale à des critères vérifiables. Rendre la main si elle sort du carnet."""
    ctx=payload.get("context") or {}
    previous=str(ctx.get("key",""))
    raw=payload["question"]
    if ctx.get("pair") or ctx.get("monthly") or ctx.get("ranking") and not re.search(r"\b(?:marques?|classement)\b",plain(raw)):
        return None
    if payload.get("article") or previous in ("brouillon","choix","piece","introuvable","simulation"):
        return None
    if re.search(r"\bboosts?\b",plain(raw)) and re.search(r"\b(?:rentables?|efficaces?|valent|rapportent|utile|marche)\b",plain(raw)):
        return None
    if re.match(r"^(?:(?:je veux|je souhaite|je voudrais|j aimerais|on peut|tu peux|peux tu|tu pourrais) )?(?:me |m )?(?:ramene|passe|conduis|retour|affiches|direction|mets|redirige|aller|voir|consulter|acceder|retourner|basculer|emmener|amener|ouvrir|afficher|montrer)\b",plain(raw)):
        return None
    if os.environ.get("VT_QWEN_LOCAL")=="1" and re.search(r"\bpoche[s]?\b",plain(raw)):
        return None
    if re.search(r"[$£@]|https?://",raw) or OTHER_INTENTS.search(plain(raw)):
        return None
    if re.search(r"\d\s*(?:€|euros?\b)",raw,re.I):
        return None
    try:
        text=expand_dates(raw.replace("%"," pourcentage ").replace("€"," euros "))
        q=coach.normalize(text)
        q=re.sub(r"\ben ce moment\b","actuellement",q)
        if previous in METRICS:
            q=re.sub(r"\bcorrespondant(?:e?s?)\b","",q).strip()
            if previous in HISTORIC and re.search(r"\bpour le mois$",q):
                anchor=coach.period_for(str(ctx.get("period",""))[:100],today)
                if anchor and anchor[0].day==1 and anchor[0].replace(day=1)==anchor[1].replace(day=1):
                    q=q.removesuffix("pour le mois").strip()

        if re.search(r"\b(?:la veille|lendemain|(?:jour|semaine|mois) (?:d avant|suivant|d apres|precedent)|sur les deux|meme marque|calcul precedent)\b",q):
            return None
        reference=re.compile(r"\b(?:(?:sur|pour|pendant|durant|a|dans) )?(?:(?:cette|la) (?:meme )?periode(?: la)?|(?:ce|le) (?:meme )?(?:jour|mois|moment) la|le meme jour|le meme mois|la meme semaine|ces jours la|la dessus|dans ce cas)\b")
        if reference.search(q):
            anchor=coach.period_for(str(ctx.get("period",""))[:100],today)
            if not anchor or previous not in HISTORIC|TRANSFERS:
                return None
            q="et "+reference.sub("",q).strip()
            if coach.period_for(q,today):
                return dict(clarify=True,engine="direct",message="Quelle période dois-je garder ?")
        q=periods(q,today)
        window=coach.period_for(q,today)
    except ValueError as exc:
        return dict(clarify=True,engine="direct",message=str(exc))
    rest=q.replace(window[2]," ",1) if window else q
    rest=re.sub(r"\b(?:sans (?:compter|prendre en compte|inclure)|(?:(?:si )?(?:on|tu|je|j) (?:enleves?|retires?|exclus?|ecartes?)|en (?:retirant|enlevant|excluant))(?: la marque)?|a l exception de|a part|excepte)\b","hors",rest)
    rest=re.sub(r"\b(?:refais|reprends|redonne|repete|recommence|recalcule)(?: moi)? (?:le|la|ce|cette) (?:meme )?(?:operation|calcul|chiffre|demande|question|chose)\b","idem",rest)
    if re.search(r"\b(?:hier|semaines?|mois|jour[s]?|annee|depuis|demain|avant|"+MONTH+r"|\d+)\b",rest):
        return None
    expression=rest
    rows=carnet.items(con)
    try:
        brand,brands,rest=coach.identify_brand(" ".join(rest.split()),rows)
    except ValueError:
        return None
    if re.search(r"\b(?:vestes?|pulls?|manteaux?|sacs?|robes?|chemises?|pantalons?|polos?|blousons?)\b",rest):
        return None
    rest=" ".join(spelling(w) for w in rest.split())
    rest=re.sub(r"\b(?:ca|cela) (?:m a|me|m ont|nous a) (?:coute|coutees|coutent|coutes)\b","cout",rest)
    rest=re.sub(r"\b(?:sur|pour|chez|de) (?:la )?marque\b","",rest) if brand else rest
    rest=re.sub(r"\b(?:en )?chiffre(?:s)? d affaire(?:s)?\b","chiffre d affaires",rest)
    rest=re.sub(r"\b(?:cote|niveau|en termes de) (?:prix de vente|chiffre)\b","chiffre d affaires",rest)
    rest=re.sub(r"\b(?:prix de vente|montant|valeur) (?:en moyenne|par article)\b","panier moyen",rest)
    rest=re.sub(r"\b(?:cela|ca) (?:m a|me|m ont) (?:rapporte|laisse)\b","benefice",rest)
    rest=re.sub(r"\b(?:on|tu) (?:remplace|changes?|prends?|gardes?|regardes?) (?:par |que )?","uniquement ",rest)
    rest=re.sub(r"\b(?:uniquement|juste|seulement) (?:la |le )?marque\b","uniquement",rest)
    rest=re.sub(r"\b(?:c est|c|ca|cela) (?:quoi|combien|donne quoi|me donne quoi|represente quoi)\b", "combien", rest)
    rest=re.sub(r"\b(?:apres|une fois) (?:avoir )?(?:retire|enleve|deduit|paye)\b","apres",rest)
    rest=re.sub(r"\b(?:j ai|jai|j en ai|j en|on a|j aurais) (?:touche|rentre) combien\b","chiffre d affaires",rest)
    rest=re.sub(r"\b(?:combien de sous|en argent|en cash|en thunes|en balles)\b","en euros",rest)
    rest=re.sub(r"\b(?:c est|c) (?:la |le |les )?montant\b","montant",rest)
    rest=re.sub(r"\b(?:cumul|cumulatif|total) (?:de |des )?(?:mes )?ventes\b","chiffre d affaires",rest) if not re.search(r"\b(?:nombre|quantite|nb|combien de)\b",rest) else rest
    if not rest and not (window or brand):
        return None
    rest=re.sub(r"\b(?:cela|ca) (?:fait|donne|represente|me donne|me fait)\b","",rest)
    rest=re.sub(r"\b(?:chiffre d affaires) (?:en )?net\b","benefice",rest)
    rest=re.sub(r"\b(?:ca|cela) m a rapporte\b","benefice",rest)
    if set(rest.split())-WORDS:
        return None
    if re.search(r"\b(?:vs|versus|compare|comparer|contre|entre|que signifie|au lieu|sans les frais|sans les boosts|hors frais|sans frais|par rapport au mois|non pas)\b",rest):
        return None
    scope_all=bool(re.search(r"\b(?:global|tout confondu|toutes marques|ensemble des marques)\b",rest))
    ranking=not brand and not scope_all and bool(re.search(r"\b(?:marques?|classement|classe|top)\b",rest))
    if ranking and re.search(r"\b(?:quelle marque|laquelle|meilleure|meilleur|le plus|le moins|classement|par marque)\b",rest) is None:
        return None
    key=intent(rest,previous)
    follow=bool(FOLLOW.search(q)) or bool(previous in CURRENT and key in CURRENT and
        re.search(r"\b(?:sont|ils|elles|ceux|celles|restent|deja|toujours)\b",rest))
    if not key and previous in METRICS and (window or brand or scope_all) and not set(rest.split())-set(
            "et sur pour en le la de d du au a les des que chez avec sans sauf hors uniquement alors juste idem pareil plutot non si on tu passe mais seulement cette fois la maintenant encore aussi toujours sinon global meme quand finalement pour avant".split()):
        key=previous
    if ranking and not key:
        key="profit"
    if not key:
        return None
    if previous in CURRENT and key in CURRENT and ctx.get("product") and not follow:
        return None
    if key in CURRENT and window:
        if window[2] in ("au total","en tout"):
            window=None
        elif window[0]!=today:
            return dict(clarify=True,engine="direct",message="Je connais le stock actuel. Je ne peux pas reconstruire son état à cette date.")
    if not window and key in TRANSFERS and previous in TRANSFERS and follow and ctx.get("period"):
        window=coach.period_for(str(ctx["period"])[:100],today)
    negative=bool(brand and re.search(r"\b(?:hors|sauf|sans|pas) (?:la marque )?"+re.escape(brand)+r"\b",expression))
    if re.search(r"\b(?:sans|sauf|hors|excepte|excluant|pas)\b",rest) and not negative and key not in {"pending","draft"}:
        return None
    # Utiliser uniquement des mots de mesure et de filtre connus. Pas de nouvelle exécution du routeur d'actions.
    words=[]
    if follow or (previous in HISTORIC and not window):
        words.append("et")
    words.append("benefice par vente" if key=="profit_avg" else METRICS[key])
    if brand:
        if negative and key not in ("pending","draft"):
            words.append("hors")
        words.append(brand)
    elif scope_all:
        words.append("global")
    elif ranking:
        words.append("pires marques" if re.search(r"\b(?:moins|pires?)\b",rest) else "par marque")
    if window:
        words.append(window[2])
    if not brand and previous in METRICS and ctx.get("brand") and str(ctx["brand"]) not in brands and not scope_all:
        return dict(clarify=True,engine="direct",message="La marque précédente ne figure plus dans le carnet.")
    reply=coach.respond(con,cfg,dict(question=" ".join(words),context=ctx),today)
    if reply.get("topic") not in METRICS and not reply.get("clarify"):
        return None
    return dict(reply,engine="direct")
