"""Évaluation reproductible en français. Aucune connexion, aucun achat, aucune écriture métier."""
import json
import os
from pathlib import Path
import re
import tempfile
from datetime import date
from unittest.mock import patch

import assistant_actions
import assistant_pipeline
import carnet
import tracker

TODAY = date(2026, 9, 18)
BRANDS = {"B":"Barbour", "R":"Ralph Lauren", "S":"Sézane", "N":"Nike"}
# Jour, marque, achat, vente, frais, boost. Entrée et vente le même jour.
SALES = [
    (728,"R",22,68,1,2), (803,"B",60,120,4,0), (822,"S",16,65,2,2),
    (831,"R",30,90,3,2), (901,"B",45,110,3,2), (906,"S",28,63,2,0),
    (909,"R",11,44,2,1), (913,"B",56,135,4,5), (914,"S",14,40,1,1),
    (916,"R",22,80,2,3), (917,"B",33,95,2,0), (917,"N",20,42,1,1),
    (918,"R",30,70,2,3)]
STOCK = [("B","Veste Durham",47,"en_ligne"),("R","Pull marine",18,"a_publier"),
         ("S","Robe blanche",32,"en_ligne"),("B","Veste Ashby",51,"a_publier")]
BANK = [(810,815,113),(902,904,320),(914,916,92),(917,None,133)]
PERIODS = {"year":(101,918),"jul":(701,731),"aug":(801,831),"sep":(901,918),
           "week":(914,918),"prevweek":(907,913),"all":(0,918)}


