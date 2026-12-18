"""Point d’entrée du copilote. Seuls les contrôles explicites peuvent valider une opération."""
import re
import sqlite3

import analyste_local
import recherche_locale
import assistant_actions as actions
import coach
import conversation_fr
import ia_locale
import lecture_fr
from copilot import plain

HELP = """Dis « mon briefing » pour les priorités, « retiens mon budget de 90 € » pour ta stratégie ou « ajoute une vente pull à 60 €, achat 20 € ». Pour une correction, nomme la fiche ou le filtre.
Chaque enregistrement demande une confirmation. Tu peux dire « annule la dernière modification » pendant 10 minutes. Aucune commande Vinted ne part du chat."""


def dispatch(con,cfg,payload,today):
    q=plain(payload["question"])
    sid=actions.client(payload)
    if payload.get("mode")=="briefing":
        return analyste_local.briefing(con,today,quiet=True)
    if payload.get("mode")=="photo":
        if sid:
            with actions.LOCK:
                actions.PENDING.pop(sid,None)
        import vision_locale
        return vision_locale.analyze(payload.get("image"))
    control=actions.control(con,payload)
    if control:
        return control
    if payload.get("mode")=="reset":
        return actions.message("Conversation effacée.")
    if q in ("aide","commandes","que peux tu faire","tu sais faire quoi","comment ca marche"):
        return actions.message(HELP,options=["Mon briefing","Ma stratégie","Ouvre mon stock"])
    if q in ("analyse cette photo","analyse la photo","analyse cette image","regarde cette photo","analyse les photos"):
        return actions.message("Sélectionne la photo de l’annonce à analyser. L’analyse se fait sur ce Mac.",choosePhoto=True,clarify=True)
    next_step=recherche_locale.follow(con,cfg,payload)
    if next_step:
        if next_step.get("context",{}).get("kind")=="filter" and sid:
            return actions.stage(sid,actions.new_draft(con,next_step["context"],today),next_step)
        return next_step
    result=actions.actions(con,payload,today)
    if isinstance(result,actions.Proposal):
        return actions.stage(sid,result)
    if result:
        return result
    if re.search(r"\b(?:achete moi|supprime|efface|active|desactive|deverrouille|auto buy|autobuy|envoie|commande|mot de passe|token|secret|paie maintenant)\b",q):
        return ia_locale.respond(con,cfg,payload,today)
    if re.search(r"\b(?:puis|et aussi|ensuite)\b",q):
        parts=re.split(r"\s+(?:puis|et aussi|ensuite)\s+",q)
        if len(parts)==2 and re.match(r"(?:(?:je |la )?(?:revends?|revente|revendre|vente)|avec \d+ (?:euros? )?de frais)\b", parts[1]):
            estimate=coach.simulate(payload["question"])
            if estimate and not payload.get("article"):
                return estimate
        if 2<=len(parts)<=3:
            lines=[]
            scope=payload["context"]
            for part in parts:
                obj=analyste_local.respond(con,cfg,{"question":part},today)
                if not obj:
                    obj=coach.respond(con,cfg,{"question":part,"context":scope},today)
                if not obj or obj.get("clarify") or obj.get("action") or obj.get("picks"):
                    return actions.message("Donne-moi ces demandes séparément pour conserver tous les critères. Je n’ai rien modifié.")
                lines.append(obj["message"])
                scope=obj.get("context",{})
            return actions.message("\n\n".join(lines),context=scope,topic=obj.get("topic",""))
    resolved=lecture_fr.resolve(con,cfg,payload,today) or conversation_fr.resolve(con,cfg,payload,today)
    if resolved:
        return resolved
    result=analyste_local.respond(con,cfg,payload,today)
    if result:
        return result
    result=ia_locale.respond(con,cfg,payload,today=today)
    ctx=result.get("context") or {}
    if ctx.get("kind")=="search" and ctx.get("key")=="brouillon":
        fields=ctx["fields"].copy()
        fields["query"]=re.sub(r"\b(vestes|pulls|blousons|pantalons|chemises|robes|manteaux|sacs)\b",lambda m:m[1][:-1],fields.get("query",""))
        fields["query"]=re.sub(r"\b(?:interessantes?|rentables?|pas cheres?)$","",fields["query"]).strip()
        return recherche_locale.list_matches(con,cfg,fields)
    if sid and ctx.get("key")=="brouillon" and not result.get("action") and ctx.get("kind") in ("item","filter","transfer"):
        return actions.stage(sid,actions.new_draft(con,ctx,today),result)
    return result


def respond(con,cfg,payload,today=None):
    if not isinstance(payload.get("context"),dict):
        payload=dict(payload,context={})
    try:
        today=today or coach.date.today()
        result=dispatch(con,cfg,payload,today)
        return conversation_fr.remember(payload["context"],result,today)
    except (ValueError,TypeError,KeyError,OverflowError,IndexError,AttributeError,RecursionError) as exc:
        # Les erreurs des bibliothèques et champs arbitraires ne sont jamais renvoyées.
        safe=str(exc)
        if type(exc) is ValueError and safe.startswith(("Le ","La ","Les ","Un ","Une ","Ce ","Cette ","Doublon ","Montant ","Indique ","Précise ","Vérifie ","Ouvre ","Virement ","Configuration ","Écriture ")):
            return actions.message(safe[:240])
        return actions.message("Je ne peux pas valider ces informations. Vérifie le titre, la date et les montants.")
    except (sqlite3.Error,OSError):
        return actions.message("Opération non vérifiée. Consulte les données actuelles avant de réessayer.")
