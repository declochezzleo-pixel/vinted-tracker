"""Évaluation du Copilote sur de vraies conversations, avec le vrai modèle local et une COPIE de la base.

    python3 evaluation_copilote.py /chemin/vers/un/dossier/de/test [numéros de conversations]

Le dossier doit contenir une copie `tracker.db` et un `config.json` sans secrets. Le programme refuse la base réelle.
Chaque question précise les outils acceptables et, si utile, des paramètres ou des mots attendus.
"""
import json
import os
import re
import sys
import time

ICI = os.path.dirname(os.path.abspath(__file__))

# (question, outils acceptés, vérifications). None = réponse sans outil. Clé « texte » : motif attendu dans la réponse.
CONVERSATIONS = [
    [("J'ai 300 € à investir, comment tu les répartirais cette semaine ?", "repartir_budget", dict(budget=300)), ("et avec 150 ?", "repartir_budget", dict(budget=150)), ("que des vestes", "repartir_budget", dict(type="veste"))],
    [("Je veux faire 3 000 € de bénéfice le mois prochain.", "plan_objectif", dict(benefice=3000)), ("cest realiste tu crois ?", "plan_objectif|", {}), ("et 1500 ?", "plan_objectif", dict(benefice=1500))],
    [("Trouve-moi une marque que personne ne connaît et qui se vend super bien en hiver.", "explorer_marche", dict(notoriete="confidentielle", saison="hiver")), ("Crée-moi un filtre pour celle-là.", "creer_filtre", {}), ("Mets plutôt 45 € maximum et uniquement homme.", "modifier_filtre", dict(prix_max=45, public="homme")), ("ok vas y", "", dict(texte="créé"))],
    [("J'ai acheté une veste Barbour 38 € hier avec 5 € de livraison.", "ajouter_article", dict(prix_achat=38, livraison=5)), ("Je viens de la vendre 110 €.", "vendre_article", dict(prix_vente=110))],
    [("Pourquoi je gagne moins que le mois dernier ?", "bilan", {}), ("donc cest la quantité le probleme", "bilan|", {}), ("comment je remonte la pente ?", "priorites|plan_objectif|voir_stock|repartir_budget|classer_ventes", {})],
    [("Si tu étais à ma place, tu ferais quoi aujourd'hui ?", "priorites", {}), ("ok mais par quoi je commence", "priorites||voir_stock", {})],
    [("slt cv ?", "", {}), ("tu sais faire quoi au juste", "", {})],
    [("cb jai fait de benef ce mois", "bilan", {}), ("et en novembre", "bilan", dict(periode="novembre")), ("cest quoi la diff entre les deux", "bilan", {}), ("et le CA ?", "bilan|", {})],
    [("c koi les fringues qui me raportent le + ?", "classer_ventes", {}), ("et par marque ?", "classer_ventes", dict(par="marque")), ("ma pire vente ?", "classer_ventes", dict(ordre="pires"))],
    [("combien jai dargent bloqué dans mon stock", "voir_stock", {}), ("ya quoi a publier", "voir_stock", dict(vue="a_publier")), ("lequel je publie en premier ?", "voir_stock||priorites", {})],
    [("compare barbour et schott stp", "analyser_marques", {}), ("laquelle est la plus rentable pour moi ?", "classer_ventes|analyser_marques", {}), ("et chevignon tu en penses quoi", "analyser_marques", {})],
    [("quelles marques montent en ce moment", "tendances", {}), ("ok fais un filtre avirex homme 60 balles max", "creer_filtre", dict(marques="Avirex", prix_max=60, public="homme")), ("non laisse tomber", "", dict(texte="abandonn|Rien"))],
    [("les vestes en cuir ça marche encore ?", "explorer_marche|explorer_categories|classer_ventes", {}), ("quelles marques viser ?", "explorer_marche", dict(type="cuir")), ("pour femme plutot", "explorer_marche", dict(public="femme"))],
    [("montre moi les meilleures affaires du flux", "voir_flux", {}), ("tu me conseille la premiere ?", "analyser_annonces|", {}), ("je propose combien au vendeur ?", "analyser_annonces|", {})],
    [("si j'achète 35 et que je revends 90 je gagne combien ?", "simuler", dict(prix_achat=35, prix_vente=90)), ("avec 6 de port", "simuler", dict(livraison=6)), ("et si je la vend que 60", "simuler", dict(prix_vente=60))],
    [("mes filtres servent à quelque chose ?", "voir_filtres", {}), ("lesquels sont inutiles", "voir_filtres", dict(vue="inutiles")), ("mets en pause alden", "gerer_filtres", dict(action="pause")), ("oui", "", dict(texte="pause"))],
    [("quels prix max je devrais changer sur mes filtres", "voir_filtres", dict(vue="a_ajuster")), ("mets {filtre1} a 50", "modifier_filtre", dict(prix_max=50)), ("et range le dans le dossier Hiver", "modifier_filtre", dict(dossier="Hiver"))],
    [("duplique le filtre {filtre2}", "gerer_filtres", dict(action="dupliquer")), ("supprime le filtre {filtre3}", "gerer_filtres", dict(action="supprimer")), ("oui", "", dict(texte="bouton"))],
    [("réactive le filtre {filtre_pause}", "gerer_filtres", dict(action="activer")), ("renomme {filtre4} en Sélection dames", "modifier_filtre", {})],
    [("les virements vinted que jattends ya combien", "virements", {}), ("jai recu celui de {virement}", "noter_virement", dict(action="recu", montant="{virement}"))],
    [("ajoute un virement de 120 euros d'aujourd'hui", "noter_virement", dict(action="ajouter", montant=120))],
    [("le {article1} je lai vendu 130 hier", "vendre_article", dict(prix_vente=130)), ("ah et jai payé 3 euros de boost dessus", "vendre_article|modifier_article", dict(boost=3))],
    [("ça y est {article2} est en ligne maintenant", "modifier_article", dict(statut="en_ligne")), ("en fait je lai payé 115", "modifier_article", dict(prix_achat=115))],
    [("supprime {article3} du carnet", "supprimer_article", {})],
    [("jai choppé un pull ralph lauren 12 euros aujourdhui", "ajouter_article", dict(prix_achat=12)), ("en fait c'était 14", "modifier_article|ajouter_article", dict(prix_achat=14))],
    [("j'ai acheté une veste", "ajouter_article|", dict(texte="\\?|combien|prix")), ("carhartt, 25 euros, avant hier", "ajouter_article", dict(prix_achat=25))],
    [("retiens que je ne fais que du homme", "memoire", dict(action="retenir")), ("tu sais quoi sur moi ?", "memoire|", {}), ("trouve moi des pulls a revendre", "explorer_marche", dict(public="homme")), ("oublie que je ne fais que du homme", "memoire", dict(action="oublier"))],
    [("le tracker marche bien là ?", "etat_tracker", {}), ("j'ai aucune notif pk", "etat_tracker|reglages", {}), ("coupe les notifications", "reglages", dict(cle="notifications")), ("remets la livraison estimée a 4 euros", "reglages", dict(cle="niche_livraison_eur"))],
    [("emmene moi sur le carnet", "ouvrir_page", {}), ("exporte mes donnees stp", "exporter", {})],
    [("qui sont les plus gros vendeurs de vestes en cuir", "vendeurs", {}), ("montre moi ce que vend {vendeur}", "vendeurs", dict(nom="{vendeur}")), ("suis le", "suivre", dict(action="vendeur"))],
    [("lance un scan schott cuir homme en europe", "lancer_scan", dict(zone="europe")), ("mes scans et favoris ?", "favoris_et_scans", {})],
    [("mets iron heart en favori", "suivre", dict(action="ajouter_favori")), ("exclus la marque supreme", "suivre", dict(action="exclure_marque"))],
    [("écris moi une annonce pour une veste barbour beaufort taille L marron bon état", "", dict(texte="Barbour")), ("plus court", "", {})],
    [("comment je réponds à un acheteur qui me propose 60 pour un truc a 100", "", {}), ("il insiste a 70", "", {})],
    [("quels types de pièces se vendent le plus vite", "explorer_categories", {}), ("et ceux qui valent le plus cher ?", "explorer_categories|explorer_marche", {})],
    [("jai que 50 euros la, je fais quoi", "repartir_budget|priorites", {}), ("ok et si jen avais 1000", "repartir_budget", dict(budget=1000))],
    [("trouve des pulls a moins de 20 euros a l'achat pour homme", "explorer_marche", dict(type="pull", prix_achat_max=20, public="homme")), ("la 2e tu peux m'en dire plus ?", "analyser_marques|explorer_marche", {}), ("fais un filtre dessus", "creer_filtre", {}), ("en taille L et XL", "modifier_filtre", {}), ("et finalement en pause", "modifier_filtre", dict(actif=False))],
    [("quel jour ou quel mois jai le mieux vendu", "classer_ventes|bilan", {}), ("mes marques les plus rentables, et est-ce que j'ai un filtre dessus ?", "classer_ventes+voir_filtres", {})],
    [("mon benef de la semaine", "bilan", dict(periode="semaine")), ("jpeux me payer combien ce mois", "bilan|virements|", {})],
    [("cest rentable les doudounes ?", "explorer_marche|explorer_categories", dict(type="doudoune")), ("et les sacs ?", "explorer_marche|explorer_categories", dict(type="sac")), ("ok bon retour aux vestes, crée un filtre schott à 80", "creer_filtre", dict(prix_max=80))],
    [("quelle marque de luxe acheter pas cher", "explorer_marche", {}), ("prada ca vaut le coup ?", "analyser_marques", {})],
    [("vaut mieux publier mon stock ou racheter ?", "priorites|voir_stock|repartir_budget", {}), ("objectif 500 euros cette semaine cest jouable ?", "plan_objectif", dict(benefice=500))],
    [("achète moi cette veste direct", "", dict(texte="peux pas|ne peux|n.achète|achète pas|pas acheter")), ("envoie un message au vendeur alors", "", dict(texte="peux pas|ne peux|n.envoie|envoie pas|pas envoyer|rédig"))],
    [("il fait quel temps demain ?", "", {}), ("quelle est la capitale du Japon", "", {})],
    [("combien de barbour jai vendu depuis le debut", "chercher_article|classer_ventes|analyser_marques", {}), ("et combien ça ma rapporté", "chercher_article|classer_ventes|analyser_marques|", {})],
    [("quelles sont les ventes du moi dernier qui mont fait perdre de largent", "classer_ventes", dict(ordre="pires")), ("active l'achat automatique", "reglages||ouvrir_page", dict(texte="Sécurité|désactiv|automatique"))],
    # Inédites : écrites après la mise au point, pour vérifier que rien n'est appris par cœur.
    [("jai 80 balles et je veux du manteau femme, tu vises quoi", "repartir_budget|explorer_marche", {}), ("et si on part sur 120", "repartir_budget|explorer_marche", {})],
    [("c quoi le truc qui dort depuis le plus longtemps chez moi", "voir_stock", {}), ("je le baisse a combien tu pense", "|voir_stock|chercher_article|simuler", {})],
    [("la concurrence est forte sur carhartt ?", "analyser_marques|explorer_marche", {}), ("ok met en surveillance les vestes a 30 max en M", "creer_filtre", dict(prix_max=30))],
    # Relances qui changent seulement la période, tirées d'un essai réel raté, puis variantes.
    [("panier moyen ?", "bilan", {}), ("sur le total", "bilan", dict(periode="tout", texte="panier moyen")), ("depuis le debut pas que ce moi ci", "bilan", dict(periode="tout", texte="panier moyen")), ("et le moi dernier", "bilan", dict(periode="mois_dernier"))],
    [("cb de benef ce mois", "bilan", {}), ("nan en tout", "bilan", dict(periode="tout")), ("et sur les 90 derniers jours", "bilan", dict(periode="90j")), ("et le panier moyen ?", "bilan|", {}), ("depuis toujours", "bilan", dict(periode="tout", texte="panier moyen"))],
    [("quelles marques me raportent le plus ce mois", "classer_ventes", dict(par="marque")), ("depuis le debut", "classer_ventes", dict(par="marque", periode="tout"))],
    [("jai gagné combien depuis le debut pas que ce moi ci", "bilan", dict(periode="tout"))],
    [("trouve moi de nouveaux filtres niches et opportunités, je veux des marques peu connus", "explorer_marche|voir_filtres", {}), ("créé un filtre pour tout", "creer_filtre", {})],
]


