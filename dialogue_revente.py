"""Questions sur des pièces du carnet. Aucune action, aucun appel de modèle."""
import re
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from statistics import median

import carnet
import coach
from copilot import plain, eur


def reply(message, context=None, choices=()):
    return dict(message=message, topic="piece", context=context or {}, path="/dashboard",
                options=list(choices))


def age(row, today):
    try:
        start = date.fromisoformat(row["added_at"][:10])
        end = date.fromisoformat(row["sold_at"][:10]) if row.get("sold_at") else today
        return (end-start).days if end >= start else None
    except (ValueError, TypeError, KeyError):
        return None


def label(row):
    return " ".join(row["name"].split())[:110]


def detail(row, rows, today, focus="", siblings=()):
    gain = carnet.profit(row)
    cost = row.get("buy_price") if not row["buy_unknown"] else None
    sale = row.get("sale_price")
    boost = carnet.boost_cost(row)
    estimated = boost and (row["boost_mode"] == "estime" or row.get("boost_paid") is None)
    held = age(row, today)
    ctx = dict(key="piece", selected=row["id"], siblings=list(siblings)[:5])
    facts = []
    if sale is None or row["status"] != "vendu":
        facts.append("Pas encore vendu. Aucun bénéfice réalisé.")
    elif gain is None:
        facts.append("Bénéfice inconnu. Le prix d’achat manque.")
    else:
        facts.append(("Perte" if gain < 0 else "Bénéfice") + (" estimé" if estimated and gain >= 0 else
                     " estimée" if estimated else "") + " · " + eur(abs(gain)))
    facts.append(label(row))
    values = ["Achat "+eur(cost) if cost is not None else "Achat inconnu"]
    if sale is not None:
        values.append("vente "+eur(sale))
    if row["fees"]:
        values.append("frais "+eur(row["fees"]))
    if boost:
        values.append(("boost estimé " if estimated else "boost ")+eur(boost))
    facts.append(" · ".join(values))
    if held is not None:
        delay = "le jour même" if held == 0 else f"en {held} jour"+("s" if held > 1 else "")
        facts.append(("Vendu "+delay+" après entrée au carnet" if held else "Vendu le jour de l’entrée au carnet")
                     + " · "+row["sold_at"][:10] if row.get("sold_at") else f"En stock depuis {held} jour(s).")
    if focus=="cost":
        return reply(values[0]+" · "+label(row),ctx)
    if focus=="delay" and held is not None:
        return reply(facts[-1]+"\n"+label(row),ctx)
    if gain is not None:
        ratios = []
        if sale:
            ratios.append(coach.fmt("ratio",100*gain/sale)+" du prix de vente")
        if cost:
            ratios.append(coach.fmt("ratio",100*gain/cost)+" du prix d’achat")
        if ratios:
            if focus=="ratio":
                return reply(" · ".join(ratios)+"\n"+label(row),ctx)
            facts.append(" · ".join(ratios))
        if focus == "compare":
            others = [carnet.profit(r) for r in rows if r["id"] != row["id"] and carnet.profit(r) is not None]
            if len(others) >= 3:
                ref = median(others)
                delta = round(gain-ref, 2)
                sentence = ("Même résultat" if delta == 0 else eur(abs(delta))+(" de plus" if delta>0 else " de moins"))
                facts.insert(1, f"{sentence} que la médiane de tes {len(others)} autres ventes à coût connu ({eur(ref)}), toutes périodes et marques confondues.")
            else:
                facts.append("Moins de trois autres ventes à coût connu. Trop peu pour comparer.")
        facts.append("Avant impôts et cotisations.")
    elif focus == "compare":
        facts.append("Je ne peux pas comparer sans bénéfice connu.")
    return reply("\n".join(facts),ctx)


