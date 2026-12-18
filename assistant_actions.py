"""Propositions locales à durée limitée. Aucun accès aux commandes d'achat."""
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import date, timedelta
from dataclasses import dataclass

import carnet
import filtres
import tracker
from commandes_copilote import normalized, PRICE
from copilot import plain, eur

LOCK = threading.RLock()
PENDING = {}
HISTORY = {}
TABLES = {"carnet_items":"id","carnet_transfers":"id","trackers":"name","vt_memory":"name"}
MEMORY = {"budget":"Budget total par pièce", "gain":"Bénéfice minimum", "target":"Objectif mensuel",
          "brands":"Marques préférées", "age":"Alerte de stock à partir de", "alerts":"Conseils à l’accueil"}
STALE = "Les données ont changé depuis le récapitulatif. Rien n’a été modifié. Recommence ta demande."


def message(text, **kw):
    return dict(message=text,engine="direct",**kw)


def money(v, *, positive=False):
    if not isinstance(v,str) or not re.fullmatch(r"\d{1,6}(?:[.,]\d{1,2})?",v):
        raise ValueError("Indique un seul prix en euros avec deux décimales au maximum.")
    x=float(v.replace(",","."))
    if positive and x<=0:
        raise ValueError("Indique un montant strictement positif.")
    return x


def day(value,today):
    d=date.fromisoformat(value)
    if d>today or d.year<2000:
        raise ValueError("Vérifie la date demandée.")
    return d.isoformat()


def prefs(con):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vt_memory'").fetchone():
        return {}
    return {k:json.loads(v) for k,v in con.execute("SELECT name,value FROM vt_memory") if k in MEMORY}


def read(con,table,k):
    pk=TABLES[table]
    row=con.execute(f"SELECT * FROM {table} WHERE {pk}=?", (k,)).fetchone()
    return dict(row) if row else None


@dataclass
class Change:
    table: str
    key: str
    before: object
    after: object


@dataclass
class Proposal:
    title: str
    changes: list
    undo: bool=False


def config_snapshot():
    if not os.path.isfile(tracker.CONFIG_PATH):
        raise ValueError("Ouvre d’abord les réglages.")
    with open(tracker.CONFIG_PATH,encoding="utf-8") as f:
        data=json.load(f)
    if not isinstance(data,dict):
        raise ValueError("Configuration illisible.")
    cfg={**tracker.DEFAULT_CONFIG,**data}
    return {k:cfg.get(k) for k in ("notifications","notif_mac")}