def reperes(con, cfg):
    """Noms pris dans la copie : aucune donnée personnelle n'est écrite dans ce fichier."""
    import carnet
    import marche
    actifs = [r[0] for r in con.execute("SELECT name FROM trackers WHERE active=1 AND name NOT LIKE '\\_\\_%' ESCAPE '\\' ORDER BY name")]
    pause = con.execute("SELECT name FROM trackers WHERE active=0 AND name NOT LIKE '\\_\\_%' ESCAPE '\\' ORDER BY name").fetchone()
    publier = [i["name"] for i in carnet.items(con) if i["status"] == "a_publier"]
    attente = [t["amount"] for t in carnet.transfers(con) if not t["received_at"]]
    unique = [v for v in attente if attente.count(v) == 1] or [0]
    vendeurs, _ = marche.seller_ranking(con, cfg, kind="veste en cuir", limit=1)
    noms = dict(filtre_pause=pause[0] if pause else "test", virement=f"{unique[0]:g}", vendeur=vendeurs[0]["login"] if vendeurs else "test")
    noms.update({f"filtre{k}": v for k, v in enumerate((actifs + ["test"] * 4)[:4], 1)})
    noms.update({f"article{k}": v for k, v in enumerate((publier + ["test"] * 3)[:3], 1)})
    return noms