def choose(matches, rows, today, uncertain=False):
    if not matches:
        return reply("Je ne retrouve pas cette pièce. Donne-moi quelques mots du titre exact ou sa marque.",
                     {"key":"introuvable"})
    if len(matches)==1 and not uncertain:
        return detail(matches[0], rows, today)
    if len(matches)>5:
        return reply(f"{len(matches)} pièces possibles. Ajoute la couleur, le modèle ou un autre mot du titre.",
                     {"key":"introuvable"})
    title = "Tu parles de cette pièce ?" if len(matches)==1 else "De quelle pièce parles-tu ?"
    lines = [title]
    for i, row in enumerate(matches,1):
        sale = row.get("sale_price")
        desc = (eur(sale)+" · "+(row.get("sold_at") or "sans date")[:10]) if sale is not None else "en stock"
        lines.append(f"{i}. {label(row)} · {desc}")
    options = ["Oui, celle-ci"] if len(matches)==1 else [f"N° {i}" for i in range(1,len(matches)+1)]
    return reply("\n".join(lines),dict(key="choix", ids=[r["id"] for r in matches]),options)


def find(terms, rows, today):
    """Toutes les caractéristiques demandées doivent appartenir à la même pièce."""
    exact, similar = [], []
    for row in rows:
        words = set(plain(row["name"]+" "+(row.get("brand") or "")).split())
        missing = terms - words
        if not missing:
            exact.append(row)
        elif len(missing)==1:
            token = next(iter(missing))
            if len(token)>=5 and not token.isdigit() and any(
                    abs(len(w)-len(token))<=2 and len(w)>=5 and w[0]==token[0]
                    and SequenceMatcher(None, token, w).ratio()>=.82 for w in words):
                similar.append(row)
    if not exact and len(similar)==1 and len(terms)>=2:
        answer=detail(similar[0],rows,today)
        answer["message"]="J’ai trouvé un titre proche · "+label(similar[0])+"\n"+answer["message"]
        return answer
    return choose(exact or similar, rows, today, uncertain=not exact)


def number_selection(q):
    if q in ("oui","oui celle ci","oui celui ci","la premiere","le premier","premiere","premier"):
        return 0
    m = re.fullmatch(r"(?:(?:le|la|numero|n|la numero|le numero) )?([1-5])", q)
    if m:
        return int(m[1])-1
    m = re.fullmatch(r"(?:(?:le|la) )?(deuxieme|seconde?|troisieme|quatrieme|cinquieme)", q)
    if m:
        return {"deuxieme":1,"second":1,"seconde":1,"troisieme":2,"quatrieme":3,"cinquieme":4}[m[1]]
    return None


def amount_words(raw):
    from commandes_copilote import prices_as_digits
    raw = prices_as_digits(raw.lower().replace("€"," euros "))
    if re.search(r"[$£%+\-−]|\b(?:chf|usd|gbp|dollars?)\b", raw):
        return ""
    return plain(re.sub(r"(?<=\d)[.,](?=\d)", "virgule", raw))


AMOUNT = r"(\d{1,6}(?:virgule\d{1,2})?)(?: euros?)?"


