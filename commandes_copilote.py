"""Commandes conversationnelles. Destinations fermées et formulaires à relire."""
from datetime import timedelta
import re
import unicodedata

import carnet
from copilot import plain

PAGES = {
    "accueil":"home", "flux":"feed", "flux direct":"feed", "filtres":"filters",
    "explorer":"explore", "explorateur":"explore", "marques":"explore",
    "niches":"niches", "vendeurs":"sellers", "modeles":"models",
    "favoris":"favorites", "categories":"categories", "stock":"stock",
    "ventes":"sales", "virements":"transfers", "boosts":"boosts", "boost":"boosts",
    "activite":"ledger", "carnet":"ledger", "tableau de bord":"ledger", "dashboard":"ledger",
    "reglages":"settings", "parametres":"settings", "securite":"security",
}
PRICE = r"(\d{1,6}(?:[.,]\d{1,2})?)(?:\s*(?:€|euros?))?"
DRAFT_FIELDS = {"item":("name","sale_price","buy_price","fees","sold_at","added_at","brand","boost_mode","boost_paid"),
                "filter":("search_text","price_to"), "transfer":("amount","date"),
                "search":("query","budget","min_gain")}


def answer(msg, state=None, *, action=None, options=()):
    result=dict(message=msg, topic="commande", context=state or {}, options=list(options))
    if action:
        result["action"]=action
    return result


def spoken_numbers():
    units="zero un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize".split()
    tens=["","","vingt","trente","quarante","cinquante","soixante","soixante","quatre vingt","quatre vingt"]
    words=list(units)+["dix "+units[i] for i in range(7,10)]
    for n in range(20,100):
        t=n//10
        rest=n%10+(10 if t in (7,9) else 0)
        link=" et " if rest in (1,11) and t<8 else " "
        words.append(tens[t]+(link+words[rest] if rest else ""))
    amounts={w:i for i,w in enumerate(words)}
    amounts["quatre vingts"]=80
    for i in range(1,10):
        prefix=("" if i==1 else units[i]+" ")+"cent"
        amounts[prefix]=i*100
        amounts[prefix+"s"]=i*100
        for n in range(1,100):
            amounts[prefix+" "+words[n]]=i*100+n
    return amounts


NUMBERS=spoken_numbers()


def prices_as_digits(text):
    """Limiter la conversion aux groupes suivis d’une unité monétaire."""
    def convert(m):
        words=m[1].split()
        for start in range(len(words)):
            phrase=" ".join(words[start:]).replace("-"," ")
            if phrase in NUMBERS:
                return " ".join(words[:start]+[str(NUMBERS[phrase])])+" "
        return m[0]
    return re.sub(r"\b((?:[a-z-]+ ){1,9})(?=euros?\b|€)",convert,text)


def normalized(raw):
    text=unicodedata.normalize("NFD",raw.lower().replace("’","'"))
    text="".join(c for c in text if not unicodedata.combining(c))
    return prices_as_digits(" ".join(re.sub(r"[,.:](?!\d)|[?!;]"," ",text).split()))


def preview(kind, fields, open_form=False):
    ctx=dict(key="brouillon",kind=kind,fields=fields)
    if kind=="search":
        msg="Recherche dans le flux · "+fields.get("query","")
        if "budget" in fields:
            msg+=" · coût total estimé jusqu’à "+fields["budget"]+" €"
        if "min_gain" in fields:
            msg+=" · marge minimum "+fields["min_gain"]+" €"
        return answer(msg,ctx,action=dict(kind=kind,fields=fields))
    labels={"name":"Article","sale_price":"Vente","buy_price":"Achat","fees":"Frais",
            "price_to":"Prix affiché maximum","search_text":"Mots-clés","brand":"Marque",
            "amount":"Virement","date":"Date","added_at":"Entrée","sold_at":"Vendu le",
            "boost_paid":"Boost payé"}
    money={"sale_price","buy_price","fees","price_to","amount","boost_paid"}
    lines=[labels[k]+" · "+fields[k]+(" €" if k in money else "") for k in DRAFT_FIELDS[kind]
           if k in fields and k in labels]
    if kind=="item":
        if fields.get("boost_mode")=="aucun":
            lines.append("Sans boost")
        if "sale_price" in fields and "buy_price" not in fields:
            lines.append("Prix d’achat inconnu. À compléter pour mesurer le bénéfice.")
    if open_form:
        return answer("Vérifie les champs avant d’enregistrer.",ctx,action=dict(kind=kind,fields=fields))
    return answer("Brouillon · rien d’enregistré\n"+"\n".join(lines)+
                  "\nTu peux corriger un montant ou ouvrir le formulaire.",ctx,
                  options=("Ouvre le formulaire","Annule le brouillon"))