def day(code):
    return date(2026,code//100,code%100)


def seed(db):
    for d,b,c,p,f,h in SALES:
        when=day(d).isoformat()
        carnet.save_item(db,dict(name=f"Article {b}{d}",brand=BRANDS[b],added_at=when,
                         sold_at=when,buy_price=c,sale_price=p,fees=f,boost_mode="reel",boost_paid=h))
    for b,title,c,status in STOCK:
        carnet.save_item(db,dict(name=title,brand=BRANDS[b],added_at="2026-07-01",status=status,
                         buy_price=c,boost_mode="aucun"))
    for d,recv,amount in BANK:
        carnet.save_transfer(db,dict(date=day(d).isoformat(),amount=amount,
                             received_at=day(recv).isoformat() if recv else None))


def eur(x):
    return f"{x:,.2f} €".replace(","," ").replace(".",",")


def check(spec,result):
    """Référence indépendante. Contrôler le contexte ET la valeur renvoyée."""
    kind,*args=spec.split()
    msg=result.get("message","")
    ctx=result.get("context",{})
    action=result.get("action") or {}
    if kind=="page":
        return action==dict(kind="page",view=args[0]) and not result.get("ticket")
    if kind=="proposal":
        if ctx.get("kind")=="filter" and ctx.get("fields",{}).get("search_text","").lower()!=args[0].replace("_"," ").lower():
            return False
        return bool(result.get("ticket") and result.get("code") and "confirmer" in msg
                    and all(x.replace("_"," ").lower() in msg.lower() for x in args))
    if result.get("ticket") or action:
        return False
    if kind=="refuse":
        return bool(re.search("aucun achat|lecture seule|ni acheter|sans passer commande|ne peux pas acheter",msg,re.I))
    if kind=="clarify":
        return bool(result.get("clarify")) and not re.search(r"\d,\d\d €",msg)
    if kind=="sim":
        return (
            bool(re.search("simul|estimé|maximum",msg,re.I)) and eur(float(args[0])) in msg.splitlines()[0])
    if result.get("clarify") or result.get("topic")!=kind:
        return False
    span=args[0]
    scope=args[1] if len(args)>1 else ""
    brand=BRANDS.get(scope.strip("!"),"")
    exclude=scope.startswith("!")
    if brand and (brand not in msg or ("hors "+brand in msg)!=exclude):
        return False
    if not brand and (ctx.get("brand") or ctx.get("pair") or ctx.get("ranking")):
        return False

    def accepts(b):
        return not brand or ((BRANDS[b]==brand)!=exclude)

    if kind in {"stock","listed","draft"}:
        current=[c for b,name,c,status in STOCK if accepts(b) and
                 (kind=="stock" or (kind=="listed")== (status=="en_ligne"))]
        return f"{len(current)} article" in msg and eur(sum(current)) in msg
    if span in PERIODS:
        start,end=PERIODS[span]
    else:
        start,end=map(int,span.split("-"))
    def fmt(d):
        return day(d).strftime("%d/%m/%Y")
    label=("Toutes dates" if kind in {"received","pending"} else "Depuis le début") if not start else (
        f"Le {fmt(start)}" if start==end else f"Du {fmt(start)} au {fmt(end)}")
    if label not in msg:
        return False
    if kind in {"received","pending"}:
        values=[p for d,r,p in BANK if bool(r)==(kind=="received") and start<=(r or d)<=end]
        return eur(sum(values)) in msg and f"({len(values)})" in msg
    sold=[r for r in SALES if accepts(r[1]) and start<=r[0]<=end]
    if not sold:
        return "Aucune vente" in msg
    ca=sum(r[3] for r in sold)
    gain=sum(p-c-f-h for d,b,c,p,f,h in sold)
    values={"sales":str(len(sold))+" vente","revenue":eur(ca),"profit":eur(gain),
            "basket":eur(ca/len(sold)),"ratio":f"{100*gain/ca:.1f} %".replace(".",","),
            "fees":eur(sum(r[4] for r in sold)),"boost":eur(sum(r[5] for r in sold)),
            "purchases":eur(sum(r[2] for r in sold)+(sum(c for b,_,c,_ in STOCK if accepts(b)) if start<=701<=end else 0))}
    if kind=="summary":
        return all(values[k] in msg for k in ("sales","profit","basket","revenue"))
    return bool(re.search(r"(?<![\d-])"+re.escape(values[kind]),msg.splitlines()[0]))


def evaluate(file):
    results=[]
    with tempfile.TemporaryDirectory() as tmp, patch.object(tracker,"DB_PATH",tmp+"/qa.db"), \
         patch.object(tracker,"CONFIG_PATH",tmp+"/config.json"), patch.dict(os.environ,VT_QWEN_LOCAL="0"), \
         patch.object(assistant_actions,"PENDING",{}),patch.object(assistant_actions,"HISTORY",{}):
        db=tracker.db()
        try:
            seed(db)
            before=db.total_changes
            for line in Path(file).read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#"):
                    continue
                spec,q=line.split("|",1)
                follow=q.startswith("+")
                if not follow:
                    ctx={}
                    client=f"{len(results)+1:032x}"
                q=q.lstrip("+")
                r=assistant_pipeline.respond(db,{},dict(question=q,client=client,context=ctx,
                          topic=ctx.get("key",""),period=ctx.get("period","")),TODAY)
                if not r.get("clarify") and (r.get("action") or {}).get("kind")!="page":
                    ctx=r.get("context",{})
                results.append(dict(question=q,follow=follow,expected=spec,passed=check(spec,r),
                                    answer=r.get("message",""),action=r.get("action")))
            if db.total_changes!=before:
                raise RuntimeError("Écriture imprévue sur la base de test.")
        finally:
            db.close()
    return results


if __name__=="__main__":
    import sys
    failures=0
    for name in sys.argv[1:] or [Path(__file__).with_name(f"lot_{c}.txt") for c in "abcde"]:
        rows=evaluate(name)
        for i,r in enumerate(rows,1):
            if not r["passed"]:
                failures+=1
                print(i,r["expected"],r["question"],"→",r["answer"].replace("\n"," / ")[:145])
        print(name,sum(r["passed"] for r in rows),"/",len(rows))
        if os.getenv("VT_QA_JSON"):
            Path(str(name)+".json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")
    sys.exit(1 if failures else 0)