def change_price(question, ctx, row=None):
    text = amount_words(question)
    text = re.sub(r" (?:plutot|finalement|en fait|stp|du coup)$", "", text)
    prefix = r"(?:(?:et|si|non|plutot|du coup|finalement) )*"
    patterns = {
        "sale":r"(?:je (?:le |la |l )?(?:revends?|vends?|avais vendu[es]?)|revendu[e]?|revente|vente) (?:a |pour )?"+AMOUNT,
        "cost":r"(?:je (?:le |la |l )?(?:achete|paye|paie)|achat|achetee?|payee?|prix d achat) (?:a |pour |de )?"+AMOUNT,
        "fees":r"(?:avec )?"+AMOUNT+r" (?:de )?frais",
    }
    text=re.sub(r"^(?:et )?(?:les )?frais (?:a |de |pour )?("+AMOUNT+r")$",r"\1 de frais",text)
    text=re.sub(r"^(?:et )?(?:si )?(?:je )?(?:le |la )?(?:cede|lache) ", "je vends ", text)
    for key, pattern in patterns.items():
        match = re.fullmatch(prefix+pattern, text)
        if not match:
            continue
        value = Decimal(match[1].replace("virgule","."))
        if row is not None:
            if key!="sale" or row["buy_unknown"] or row["buy_price"] is None:
                return reply("Pour simuler une revente, il me faut un coût connu et un prix de vente en euros.",ctx)
            amount = value - Decimal(str(row["buy_price"])) - Decimal(str(row["fees"] or 0)) - Decimal(str(carnet.boost_cost(row)))
            return reply(f"Simulation · {label(row)}\nÀ {eur(value)}, bénéfice estimé de {eur(amount)} avant impôts et cotisations. Frais et boost du carnet inchangés.",ctx)
        values = {k:ctx.get(k) for k in ("cost","goal","sale","fees")}
        if any(v is not None and (not isinstance(v,str) or not re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?",v))
               for v in values.values()):
            return reply("Reprends la simulation avec les deux montants en euros.")
        if key=="cost" and values["goal"] is not None:
            values["goal"]=None
        values[key]=str(value)
        if values["sale"] is None or (values["cost"] is None)==(values["goal"] is None):
            return reply("Indique le prix de revente et le prix d’achat ou le bénéfice souhaité.")
        start = ("achat "+values["cost"]) if values["cost"] is not None else (values["goal"]+" de bénéfice maximum")
        fees = " frais "+values["fees"] if values["fees"] is not None else ""
        return coach.simulate(start+" revente "+values["sale"]+fees)
    if re.search(r"\d",question) and re.search(r"\b(?:vends?|revends?|vendue?|frais|achat|revente)\b", plain(question)) and not re.search(r"\b(?:jours?|mois|hier|semaine)\b", plain(question)):
        if not re.search(r"\b(?:achat|achete)\b",text) or "revente" not in text:
            return reply("Pour ajuster la simulation, indique un seul montant en euros, par exemple « et si je vends à 130 € ? ».",ctx)
    return None

def report(q, rows, today):
    top = re.search(r"\b(?:top|les?) ([1-5])\b",q)
    ranking = re.search(r"\b(?:articles?|pieces?|ventes?|vendu)\b",q) and re.search(
        r"\b(?:top|plus rapporte|rapportent le plus|plus rentable[s]?|meilleures? ventes?|plus gros benefice)\b", q)
    losses = re.search(r"\b(?:a perte|ventes? perdantes?|ventes? en perte)\b",q)
    stale = re.search(r"\b(?:stock|invendus?|dort|dorment|traine|trainent)\b",q) and re.search(
        r"\b(?:depuis |de |plus de |au moins )+(\d+) jours?\b", q)
    if not (ranking or losses or stale):
        return None
    try:
        brand, brands, clean = coach.identify_brand(q, rows)
        window = coach.period_for(clean, today)
    except ValueError as exc:
        return reply(str(exc))
    rest = clean.replace(window[2], "",1) if window else clean
    if top:
        rest = rest.replace(top[0],"",1)
    if re.search(r"\b(?:\d+|hier|mois|semaine|annee|hors|sauf|taille|couleur|jour|depuis janvier)\b",rest):
        return reply("Précise une seule période et éventuellement une marque.")
    extra = set(rest.split()) - coach.GRAMMAR - set(
        "top meilleurs meilleures meilleure plus gros rentable rentables rapportent rapporte perdantes perdante perte perdu pieces piece qui m que c "
        "dorment dort traine trainent invendu invendus immobilise bloque quels quelles vends combien reste y depuis de agé ages".split())
    if extra:
        return reply("Je ne peux pas isoler ce critère avec certitude. Indique la marque du carnet ou la période.")
    if brand:
        rows=[r for r in rows if plain(r.get("brand") or "")==brand]
    if stale:
        threshold=int(stale[1])
        candidates=[r for r in rows if r["status"]!="vendu" and age(r,today) is not None
                    and age(r,today)>=threshold+int("plus de" in q)]
        candidates.sort(key=lambda r:age(r,today),reverse=True)
        known=[r["buy_price"] for r in candidates if not r["buy_unknown"] and r["buy_price"] is not None]
        head=f"{len(candidates)} invendu(s) · {eur(sum(known))} immobilisés"
        if len(known)<len(candidates):
            head+=f" · {len(candidates)-len(known)} coût(s) inconnu(s)"
        def amount(row):
            return f"{age(row,today)} j"
    else:
        start,end,_=window or (date.min,today,"")
        sold=[r for r in rows if r["status"]=="vendu" and start.isoformat()<=(r.get("sold_at") or "")[:10]<=end.isoformat()]
        candidates=[r for r in sold if carnet.profit(r) is not None]
        missing=len(sold)-len(candidates)
        if losses:
            candidates=[r for r in candidates if carnet.profit(r)<0]
        candidates.sort(key=carnet.profit,reverse=not losses)
        head=(f"{len(candidates)} vente(s) à perte · {eur(-sum(carnet.profit(r) for r in candidates))} perdus"
              if losses else "Meilleurs bénéfices avant impôts et cotisations")
        head+=f"\nDu {start:%d/%m/%Y} au {end:%d/%m/%Y}" if start!=date.min else "\nToutes périodes"
        if missing:
            head+=f" · {missing} coût(s) inconnu(s) exclus"
        if not candidates and not losses:
            head+="\nAucune vente à coût connu."
        def amount(row):
            return eur(carnet.profit(row))
    if brand:
        head+=" · "+brands[brand]
    picked=candidates[:int(top[1]) if top else 3]
    lines=[head]+[f"{i}. {label(r)} · {amount(r)}" for i,r in enumerate(picked,1)]
    return reply("\n".join(lines),dict(key="choix",ids=[r["id"] for r in picked]),
                 [f"N° {i+1}" for i in range(len(picked))])


FILLER=set("""a au aux de d le la les l mes mon ma une un moi il elle je j tu ca cela c est
ce cette cet et en avec pour me ma m as ai avez qu que qui combien quelles quel quelle
sur du des dans fait fait rapporte rapporte rapporter coute paye achete vendu vendue gagne
gagner faite eu marge gain benefice profit vente revente prix achat piece article donne
montre detail exactement combien net dessus niveau stp non plutot parle voulais dire""".split())


def respond(con,payload,today):
    raw=payload["question"]
    q=coach.normalize(raw.replace("%"," pourcentage "))
    ctx=payload.get("context")
    ctx=ctx if isinstance(ctx,dict) else {}
    key=str(ctx.get("key",""))
    if payload.get("article") or re.search(
            r"\b(?:active|desactive|achete moi|achete le|achete la|achete cette|commande|envoie|supprime|efface|"
            r"auto buy|autobuy|securite|impots?|cotisations?|urssaf|tva|net apres|fiscalite|deverrouille|"
            r"annonce|pepites?|filtres?|virements?|priorites?)\b",q):
        return None
    if key=="simulation" and not coach.simulate(raw):
        changed=change_price(raw,ctx)
        if changed:
            return changed
    in_piece=key in ("piece","choix","introuvable")
    special = re.search(r"\b(?:a perte|perdantes?|perte|top|meilleures? ventes?|plus gros|plus rentable[s]?|le plus|depuis|plus de|au moins)\b",q)
    personal = re.search(r"\b(?:m a|m as|m ont|j ai gagne sur|j ai fait sur|j ai fait avec|benefice sur|marge sur|sur le|sur la|sur mon|sur ma|pour le|pour la|detail de|combien pour|combien sur|mon article|cette piece)\b",q)
    if re.search(r"\b(?:sur les deux|sur les? (?:\d+|deux)|au final|sur la periode|sur le mois|sur la semaine)\b",q):
        personal=False
    if not in_piece and not special and not personal:
        return None
    rows=carnet.items(con)
    if special:
        answer=report(q,rows,today)
        if answer:
            return answer
    if re.search(r"\b(?:mes ventes|ventes|stock|ce mois|semaine|jours|hier|depuis|mon ca|bilan|mes achats|marques|au total|global)\b",q) and not personal:
        return None
    mapping={r["id"]:r for r in rows}
    ids=ctx.get("ids" if key=="choix" else "siblings",[])
    ids=[v for v in ids[:5] if isinstance(v,str)] if isinstance(ids,list) else []
    selected=mapping.get(str(ctx.get("selected","")))
    if in_piece and not personal:
        index=number_selection(q)
        if index is not None:
            if index<len(ids) and ids[index] in mapping:
                return detail(mapping[ids[index]],rows,today,siblings=ids)
            return reply("Cette sélection a changé. Redonne-moi le titre de la pièce.")
        if key=="piece":
            if selected is None:
                return reply("Cette pièce n’est plus dans le carnet. Précise le nouveau titre.")
            changed=change_price(raw,ctx,selected)
            if changed:
                return changed
            if re.search(r"\b(?:enorme|bien|peu|beaucoup|rentable|correct|pas mal|compare|normal|faible|decevant|nul|mieux)\b",q):
                return detail(selected,rows,today,"compare",ids)
            if re.search(r"\b(?:combien de temps|delai|jours|pourcentage|ratio|marge|prix|frais|boost|achat|paye|vendu|gagne|benefice|detail|explique|pourquoi)\b",q):
                focus=("cost" if re.search(r"\b(?:paye|achat)\b",q) else "delay" if "temps" in q or "delai" in q
                       else "ratio" if "pourcentage" in q or "ratio" in q else "")
                return detail(selected,rows,today,focus,ids)
        terms=set(q.split())-FILLER
        if ids and terms:
            for word in ("noire","blanche","verte","bleue","grise","marronne"):
                if word in terms and not any(word in plain(r["name"]).split() for r in rows):
                    terms.remove(word)
                    terms.add("blanc" if word=="blanche" else "marron" if word=="marronne" else word[:-1])
            subset=[mapping[v] for v in ids if v in mapping and terms<=set(plain(mapping[v]["name"]).split())]
            if len(subset)==1:
                return detail(subset[0],rows,today,siblings=ids)
            if subset:
                return choose(subset,rows,today)
        if key in ("choix","introuvable") and re.search(r"\b(?:enorme|pourcentage|combien|marge|profit|ca|benefice|frais|vendu|gain)\b",q):
            return reply("Je dois d’abord identifier la pièce. Précise son titre ou son numéro dans la liste.",ctx)
        if key=="introuvable" and terms and not coach.key_for(q):
            return find(terms,rows,today)
        if not ids and key=="piece" and re.fullmatch(r"et (?:le|la) [a-z]+",q) and terms and not coach.key_for(q):
            same=[r for r in rows if r.get("brand")==selected.get("brand")]
            return find(terms,same,today)
        if not (ids and terms and len(terms)<=3):
            return None
    if not personal and not in_piece:
        return None
    try:
        period=coach.period_for(q,today)
    except ValueError as exc:
        return reply(str(exc))
    terms=set((q.replace(period[2],"",1) if period else q).split())-FILLER
    if not terms or terms <= {"au","final","total","deux","plutot","en","tout","mois","hier"}:
        return None
    if any(plain(r.get("brand") or "")==" ".join(w for w in q.split() if w in terms) for r in rows) and not re.search(r"\b(?:la|le|ma|mon|cette|ce|m a|m as)\b",q):
        return None
    if period:
        rows=[r for r in rows if period[0].isoformat()<=(r.get("sold_at") or "")[:10]<=period[1].isoformat()]
    return find(terms,rows,today)