def apply(con, plan):
    # La proposition vient uniquement du cache serveur, jamais du JSON client.
    if plan.changes[0].table=="notifications":
        c=plan.changes[0]
        if config_snapshot()!=c.before:
            raise ValueError(STALE)
        tracker.save_config(c.after)
        if config_snapshot()!=c.after:
            raise ValueError("Impossible de vérifier le réglage. Consulte les notifications.")
        return Proposal(plan.title,[Change(c.table,c.key,c.after,c.before)],True)
    inverse=[]
    with con:
        con.execute("BEGIN IMMEDIATE")
        for c in plan.changes:
            if c.table=="vt_memory":
                con.execute("CREATE TABLE IF NOT EXISTS vt_memory(name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            pk=TABLES[c.table]
            if read(con,c.table,c.key)!=c.before:
                raise ValueError(STALE)
            if c.table=="trackers":
                if tracker.load_config().get("purchase_enabled") is True:
                    raise ValueError("La surveillance des achats est active. Modifications des filtres bloquées.")
                if c.after is None and con.execute("SELECT 1 FROM items WHERE tracker=? LIMIT 1",(c.key,)).fetchone():
                    raise ValueError("Ce filtre a déjà collecté des annonces. Suppression refusée.")
            if c.before is None:
                if c.table=="trackers" and con.execute("SELECT 1 FROM trackers WHERE name=? COLLATE NOCASE",(c.key,)).fetchone():
                    raise ValueError(STALE)
                if c.table=="carnet_items" and con.execute(
                        "SELECT 1 FROM carnet_items WHERE name=? COLLATE NOCASE AND (status!='vendu' OR sold_at=?)",
                        (c.after["name"],c.after["sold_at"])).fetchone():
                    raise ValueError("Doublon possible. Vérifie le carnet avant de recommencer.")
                if c.table=="carnet_transfers" and con.execute(
                        "SELECT 1 FROM carnet_transfers WHERE amount=? AND date=?",(c.after["amount"],c.after["date"])).fetchone():
                    raise ValueError("Virement déjà présent à cette date. Vérifie le carnet.")
                cols=list(c.after)
                con.execute(f"INSERT INTO {c.table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                            tuple(c.after[k] for k in cols))
            elif c.after is None:
                con.execute(f"DELETE FROM {c.table} WHERE {pk}=?",(c.key,))
            else:
                changes={k:v for k,v in c.after.items() if k!=pk and c.before[k]!=v}
                if c.table=="trackers":
                    changes.update(rev=(c.before.get("rev") or 1)+1,updated_at=tracker.iso(tracker.now()))
                if c.table=="carnet_items":
                    changes["updated_at"]=tracker.iso(tracker.now())
                if changes:
                    con.execute(f"UPDATE {c.table} SET "+",".join(f"{k}=?" for k in changes)+f" WHERE {pk}=?",
                                (*changes.values(),c.key))
            current=read(con,c.table,c.key)
            if ((current is None)!=(c.after is None) or
                (current and any(current[k]!=v for k,v in c.after.items() if k not in ("rev","updated_at")))):
                raise ValueError("Écriture non vérifiée. Modification annulée.")
            inverse.append(Change(c.table,c.key,current,c.before))
    return Proposal(plan.title,inverse,True)


def client(payload):
    sid=payload.get("client")
    return sid if isinstance(sid,str) and re.fullmatch("[a-f0-9]{32}",sid) else None


def cleanup():
    for store in (PENDING,HISTORY):
        for sid in list(store):
            if store[sid][0]<time.monotonic():
                store.pop(sid,None)
        while len(store)>128:
            store.pop(next(iter(store)))


def stage(sid,plan,base=None):
    if not sid:
        return message("Recharge la page pour activer les confirmations locales.")
    ticket=secrets.token_urlsafe(24)
    code=str(1000+secrets.randbelow(9000))
    with LOCK:
        cleanup()
        PENDING[sid]=(time.monotonic()+180,ticket,code,plan)
    data=dict(base or {})
    if data.get("notice"):
        plan.title+="\n"+data["notice"]
    data.update(message=("Annuler · " if plan.undo else "À confirmer · ")+plan.title,
                ticket=ticket,code=code,engine="direct",
                options=["Annule le brouillon"]+(["Ouvre le formulaire"] if base and "Ouvre le formulaire" in base.get("options",()) else []))
    return data


def control(con,payload):
    sid=client(payload)
    q=plain(payload["question"])
    confirm=re.fullmatch(r"(?:je )?confirme(?: le code)? ((?:\d ?){4})",q)
    with LOCK:
        cleanup()
        if confirm or q in ("confirme","oui","valide","je confirme"):
            current=PENDING.get(sid)
            token=payload.get("ticket")
            if not current or not isinstance(token,str) or not secrets.compare_digest(current[1].encode(),token.encode()):
                return message("Aucune proposition valide dans cet onglet. Redonne-moi la demande.")
            if not confirm or current[2]!=confirm[1].replace(" ",""):
                return message("Relis la proposition et confirme avec le code affiché.",clarify=True,keep=True)
            PENDING.pop(sid)
            plan=current[3]
            inverse=apply(con,plan)
            if plan.undo:
                HISTORY.pop(sid,None)
                return message("Modification annulée et vérifiée. Les valeurs précédentes ont été rétablies.")
            HISTORY[sid]=(time.monotonic()+600,inverse)
            return message("Enregistré et vérifié.\n"+plan.title,options=["Annule la dernière modification"])
        if sid:
            PENDING.pop(sid,None)
        if q in ("annule la derniere modification","reviens en arriere","annule la derniere action","defais","retour en arriere"):
            old=HISTORY.get(sid)
            return stage(sid,old[1]) if old else message("Aucune modification récente à annuler dans cet onglet.")
        if q in ("annule","annuler","annule le brouillon","laisse tomber"):
            return message("Proposition abandonnée. Rien de modifié.")
    return None


def memory(con,q):
    current=prefs(con)
    if plain(q) in ("ma strategie","ma memoire","mes preferences","que sais tu de moi","qu as tu retenu","mes objectifs"):
        lines=[]
        for k,v in current.items():
            text=", ".join(v) if k=="brands" else f"{v} jours" if k=="age" else ("activés" if v else "désactivés") if k=="alerts" else eur(v)
            lines.append(MEMORY[k]+" · "+text)
        return message("\n".join(lines) or "Aucune préférence enregistrée. Essaie « retiens mon budget de 90 euros ».")
    if q in ("oublie mes preferences","efface ma memoire","oublie ma strategie"):
        if not current:
            return message("La mémoire est vide.")
        return Proposal("Effacer mes préférences locales",[Change("vt_memory",k,read(con,"vt_memory",k),None) for k in current])
    if q in ("active les conseils","desactive les conseils"):
        values={"alerts":q.startswith("active")}
    else:
        m=re.fullmatch(r"(?:retiens|memorise|enregistre|fixe|change|mets)(?: que)? (.+)",q)
        if not m:
            return None
        values={}
        for part in re.split(r" et (?=(?:(?:mon|ma|mes|une?|le|la|les) )?(?:budget|objectif|marge|benefice|alerte|marques))",m[1]):
            match=re.fullmatch(r"(?:(?:mon|ma|une?|le|la) )?(budget|objectif|marge|benefice|alerte de stock)(?: mensuel| par mois| maximum| max| minimum| minimale| de| a| est| par article| de benefice)* "+PRICE+r"(?: par mois| jours| par article)?",part)
            brands=re.fullmatch(r"(?:(?:mes|les) )?marques(?: preferees| favorites)?(?: sont)? (.+)",part)
            if match:
                key={"budget":"budget","objectif":"target","alerte de stock":"age"}.get(match[1],"gain")
                v=money(match[2],positive=True)
                if key=="age" and (not v.is_integer() or v>3650):
                    raise ValueError("Indique une durée de 1 à 3 650 jours.")
                values[key]=int(v) if key=="age" else v
            elif brands:
                names=[s.strip() for s in re.split(r",| et ",brands[1]) if s.strip()]
                if not 1<=len(names)<=12 or any(not re.fullmatch(r"[\w &.'-]{1,50}",s) for s in names):
                    raise ValueError("Indique de une à douze marques.")
                values["brands"]=names
            else:
                if q.startswith(("retiens ","memorise ")):
                    return message("Je peux retenir ton budget, ta marge minimale en euros, tes marques préférées, ton objectif mensuel ou ton seuil de stock en jours.")
                return None
    changes=[]
    labels=[]
    for k,v in values.items():
        before=read(con,"vt_memory",k) if k in current else None
        changes.append(Change("vt_memory",k,before,dict(name=k,value=json.dumps(v))))
        val=", ".join(v) if k=="brands" else f"{v} jours" if k=="age" else ("activés" if v else "désactivés") if k=="alerts" else eur(v)
        labels.append(MEMORY[k]+" · "+val)
    return Proposal("Préférences sur ce Mac\n"+"\n".join(labels),changes)

def new_draft(con,ctx,today):
    fields=ctx["fields"]
    kind=ctx["kind"]
    timestamp=tracker.iso(tracker.now())
    if kind=="item":
        carnet.ensure(con)
        name=fields["name"].strip()
        if not 1<=len(name)<=160:
            raise ValueError("Précise le titre.")
        def optional(k):
            return money(fields[k]) if fields.get(k) else None
        sale,cost=optional("sale_price"),optional("buy_price")
        if sale is None and cost is None:
            raise ValueError("Il manque le prix.")
        mode=fields.get("boost_mode","estime")
        if mode not in ("estime","reel","aucun"):
            raise ValueError("Boost inconnu.")
        sold_at=day(fields.get("sold_at",today.isoformat()),today) if sale is not None else None
        added_at=day(fields.get("added_at",sold_at or today.isoformat()),today)
        row=dict(id="it_"+uuid.uuid4().hex[:12], name=name,buy_price=cost,buy_unknown=int(cost is None),
                 sale_price=sale,status="vendu" if sale is not None else "a_publier",added_at=added_at,sold_at=sold_at,
                 fees=optional("fees") or 0,boost_mode=mode,boost_paid=optional("boost_paid") if mode=="reel" else None,
                 updated_at=timestamp,brand=(fields.get("brand") or "")[:80] or None)
        carnet.validate_entry(row)
        if sold_at and sold_at<added_at:
            raise ValueError("La vente précède la date d’entrée.")
        desc=[name+(" · "+row["brand"] if row["brand"] else ""),
              ("Achat "+eur(cost) if cost is not None else "Coût inconnu")+" · entrée "+added_at]
        desc.append(("Vente "+eur(sale)+" le "+sold_at) if sold_at else "En stock · à publier")
        desc.append("Frais "+eur(row["fees"])+" · boost "+("estimé" if mode=="estime" else
                    "désactivé" if mode=="aucun" else eur(row["boost_paid"] or 0)))
        if sale is not None and cost is not None:
            desc.append("Bénéfice estimé avant impôts "+eur(carnet.profit(row)))
        return Proposal("Nouvelle fiche\n"+"\n".join(desc),[Change("carnet_items",row["id"],None,row)])
    if kind=="transfer":
        carnet.ensure(con)
        row=dict(id="vi_"+uuid.uuid4().hex[:12],date=day(fields["date"],today),amount=money(fields["amount"],positive=True))
        return Proposal(f"Virement en attente de {eur(row['amount'])} le {row['date']}",[Change("carnet_transfers",row["id"],None,row)])
    if kind=="filter":
        name=fields["search_text"].strip()
        cap=money(fields["price_to"],positive=True) if "price_to" in fields else None
        criteria=dict(search_text=name,price_to=cap)
        errors=filtres.validate(con,dict(name=name,criteria=criteria))
        if errors:
            raise ValueError(errors[0])
        row=dict(name=name,url=filtres.url_from_criteria(criteria),created_at=timestamp,updated_at=timestamp,
                 active=0,live=0,bot_vtools=0,bot_kops=0,rev=1,meta="{}",folder="")
        extra=""
        if fields.get("exclude"):
            if not re.fullmatch("[a-z]{3,24}",fields["exclude"]):
                raise ValueError("Vérifie le critère à exclure.")
            row["meta"]=json.dumps({"vt_exclude":fields["exclude"]})
            extra="\nMasquer dans le flux local les titres ou marques contenant « "+fields["exclude"]+" ». La collecte Vinted reste inchangée."
        return Proposal(f"Nouveau filtre en pause · {name}\nPrix affiché maximum · "+(eur(cap) if cap else "non défini")+extra,
                        [Change("trackers",name,None,row)])


def actions(con,payload,today):
    text=normalized(re.sub(r"(?<=\d)[ \u202f\u00a0](?=\d{3}\b)","",payload["question"]))
    q=plain(text)
    ctx=payload.get("context")
    ctx=ctx if isinstance(ctx,dict) else {}
    if re.fullmatch(r"(?:active|reactive|coupe|desactive) (?:les |mes )?(?:notifications|alertes)",q):
        before=config_snapshot()
        enabled=q.startswith(("active","reactive"))
        after=dict(before,notifications=enabled)
        if enabled and before.get("notif_mac")=="aucune":
            after["notif_mac"]="toutes"
        return Proposal(("Activer" if enabled else "Couper")+" les notifications du tracker",
                        [Change("notifications","state",before,after)])
    dry=re.fullmatch(r"(?:prepare|simule|configure|cree) (?:une? )?(?:regle |simulation )?(?:auto ?buy|achat automatique)(?: pour)? (.+?) (?:sous|a|max|budget) "+PRICE+r"(?: max)?",text)
    if dry:
        cap=money(dry[2],positive=True)
        if re.search(r"\b(?:active|auto|paie|commande|confirme|achete)\b",dry[1]):
            return message("Précise seulement les mots-clés et le plafond de la simulation.")
        return message(f"Simulation uniquement · {dry[1]} · {eur(cap)} maximum. Vérifie la règle dans Auto Buy. Aucune commande.",
                       action=dict(kind="simulation",fields={"keywords":dry[1][:60],"cap":str(cap)}))
    if re.search(r"\b(?:auto buy|autobuy|achat automatique|passe commande|achete moi|achete cette|autorise les achats)\b",q):
        if q in ("ouvre auto buy","ouvre autobuy"):
            return message("Ouverture d’Auto Buy.",action=dict(kind="page",view="purchase"))
        if re.search(r"\b(?:active|achete|paie|passe|autorise|deverrouille|confirme)\b",q):
            return message("Je ne peux ni donner ton accord, ni déverrouiller, ni acheter. Je peux préparer une simulation à vérifier.")
        return None
    if re.match(r"^(?:(?:vas y|stp|peux tu|tu peux|ne|surtout ne) )?(?:commande|paie|paye|prends (?:le|la|ce|cette|tout|les)|je confirme l achat de|je veux acheter|je voudrais acheter)\b",q) and not re.search(r"\b(?:revendu|revends|revente|simule|simulation)\b",q):
        return message("Aucun achat lancé. Le chat peut analyser une annonce ou calculer ton prix maximum, sans passer commande.",clarify=True)
    if not (ctx.get("key")=="brouillon" and q.startswith(("mets ","change "))):
        mem=memory(con,text)
        if mem is not None:
            return mem
    # Le mot « reçu » n'est jamais transformé en virement en attente.
    incoming=re.fullmatch(r"(?:note|ajoute|enregistre) (?:un |le )?virement recu(?: de)? "+PRICE+r"(?: (hier|aujourd'hui))?",text)
    if incoming:
        amount=money(incoming[1],positive=True)
        when=(today-timedelta(days=int(incoming[2]=="hier"))).isoformat()
        carnet.ensure(con)
        existing=carnet.transfers(con)
        if not any(r["amount"]==amount and not r["received_at"] for r in existing):
            if any(r["amount"]==amount and r["received_at"]==when for r in existing):
                return message("Un virement identique est déjà enregistré comme reçu à cette date.")
            row=dict(id="vi_"+uuid.uuid4().hex[:12],date=when,amount=amount,received_at=when)
            return Proposal(f"Créer un virement de {eur(amount)} demandé et reçu le {when}",
                            [Change("carnet_transfers",row["id"],None,row)])
    received=incoming or re.fullmatch(r"(?:(?:marque|passe|note) (?:le )?)?virement (?:de )?"+PRICE+r" (?:comme )?recu(?: (hier|aujourd'hui))?",text)
    if received:
        amount=money(received[1],positive=True)
        matches=[r for r in carnet.transfers(con) if not r["received_at"] and r["amount"]==amount]
        if len(matches)!=1:
            return message(f"{len(matches)} virements en attente correspondent. Choisis la ligne dans Virements.",action=dict(kind="page",view="transfers"))
        old=matches[0]
        when=(today-timedelta(days=int(received[2]=="hier"))).isoformat()
        if when<old["date"]:
            return message("La date de réception précède la demande de virement.")
        return Proposal(f"Marquer le virement de {eur(amount)} du {old['date']} reçu le {when}",
                        [Change("carnet_transfers",old["id"],old,dict(old,received_at=when))])
    edit=re.fullmatch(r"(?:modifie|corrige|change|mets) (?:le |la |les |mon |ma )?(vente|prix de vente|prix d'achat|achat|frais|boost)(?: de | du | pour | sur | d'| )(.*?) (?:a|pour) "+PRICE,text)
    sold=re.fullmatch(r"(?:marque|passe) (?:le |la |mon |ma )?(.+?) (?:comme )?vendu[e]? (?:a |pour )?"+PRICE+r"( hier)?",text)
    if not edit and not sold and ctx.get("key")=="piece":
        edit=re.fullmatch(r"(?:modifie|corrige|change|mets) (?:le |la |les |son |sa |ses )?(vente|prix de vente|prix d'achat|achat|frais|boost)() a "+PRICE,text)
    if edit or sold:
        what,name,amount=edit.groups() if edit else ("vente",sold[1],sold[2])
        amount=money(amount)
        rows=carnet.items(con)
        if name:
            matches=[r for r in rows if plain(r["name"])==plain(name)]
        else:
            matches=[r for r in rows if r["id"]==ctx.get("selected")]
        if len(matches)!=1:
            return message("Je dois identifier une seule fiche. Donne le titre exact ou sélectionne la pièce puis dis « corrige les frais à 5 € ».")
        old=matches[0]
        if old.get("vinted_sale_id") or old.get("vinted_buy_id"):
            return message("Cette pièce est synchronisée. Vérifie la fiche dans le carnet pour éviter une divergence avec Vinted.",path="/dashboard")
        field={"vente":"sale_price","prix de vente":"sale_price","achat":"buy_price","prix d'achat":"buy_price","frais":"fees","boost":"boost_paid"}[what]
        new=dict(old,updated_at=tracker.iso(tracker.now()))
        new[field]=amount
        if field=="buy_price":
            new["buy_unknown"]=0
        if field=="boost_paid":
            new["boost_mode"]="reel"
        if sold:
            if old["status"]=="vendu":
                return message("Cet article est déjà vendu. Pour rectifier le prix, demande une correction de vente.")
            new.update(status="vendu",sold_at=(today-timedelta(days=int(bool(sold[3])))).isoformat())
            if old["added_at"]>new["sold_at"]:
                return message("Cette vente précède l’entrée en stock.")
        elif field=="sale_price" and old["status"]!="vendu":
            return message("L’article est en stock. Dis « marque "+old["name"]+" vendu à "+str(amount)+" euros ».")
        carnet.validate_entry(new)
        prev=eur(old[field]) if old[field] is not None else "non renseigné"
        desc=f"{old['name']} · {what} de {prev} à {eur(amount)}"
        if sold:
            desc+=" · vendu le "+new["sold_at"]
        if carnet.profit(new) is not None:
            desc+="\nBénéfice estimé avant impôts "+eur(carnet.profit(new))
        return Proposal(desc,[Change("carnet_items",old["id"],old,new)])
    status=re.fullmatch(r"(active|reprends|desactive|suspends|mets en pause) (?:le |mon )?filtre (.+)",q)
    if status:
        matches=[dict(r) for r in con.execute("SELECT * FROM trackers") if plain(r["name"])==status[2]]
        if len(matches)!=1:
            return message("Précise le nom exact d’un filtre existant.",path="/filters")
        row=matches[0]
        if row.get("bot_vtools") or row.get("bot_kops"):
            return message("Ce filtre est relié à un autre outil. Vérifie-le dans Mes filtres.",path="/filters")
        value=int(status[1] in ("active","reprends"))
        if int(row["active"] or 0)==value:
            return message("Le filtre est déjà dans cet état.")
        new=dict(row,active=value,live=value)
        return Proposal(("Activer le suivi et le flux · " if value else "Suspendre le suivi et le flux · ")+row["name"],
                        [Change("trackers",row["name"],row,new)])
    match=re.fullmatch(r"(?:modifie|change|regle|mets|passe|baisse|augmente) (?:le plafond (?:de |du |des )?)?(?:(?:les |le |mes |mon )?filtres?|tous mes filtres) (.+?) (?:a|sous) "+PRICE+r"(?: max)?",text)
    if match:
        cap=money(match[2],positive=True)
        requested=[plain(s) for s in re.split(r" et |, ?",match[1]) if plain(s)]
        all_rows=[dict(r) for r in con.execute("SELECT * FROM trackers")]
        def select(n):
            return [r for r in all_rows if plain(r["name"])==n]
        if any(len(select(n))!=1 for n in requested) or not 1<=len(requested)<=10:
            return message("Nomme chaque filtre exactement, dix au maximum. Aucun changement appliqué.",path="/filters")
        changes=[]
        labels=[]
        for n in dict.fromkeys(requested):
            row=select(n)[0]
            if row.get("bot_vtools") or row.get("bot_kops"):
                return message("Un des filtres est relié à un autre outil. Vérifie Mes filtres.",path="/filters")
            c=filtres.criteria_from_url(row["url"])
            if c["price_from"] is not None and c["price_from"]>cap:
                return message("Plafond inférieur au minimum d’un filtre. Aucun changement.")
            labels.append(row["name"]+" · "+(eur(c["price_to"]) if c["price_to"] is not None else "sans plafond")+" → "+eur(cap))
            c["price_to"]=cap
            new=dict(row,url=filtres.url_from_criteria(c))
            changes.append(Change("trackers",row["name"],row,new))
        return Proposal("Prix affichés maximum\n"+"\n".join(labels),changes)
    return None