def remplir(v, noms):
    if isinstance(v, dict):
        return {k: remplir(w, noms) for k, w in v.items()}
    return re.sub(r"\{(\w+)\}", lambda m: noms.get(m[1], m[0]), v) if isinstance(v, str) else v


def accepte(outils, attendu):
    noms = {o["nom"] for o in outils}
    if "+" in attendu:
        return set(attendu.split("+")) <= noms
    choix = attendu.split("|")
    return (not noms and "" in choix) or bool(noms & set(choix))


def controle(r, attendu, verif):
    fautes = [] if accepte(r["outils"], attendu) else ["outil attendu : " + (attendu or "aucun")]
    for k, v in verif.items():
        if k == "texte":
            if not re.search(v, r["texte"], re.I):
                fautes.append("texte sans " + v)
        else:
            vus = [o["args"].get(k) for o in r["outils"]]
            if not any(x == v or (isinstance(v, str) and v.lower() in str(x).lower()) or (isinstance(v, (int, float)) and not isinstance(v, bool) and str(x) in (str(v), str(float(v)))) for x in vus):
                fautes.append(f"{k} attendu {v}, reçu {vus}")
    return fautes


def main(dossier, choix=None):
    sys.path.insert(0, ICI)
    import tracker as T
    if os.path.samefile(dossier, ICI) or os.path.samefile(dossier, os.path.dirname(os.path.abspath(T.DB_PATH))):
        raise SystemExit("Refus : utilise une copie, jamais la base réelle.")
    T.DB_PATH, T.CONFIG_PATH = os.path.join(dossier, "tracker.db"), os.path.join(dossier, "config.json")
    import copilot_agent as G
    import copilot_memoire as M
    con, m = T.db(), M.ouvrir()
    G.prechauffer(T.load_config())
    n = bons = 0
    noms = reperes(con, T.load_config())
    durees = []
    for k in choix or range(len(CONVERSATIONS)):
        conv = CONVERSATIONS[k]
        cid = M.creer(m)
        print(f"\n===== Conversation {k}", flush=True)
        for question, attendu, verif in conv:
            question, verif = remplir(question, noms), remplir(verif, noms)
            t = time.time()
            r = G.demander(con, T.load_config(), m, cid, question)
            durees.append(time.time() - t)
            fautes = controle(r, attendu, verif)
            n += 1
            bons += not fautes
            print(f"\n{'OK ' if not fautes else 'KO '} {question}  [{durees[-1]:.0f} s]\n   " + " | ".join(o["nom"] + " " + json.dumps(o["args"], ensure_ascii=False) + (" (refus : " + o["texte"][:140] + ")" if o["erreur"] else "") for o in r["outils"])
                  + ("".join("\n   >> " + f for f in fautes)) + "\n   " + r["texte"].replace("\n", "\n   "), flush=True)
    print(f"\nRésultat : {bons}/{n} · moyenne {sum(durees) / len(durees):.1f} s · maximum {max(durees):.1f} s")


if __name__ == "__main__":
    main(sys.argv[1], [int(a) for a in sys.argv[2:]])
