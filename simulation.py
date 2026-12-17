"""Simulations par pièce, montants en centimes. Aucun accès au carnet."""
import re
from decimal import Decimal
from copilot import plain, eur

FIELDS = {
    "buy": r"achat|achete[ers]?|achetes|achetons|paye[ers]?|pris|prise|cout|me coute|me revient|chope|chopee|touche|debourse|achetee|payee|deniche|denichee|achetant|achetais|prends",
    "sale": r"revente|vente|(?:re)?vend(?:s|u|ue|re|ais|ant)?|revends|cede|affiche|lache|refourgue|refile|ecoule|repart|part|revendu|vendue",
    "fees": r"frais|commission",
    "shipping": r"livraison|port|envoi",
    "boost": r"boosts?",
    "target": r"benef(?:ice)?s?|profit|marge|gagner|degager",
}
ROLES = {key: re.compile(r"\b(?:"+pat+r")\b") for key,pat in FIELDS.items()}
EXTRAS = ("fees","shipping","boost")


def interpret(text, pattern, context):
    """Le modèle attribue des rôles aux montants, sans pouvoir modifier les chiffres."""
    import copilot_local
    matches=list(pattern.finditer(text))
    if not 1<=len(matches)<=5 or re.search(r"[%$£]|[-+]\s*\d|\b(?:usd|chf|gbp|dollars?)\b",text,re.I):
        return
    roles=copilot_local.generate(
        "Interprète les montants d’une simulation de revente d’un vêtement. "
        "Pour chaque nombre, dans l’ordre exact, réponds par un seul code parmi "
        "buy (prix payé), sale (prix de revente), fees (frais), shipping (port), "
        "boost (coût du boost), target (bénéfice souhaité), unknown (ambigu ou autre). "
        "N’ajoute aucune explication. Sépare les codes par une virgule. "
        "Exemple : je le touche à 20, il part à 55, port de 4 => buy,sale,shipping.",
        text).strip().lower()
    keys=[key.strip() for key in roles.split(",")]
    if len(keys)!=len(matches) or len(set(keys))!=len(keys) or not all(k in FIELDS for k in keys):
        return
    for i,m in enumerate(matches):
        before=plain(text[matches[i-1].end() if i else 0:m.start()])
        if any(r.search(before) and k!=keys[i] for k,r in ROLES.items()):
            return
    labels=dict(buy="achat",sale="revente",fees="frais",shipping="port",boost="boost",target="profit")
    normalized=" ".join(labels[key]+" "+m[0].strip() for key,m in zip(keys,matches))
    result=quote(normalized,pattern,context)
    if result and result.get("context"):
        result["ai"]=True
        result["message"]="J’ai compris « "+normalized+" ».\n"+result["message"]
        return result


def quote(text, pattern, context=None):
    """Relie chaque prix à son libellé et redemande les prix ambigus."""
    matches = list(pattern.finditer(text))
    q = plain(text)
    if not matches or (not context and not any(ROLES[k].search(q) for k in ("buy","sale"))):
        return
    if re.search(r"\b(?:mes ventes|mois|jours?|semaines?|an(?:s|nee)?|hier|objectif|budget|flux|annonces|hier|trouve|cherche|combien de ventes|combien d articles)\b", q):
        return
    if not context and len(matches)==1 and not re.search(
            r"\b(?:si|simule|simulation|marge|profit|benefices?|rentable|combien|j achete|je revends|je vends|achat|revente)\b",q):
        return
    if not context and len(matches)==1 and re.search(r"\b(?:par vente|par article|de ventes|de vente en tout)\b",q):
        return
    unclear = dict(message="Précise les montants en euros pour une pièce, par exemple « achat 40 €, revente 90 €, frais 5 € ». Indique les frais en euros, hors pourcentage.")
    if re.search(r"[%$£]|[-+]\s*\d|\b(?:usd|chf|gbp|dollars?|pour cent|lot de)\b",text,re.I):
        return unclear
    prices={k:v for k,v in (context or {}).items() if k in FIELDS and type(v) is int and 0<=v<=10**10}
    changed=set()
    for i,m in enumerate(matches):
        before=plain(text[matches[i-1].end() if i else 0:m.start()])
        after=plain(text[m.end():matches[i+1].start() if i+1<len(matches) else None])
        labels=[(a.start(),k) for k,r in ROLES.items() for a in r.finditer(before)]
        key=max(labels)[1] if labels else None
        # Cas tels que « 5 € de frais » et « 30 € de bénéfice ».
        tail=re.sub(r"^(?:euros? )?(?:de |d |en )?", "", after)
        suffix=next((k for k,r in ROLES.items() if r.match(tail)),None)
        if suffix and (not key or key in changed or re.match(r"^(?:euros? )?(?:de |d |en )",after)):
            key=suffix
        if key is None and len(matches)==1 and context:
            missing=[k for k in ("buy","sale") if k not in prices]
            if len(missing)==1:
                key=missing[0]
        if not key or key in changed or re.match(r"^(?:articles?|pieces?|ventes?|vestes?|pulls?)\b",after):
            return unclear
        value=Decimal("".join(m[1].split()).replace(",", "."))*(1000 if m[2] else 1)
        if value>100000000:
            return unclear
        prices[key]=int(value*100)
        changed.add(key)

    def reply(msg):
        return dict(topic="simulation",context=prices,message=msg)

    def money(cents):
        return eur(cents/100)

    extra=sum(prices.get(k,0) for k in EXTRAS)
    buy,sale,target=(prices.get(k) for k in ("buy","sale","target"))
    note="Montants par pièce, avant impôt. Les frais non indiqués sont supposés nuls."
    if sale is None or buy is None:
        if buy is None and sale is None:
            return unclear
        if target is None:
            return reply("Quel prix d’achat par pièce ?" if buy is None else "À quel prix comptes-tu revendre la pièce ?")
        if sale is None:
            result="Prix de vente minimum · "+money(buy+target+extra)
        else:
            cap=sale-target-extra
            result="Prix d’achat maximum · "+money(cap) if cap>=0 else "Objectif impossible à ce prix de vente, même avec un achat gratuit."
        return reply(result+f"\nBénéfice visé · {money(target)}\nFrais indiqués · {money(extra)}\n"+note)
    cost=buy+extra
    gain=sale-cost
    lines=[f"{'Bénéfice' if gain>=0 else 'Perte'} par pièce · {money(abs(gain))}",
           f"Vente {money(sale)} − achat {money(buy)} − frais {money(extra)}",
           f"Seuil de rentabilité · {money(cost)}"]
    if sale:
        lines.append(f"Marge sur prix de vente · {gain/sale:.1%}".replace(".",","))
    if cost:
        lines.append(f"Rendement sur coût total · {gain/cost:.1%}".replace(".",","))
    if target is not None:
        lines.append(f"Pour dégager {money(target)}, vends au moins à {money(cost+target)}.")
    return reply("\n".join(lines+[note]))
