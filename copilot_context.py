"""Contexte local en lecture seule. La page et le modèle ne peuvent fournir ni SQL ni URL d’outil."""
from datetime import timedelta
import re
import carnet
import copilot

PAGES = {
    "/": ("Accueil", "Repérer les priorités entre mises en ligne, stock à relancer et résultats."),
    "/dashboard": ("Carnet", "Le bénéfice est la vente moins l’achat, les frais et les boosts connus, avant impôt."),
    "/feed": ("Flux direct", "Comparer coût livré, marge prudente et références. Utiliser « Demander au copilote » dans une annonce pour la cibler."),
    "/filters": ("Filtres", "Comparer les taux de vente des annonces observées et la taille de chaque échantillon."),
    "/t": ("Détail du filtre", "Observer les annonces et les ventes détectées pour juger de la demande."),
    "/filters/new": ("Création de filtre", "Séparer marque, type de vêtement, tailles et plafond. Ne pas tout mettre dans le titre."),
    "/filters/edit": ("Édition de filtre", "Modifier un critère à la fois pour juger de son effet."),
    "/opportunities/niches": ("Marques niches", "Repérer les pièces qui se vendent chez plusieurs vendeurs, puis les étudier dans Scan."),
    "/opportunities/marques": ("Marques", "Les prix affichés ne prouvent pas le prix négocié."),
    "/opportunities/scan": ("Scan", "Comparer les ventes observées pour une recherche et vérifier les références avant de créer un filtre."),
    "/opportunities/sellers": ("Top vendeurs", "Observer plusieurs vendeurs pour comparer les pièces et éviter de généraliser un cas isolé."),
    "/settings": ("Réglages", "Vérifier les hypothèses de frais, de livraison et de marge."),
    "/securite": ("Sécurité", "Les incidents et le verrouillage des achats sont gérés ici."),
    "/purchase": ("Auto Buy", "Le copilote peut expliquer les contrôles, il ne peut pas valider une transaction."),
}


def page_name(path):
    if not isinstance(path,str):
        return "/"
    if path.startswith("/opportunities/scan/"):
        return "/opportunities/scan"
    return path if path in PAGES else "/"


def facts(con,cfg,page,today,question):
    """Sélectionner les sources pertinentes, sans exposer de secrets ni tout le catalogue."""
    import pilotage
    import coach
    label,help_text=PAGES[page]
    q=copilot.plain(question)
    sections=[]
    if re.search(r"\b(?:page|ici|cet ecran|outil|utiliser|fonctionne|tu sers|rubrique)\b",q):
        sections.append(label+" · "+help_text)
    dashboard=page in ("/","/dashboard") or re.search(r"\b(?:stock|ventes|benefice|resultats|bilan|strategie|priorites|marge|profit|capital|invendus)\b",q)
    if dashboard:
        last=carnet.summary(con,start=(today-timedelta(days=29)).isoformat(),end=today.isoformat())
        known=last["n_ventes"]-last["inconnus"]
        gain=copilot.eur(last["benefice"]) if known else "indéterminé"
        sections.append(f"Carnet · 30 jours · {last['n_ventes']} ventes · CA {copilot.eur(last['ca'])} · bénéfice {gain} sur {known} coûts connus.")
        tasks=pilotage.priorities(carnet.items(con),today)
        sections.append(f"Stock · {last['stock']} pièces · achats connus {copilot.eur(last['stock_valeur'])}. "+" · ".join(t[0] for t in tasks))
    if page in ("/filters","/t") or re.search(r"\bfiltres?\b",q):
        sections.append(coach.filters(con)["message"])
    if page.startswith("/opportunities/") or re.search(r"\b(?:marche|niches|tendances|marques)\b",q):
        sections.append(coach.market(con,cfg)["message"][:475])
    if page=="/feed" or re.search(r"\b(?:flux|pepites|bonnes affaires)\b",q):
        result=copilot.insights(con,"Pépites",cfg)
        sections.append("Flux · "+result["message"][:240]+"\n"+"\n".join(p["label"][:125] for p in result.get("picks",[])[:2]))
    if page in ("/settings","/purchase","/securite"):
        sections.append(safety(cfg)["message"])
    return sections or [label+" · "+help_text]

def safety(cfg):
    state = "activé dans les réglages" if cfg.get("purchase_enabled",False) else "désactivé dans les réglages"
    return dict(topic="securite",path="/securite",message="Achat automatique · "+state+". Ce réglage seul ne confirme ni l’autorisation d’achat ni une commande. Le Copilote ne valide aucun achat.")