def money(raw):
    return raw.replace(",",".")


def respond(con,payload,today):
    raw=payload["question"].strip()
    raw=re.sub(r"^(?:(?:s['’]il te pla[iî]t|stp|copilote|ok|dis donc)[, ]+)*"
               r"(?:(?:je veux que tu|j['’]aimerais que tu|tu pourrais|tu peux|peux[- ]tu|pourrais[- ]tu) (?:me )?)?",
               "",raw,flags=re.I).strip()
    raw=re.sub(r"^(?:crées|crée)[ -]moi ", "crée ",raw,flags=re.I)
    raw=re.sub(r"^(?:faire|fais|mettre en place|créer|créer moi)(?:[ -]moi)? (?:un |le )?(?:nouveau )?filtre\b","crée un filtre",raw,flags=re.I)
    raw=re.sub(r"^(?:ouvrir|ouvres|afficher|montres)(?= )","ouvre",raw,flags=re.I)
    raw=re.sub(r"^(?:chercher|rechercher|cherches|trouver|trouves)(?= )","cherche",raw,flags=re.I)
    raw=re.sub(r"^(?:ajouter|ajoutes|enregistrer|notes)(?= )","ajoute",raw,flags=re.I)
    q=plain(raw)
    text=normalized(raw)
    ctx=payload.get("context")
    ctx=ctx if isinstance(ctx,dict) else {}
    if q in ("aide","que peux tu faire","faire quoi","tu sais faire quoi","commandes","comment ca marche"):
        return answer("Essaie « Cherche une veste en cuir sous 90 € », « Ajoute au stock un pull à 35 € », « Mes ventes hier », « Top 3 des articles ce mois » ou « Ouvre mes virements ». Je prépare les formulaires. Tu valides les enregistrements.")
    if re.search(r"\b(?:supprime|efface|active|desactive|deverrouille|auto buy|autobuy|envoie|commande|paie maintenant|achete moi|achete le|achete la|achete cette)\b",q):
        return None
    destination=re.sub(r"^(?:est ce que |stp |s il te plait )?(?:tu peux |peux tu |on peut |peut on |je voudrais |j aimerais |je veux |est ce que tu peux )?", "", q)
    destination=re.sub(r"^(?:tu m ouvres|tu ouvres|m ouvrir|ouvrir|ouvre moi)\b","ouvre",destination)
    destination=re.sub(r"^(?:(?:est ce que )?(?:tu peux |tu pourrais |on pourrait |je voudrais |j aimerais |je souhaite |je veux |je peux |peux tu |pourrais tu )?)(?:me |m )?(?:aller|irais|voir|consulter|acceder|retourner|basculer|diriger|direction|emmener|amener|conduire|ouvrir|afficher|montrer|mener|rendre)\b","va",destination)
    destination=re.sub(r"^(?:ramene|conduis|retour|affiches|direction|passe|mets|redirige|emmene|amene)(?: moi)?\b","va",destination)
    destination=re.sub(r"^(?:va|ouvre|affiche|montre)(?: moi)?(?: vers| a| au| aux| dans| sur)? (?:l |la |le |les |ma |mon |mes )?(?:espace|menu|vue|ecran|partie|section|page|onglet|rubrique)(?: de la| de l| des| du| d| de)? ","va ",destination)
    destination=re.sub(r"\b(?:mes |mon |les |le )?(?:parametres|preferences) du tracker$","reglages",destination)
    destination=re.sub(r"\b(?:flux live|direct|flux en direct)$","flux",destination) if "flux direct" not in destination else destination
    destination=re.sub(r"\b(?:(?:la|l|le) )?(?:page|onglet|section|rubrique) (?:des |de |du |d )?", "", destination)
    destination=re.sub(r" (?:s il te plait|svp)$","",destination)
    target=re.fullmatch(r"(?:(?:peux tu|tu peux) )?(?:(?:ouvre|affiche|montre|emmene|amene|va|retourne)(?: moi)?(?: sur| dans| a| au)? )?(?:(?:mon|ma|mes|le|la|les|l|des|aux) )?(.+?)(?: stp)?",destination)
    if target and target[1] in PAGES and (re.search(r"\b(?:ouvre|affiche|montre|emmene|amene|va|retourne)\b",destination) or q=="explorer"):
        return answer("Ouverture de la page demandée.",action={"kind":"page","view":PAGES[target[1]]})
    kind=ctx.get("kind")
    if ctx.get("key")=="brouillon" and isinstance(kind,str) and kind in DRAFT_FIELDS:
        fields=ctx.get("fields")
        if not isinstance(fields,dict) or not fields or not all(k in DRAFT_FIELDS[kind] and isinstance(v,str) and len(v)<=200 for k,v in fields.items()):
            return answer("Reprends la préparation depuis le début.")
        fields=fields.copy()
        if q in ("annule","annule le brouillon","oublie","laisse tomber","annuler"):
            return answer("Brouillon abandonné. Rien n’a été enregistré.")
        if q in ("ouvre le formulaire","ouvre le brouillon","montre le formulaire","valide","enregistre","confirme","oui"):
            return preview(kind,fields,True)
        edit=re.fullmatch(r"(?:(?:non|mets|plutot|en fait|change|avec|et|le|la|les|a) )*(prix d'achat|prix de vente|achat|vente|frais|budget|maximum|prix maximum|montant|marge|boost)(?: a| de| minimum| max| plutot)* "+PRICE,text)
        if not edit:
            edit=re.fullmatch(r"(?:avec |et |ajoute )?"+PRICE+r" (?:de |d')?(frais|achat|vente|boost|budget|marge)",text)
            pair=(edit[2],edit[1]) if edit else None
        else:
            pair=(edit[1],edit[2])
        if pair:
            field={"prix d'achat":"buy_price","achat":"buy_price","prix de vente":"sale_price","vente":"sale_price",
                   "frais":"fees","marge":"min_gain","montant":"amount","boost":"boost_paid"}.get(pair[0],
                   "price_to" if kind=="filter" else "budget")
            if field not in DRAFT_FIELDS[kind]:
                return answer("Ce champ ne correspond pas au brouillon en cours.",ctx)
            fields[field]=money(pair[1])
            if field=="boost_paid":
                fields["boost_mode"]="reel"
            if field=="sale_price":
                fields.setdefault("sold_at",today.isoformat())
            return preview(kind,fields)
        if kind=="item" and q in ("sans boost","aucun boost","pas de boost"):
            fields["boost_mode"]="aucun"
            fields.pop("boost_paid",None)
            return preview(kind,fields)
        if kind=="item" and q.startswith("marque "):
            fields["brand"]=raw.split(None,1)[-1][:80]
            return preview(kind,fields)
    if not re.match(r"^(?:(?:peux tu|tu peux) )?(?:cherche|recherche|trouve|cree|prepare|ajoute|mets|note|enregistre|nouveau filtre|nouvelle vente|j ai vendu|j ai achete)\b",q):
        return None
    if re.search(r"\b(?:pepites?|bonnes affaires|quoi acheter|a acheter|comment|trouve moi des opportunites)\b",q):
        return None
    if re.match(r"^(?:j ai vendu|j ai achete)\b",q) and (not re.search(r"\d",text) or re.search(r"\b(?:combien|quoi|ventes|articles|pieces|pour combien)\b",q)):
        return None
    if re.search(r"[$£%+−]|-\s*\d|\b(?:chf|usd|gbp|dollars?|livres?|pourcent)\b",text):
        return answer("Précise un montant positif en euros. Je n’ai rien préparé.")
    text=re.sub(r"^(?:peux.tu |tu peux )","",text)
    text=re.sub(r"^(?:ajoute|mets)(?:[ -]moi)? (.+?) (?:dans mon|a mon|au|en) stock(.*)$",r"ajoute au stock \1\2",text)
    text=re.sub(r"^(ajoute|note|enregistre|prepare)[ -]moi ",r"\1 ",text)
    search=re.match(r"^(?:cherche|recherche|trouve)(?:[ -]moi)? ",text)
    filt=re.match(r"^(?:(?:cree|prepare|ajoute)(?:[ -]moi)? (?:un |le )?)?(?:nouveau )?filtre(?: pour| sur| de)?(?: |$)",text)
    if search or filt:
        query=text[(search or filt).end():]
        query=re.sub(r"^(?:une?|des|les?|la) ","",query)
        fields={}
        cutoff=re.search(r"(?:avec )?(?:une )?(?:marge(?: de| minimum| mini| minimale)* )"+PRICE+r"$",query)
        if cutoff:
            if filt:
                return answer("Pour une marge minimale, utilise la recherche dans le flux. Un filtre utilise le prix affiché.")
            fields["min_gain"]=money(cutoff[1])
            query=query[:cutoff.start()].strip()
        budget=re.search(r"(?:sous |a moins de |moins de |jusqu'a |budget(?: de| maximum)? |max(?:imum)? |a |pour )?"+PRICE+r"(?: max(?:imum)?)?$",query)
        if budget and ("€" in budget[0] or re.search(r"[a-z]",budget[0])):
            fields["budget" if search else "price_to"]=money(budget[1])
            query=re.sub(r"\s+(?:avec|pour|a|de)$","",query[:budget.start()].rstrip(" ,"))
        if not query or len(query)>60 or re.search(r"€|\b(?:euros?|budget|moins de|marge|minimum|entre)\b",query):
            return answer("Indique les mots-clés et un plafond, par exemple « crée un filtre veste wax sous 90 € ».")
        fields["query" if search else "search_text"]=query
        return preview("search" if search else "filter",fields)
    transfer=re.fullmatch(r"(?:prepare|ajoute|enregistre|note) (?:un |le )?virement(?: en attente)?(?: de)? "+PRICE+r"( hier)?",text)
    if transfer:
        return preview("transfer",dict(amount=money(transfer[1]),date=(today-timedelta(days=int(bool(transfer[2])))).isoformat()))
    sale=re.match(r"^(?:(?:prepare|ajoute|enregistre|note) (?:une |la )?(?:nouvelle )?vente(?: de)?|nouvelle vente|j'ai vendu) ",text)
    purchase=re.match(r"^(?:(?:prepare|ajoute|enregistre|note) (?:au stock|dans mon stock|un achat|l'achat|un article)(?: de)?|j'ai achete) ",text)
    if not sale and not purchase:
        return None
    content=text[(sale or purchase).end():]
    info="Donne le titre et le prix, par exemple « ajoute une vente manteau à 150 €, achat 90 €, frais 5 € »."
    if re.search(r"\b(?:combien|pourquoi|depuis|mois|semaine|jours?|si|benef|benefice|rapporte|marge|ventes|quel|quels|quoi|total|quand)\b",content):
        return None
    if re.search(r"\b(?:avant.hier|demain|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre)\b|\d+/\d+",content):
        return answer("Indique « aujourd’hui » ou « hier ». Pour une autre date, complète le formulaire.")
    when=(today-timedelta(days=int("hier" in content.split()))).isoformat()
    content=re.sub(r"\b(?:hier|aujourd'hui)\b","",content).strip()
    if purchase:
        content=re.sub(r" (?:achetee?|payee?)(?: a| pour)? (?=\d)", " a ",content)
    fields={}
    if re.search(r"\bsans boost\b",content):
        fields["boost_mode"]="aucun"
        content=content.replace("sans boost","").strip()
    for key,phrase in (("buy_price",r"(?:achat|achete[e]?|paye[e]?)"),("fees","frais"),("boost_paid","boost")):
        m=re.search(r"(?: et| avec)? "+phrase+r"(?: a| de)? "+PRICE+r"(?= |$)",content)
        if m:
            fields[key]=money(m[1])
            content=(content[:m.start()]+" "+content[m.end():]).strip()
    if "boost_paid" in fields:
        fields["boost_mode"]="reel"
    value=re.fullmatch(r"(?:(?:un|une|ma|mon|la|le) )?(.+?) (?:a |pour |vendu[e]? |vendu[e]? a )?"+PRICE,content)
    if not value or re.search(r"\b(?:frais|achat|boost|vente|euros?|ou)\b|€|\d+ ",value[1]) or len(value[1])>160:
        return answer(info)
    fields["name"]=value[1].strip().capitalize()
    if sale:
        fields.update(sale_price=money(value[2]),sold_at=when)
    else:
        if "buy_price" in fields:
            return answer(info)
        fields.update(buy_price=money(value[2]),added_at=when)
    same=[r for r in carnet.items(con) if plain(r["name"])==plain(fields["name"])]
    if any((sale and (r["status"]!="vendu" or r["sold_at"]==when)) or
           (purchase and r["status"]!="vendu") for r in same):
        return answer("Cet article semble déjà dans le carnet. Vérifie la fiche existante avant de créer un doublon.",
                      options=["Ouvre mon stock","Ouvre mes ventes"])
    return preview("item",fields)
