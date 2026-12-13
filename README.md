# Vinted Tracker perso

<!-- Architecture : tracker.py collecte les données et gère SQLite, live.py
     surveille les filtres actifs, et server.py sert l'interface locale. -->

Surveille tes filtres de recherche Vinted, détecte les annonces qui se vendent et sort un rapport : taux de vente, prix médian vendu, délai de vente, marques qui convertissent et flux des dernières ventes.

## Installation (une fois)

<!-- Dépendance réseau : curl_cffi reproduit une session navigateur anonyme. -->

```bash
cd vinted-tracker
python3 -m pip install -r requirements.txt
```

`curl_cffi` imite l'empreinte réseau de Chrome. Sans lui, Vinted bloque presque tout de suite.

## Utilisation

<!-- Parcours recommandé : tester l'accès, ajouter les filtres, puis lancer
     server.py via Lancer.command pour utiliser le flux et les statistiques. -->

**1. Teste l'accès à Vinted** (n'enregistre rien) :
```bash
python3 tracker.py test "https://www.vinted.fr/catalog?search_text=carhartt&price_from=20"
```
Tu dois voir `Recherche → HTTP 200`, quelques annonces, puis une ligne `Vérification de statut → active`.

**2. Ajoute tes trackers** (ou depuis le site : « + Nouveau tracker », avec aperçu et validation). Règle ton filtre sur Vinted (catégorie, marque, prix, état…), copie l'URL de la page de résultats, puis :
```bash
python3 tracker.py add "Carhartt homme > 20€" "https://www.vinted.fr/catalog?..."
python3 tracker.py list
python3 tracker.py remove "Carhartt homme > 20€"            # garde les données
python3 tracker.py remove "Carhartt homme > 20€" --purge    # efface tout
```

**3. Lance la boucle :**
```bash
python3 tracker.py run
```
À chaque cycle (5 min par défaut), l'outil collecte les nouvelles annonces de chaque filtre, vérifie celles qui se sont vendues et met à jour `rapport.html`. Ouvre ce fichier dans ton navigateur. Arrête la boucle avec Ctrl+C. Les données restent dans `tracker.db`, et tu reprends où tu en étais.

Pour la laisser tourner en fond sur Mac sans que l'ordi se mette en veille :
```bash
caffeinate -i nohup python3 tracker.py run > tracker.log 2>&1 &
```

Commandes à l'unité : `collect`, `check`, `report`, `run --once`.

## Lire le rapport

- **Taux de vente** : ventes détectées / annonces suivies.
- **Prix médian vendu** : à comparer au prix médian affiché. Un gros écart indique que les annonces chères ne partent pas.
- **Délai de vente** : mesuré depuis la première détection de l'annonce, à 10 min près.
- **Score marque (0-100)** : taux de vente pondéré par le nombre de ventes. Une marque à 1 vente sur 1 ne passe pas en tête.
- **Disparues** : annonces introuvables (supprimées ou vendues, impossible de trancher). Elles ne sont pas comptées comme ventes, donc les chiffres sont prudents.
- **Invendues** : suivies plus de 30 jours sans vente.

Prévois **5 à 7 jours** avant que les chiffres soient fiables. En dessous de 10 ventes, le rapport l'indique.

## Fiche d'un tracker

- **Marques, prix et tailles qui se vendent** : taux de vente, prix médian et délai pour chaque marque, tranche de prix et taille. La meilleure tranche de prix (5 ventes minimum) est en vert.
- **Exporter en CSV** : toutes les ventes du tracker, lisibles dans Excel ou Numbers.

## Filtres d'achat et bots

Page **Filtres d'achat** (`/filters`) : ce que tes bots surveillent et les annonces tombées sur 7 jours.

- **Organisation** : dossiers repliables (repli mémorisé), onglets Tous / Actifs / Inactifs, recherche (nom, dossier, mot-clé), tri par annonces tombées, nom ou dernière modification.
- **Chaque filtre** : interrupteur Actif (collecte, direct et bots), badge « Nouveau » (48 h), critères en pastilles, prix max, revente (médiane des ventes détectées), icônes ⚡ direct local / V V-Tools / K Kops, compteur 7 jours avec provenance (L = collecte locale, V/K = bots), menu ⋯ (modifier, ouvrir ou copier l'URL Vinted, exporter, appliquer la recommandation, renvoyer aux bots, dupliquer, supprimer).
- **Création / modification** : import d'une URL Vinted (tous ses critères sont conservés, même ceux que le formulaire n'affiche pas), nom, dossier, actif, direct, V-Tools, Kops, mots-clés, catégories, marques et tailles (suggestions apprises des annonces : « Carhartt #362 » = filtre strict par identifiant), états, couleurs, pays (= site Vinted interrogé), prix min/max, aperçu des ventes de la niche.
- **Recommandation de prix** : « Tu peux monter à X € » = prix d'achat maximal qui garde ta marge (`alerte_marge_min_eur` et `alerte_marge_min_pct`) après frais de protection acheteur estimés (`frais_protection_pct` + `frais_protection_fixe`), à partir de la revente médiane (5 ventes minimum). Le bouton met le filtre à jour ; l'envoi aux bots se fait seulement si leur connecteur est réellement connecté, sinon l'état l'indique.
- **Export / import** : JSON (tous ou un filtre) et liste d'URL Vinted. L'import accepte un export JSON ou des URL (une par ligne), renomme ou ignore les noms déjà pris, et peut être annulé (« Annuler cet import »).
- **Annonces tombées sur 7 jours** = nouveautés de la collecte locale (le premier relevé d'un filtre, qui enregistre les annonces déjà en ligne, est exclu) + annonces remontées par les bots. Une annonce vue par plusieurs sources compte une fois.

### Connexion de V-Tools et Kops

Aucun des deux ne publie d'API de synchronisation de filtres. L'outil **ne simule aucune connexion** : il expose un pont local que l'extension du bot (ou un petit script compagnon) doit appeler avec le jeton affiché dans « Connexions » (`bot_token` dans `config.json`). Sans appel, le statut reste « Non connecté » et rien n'est envoyé.

```
En-tête : X-VT-Token: <jeton>
POST /api/bots/<vtools|kops>/hello   {"version": "1.0"}               signe de vie (connecté 90 s)
GET  /api/bots/<vtools|kops>/filters                                  filtres actifs pour ce bot + révision
POST /api/bots/<vtools|kops>/ack     {"name": "…", "rev": 3, "ok": true, "error": null}
POST /api/bots/<vtools|kops>/hits    {"hits": [{"filter": "…", "id": 123, "url": "…", "price": 25, "seen_at": "…"}]}
```

Chaque modification d'un filtre (critères, activation) augmente sa révision ; le bot est « à jour » quand il a confirmé la dernière. Une erreur renvoyée par `ack` s'affiche sur le filtre et dans l'en-tête. Ajouter un bot = une entrée dans `bots.ADAPTERS`.

## Opportunités (Scan, Pépites, Traces, Top Vendeurs, Favoris)

Dans le menu, « Opportunités » se déplie en cinq pages. `/opportunities` ouvre Scan ; les anciennes adresses redirigent.

- **Scan** (`/opportunities/scan`) : analyse d'une catégorie Vinted (recherche, catégories, marques, prix, état, pays ; une URL Vinted collée remplit le formulaire). Un scan est un tracker à part (`kind='scan'`) collecté par une file séparée, une tranche (site × catégorie) à la fois, qui ne touche ni au flux direct ni aux bots. Statut « Collecte en cours · J+X » puis « Résultats fiables » dès `scan_fiable_jours` jours et `scan_fiable_ventes` ventes. Page du scan : onglets **Overview** (vitesse, prix moyen, taux de vente et variation, top marque/taille/genre), **Niche** (marque × catégorie, score Bonne niche / À surveiller / Faible, colonnes, filtres avancés, nouvelles marques uniquement, tiroir Flux des ventes, « Créer le filtre ») et **Modèles** (groupes de 1 à 3 mots des titres vendus au moins 3 fois, curseur Objectif x1,5 à x4 : « Achète sous → Se revend → Marge »). Export CSV, favoris, option « Inclure les republications ».
- **Formulaire de filtre** : bloc « Ce filtre en ce moment » (annonces par jour, alerte Trop strict / Trop large) et curseur « Ton objectif » qui propose un prix d'achat maximum.
- **Traces** (`/opportunities/traces`) : un de tes filtres (niche) ou le dressing d'un vendeur (login ou URL de profil), relu régulièrement dans la file séparée : ventes, nouvelles annonces, baisses de prix, republications.
- **Top Vendeurs** (`/opportunities/sellers`) : classement des vendeurs **vus dans ta collecte** (filtres, scans, traces, pépites), sans requête de plus ; page vendeur avec CA estimé, ventes, panier, délai, publications, marques et catégories, et « Poser une trace ».
- **Favoris** (`/opportunities/favorites`) : scans, niches, modèles et vendeurs rangés en dossiers.

Prix et CA sont des estimations (dernier prix affiché). Une annonce retirée n'est jamais comptée comme vendue.

## Pépites : page Opportunités › Pépites

Les marques d'abord, en cartes : **uniquement des marques absentes de tes filtres** (nom de filtre, mots recherchés ou marque ciblée par identifiant, y compris les variantes comme « Barbour International »), hors grandes marques et hors marques à moins de 25 € de prix médian.
Chaque carte indique sa source (Pépite = ventes vérifiées, Vendue dans ta collecte, En observation, Signal = offre et favoris sans vente mesurée), un score, la part vendue en moins de 7 jours, la rareté sur Vinted, le prix médian, le délai et les favoris, avec « Créer le filtre » et « Vinted ».
Graphique Demande × rareté cliquable, filtres par type, recherche, tri, curseur de prix minimum et panneau de détail. Produits, catégories, mots-clés et fonctionnement de la recherche sont repliés en bas de page.

Recherche des marques : tous les types de vêtements et accessoires (manteau, pull, jean, chemise, robe, sac, baskets, bottes, lunettes…), plus des recherches de style où sortent les marques pointues (streetwear, skate, techwear, gorpcore, archive, y2k, made in Japan, scandinave, créateur, petite marque…). L'exploration reprend après un redémarrage par la recherche la moins récente ; elle ne repart plus de « doudoune ».

### Comment les pépites sont trouvées

But : trouver des **marques pointues, désirables et rentables**, du niveau d'Our Legacy, Auralee, Kapital, Needles, Lemaire ou Engineered Garments, mais moins connues. Pas de marques sans nom, de dropshipping, de boutiques d'un seul vendeur ni de noms génériques.

### 1. Découverte par les vendeurs

Les gens qui vendent du Lemaire ou de l'Our Legacy vendent aussi les marques pointues qu'on cherche.

- `marques_reference` (liste modifiable dans `config.json`, pré-remplie avec Our Legacy, Auralee, Lemaire, Kapital, Needles, Engineered Garments, Visvim, Yohji Yamamoto, Maison Margiela, Comme des Garçons, Acne Studios, Undercover, Issey Miyake, Ann Demeulemeester, Jil Sander, Rick Owens, Stüssy, Arc'teryx Veilance, Margaret Howell et A.P.C.).
- **Vendeurs** : une recherche des annonces récentes d'une marque de référence (ou d'une pépite confirmée), au-dessus de `pepite_prix_recherche_min` (40 €), donne ses vendeurs. Les vendeurs professionnels sont ignorés.
- **Dressing** : une requête lit le dressing public d'un vendeur repéré et compte les marques qu'il vend (tables `sellers` et `seller_brands`).
- **Goût d'un vendeur** : la part de marques de référence ou de pépites dans son dressing (prudente sur les petits dressings).
- **Co-occurrence d'une marque** : le nombre de vendeurs de goût distincts qui la vendent, pondéré par leur goût. Une candidate n'est mesurée qu'à partir de `pepite_cooc_min` (3) vendeurs, et la plus citée passe en premier.
- Les pépites confirmées deviennent à leur tour des sources de vendeurs : la boucle s'améliore toute seule.
- La découverte par mots-clés reste, à 10 % des tours, toujours au-dessus de 40 € et triée par date.

### 2. Filtres anti-bruit, avant toute mesure

- **Générique** : un nom de `marques_generiques` (petite, atelier, basic, vintage, made in, fait main, unknown, no name…, en mot entier) ou de moins de 3 caractères, sauf `marques_liste_blanche`.
- **Non référencée** : Vinted ne connaît pas la marque (recherche dans le catalogue officiel des marques, une requête). Une marque reconnue entre dans le catalogue local (`ref_labels`) avec son identifiant officiel et son nombre exact d'annonces. Vinted ne publie pas la liste complète de ses marques (une seule page par lettre), donc le catalogue local se complète ainsi au fil de l'eau.
- **Boutique** : dans l'échantillon, moins de `pepite_vendeurs_min` (15) vendeurs distincts, un premier vendeur au-delà de `pepite_part_vendeur_max` (25 %) des annonces, ou plus de la moitié en « neuf avec étiquette » chez 3 vendeurs au plus (revendeur pro, dropshipping).
- **Contrefaçon / dropshipping** :
  - nom qui reprend une grande marque ou une marque de référence avec un mot de copie (« UGG premium », « Nike quality », replica, dupe, inspired, 1:1…) ;
  - annonces clonées : moins de 40 % de titres différents une fois les tailles et les chiffres retirés (le même article photographié une fois, décliné en 36, 37, 38…) ;
  - au moins 25 % de titres qui parlent de réplique, de « 1:1 » ou de « qualité premium » ;
  - le même prix sur la moitié des annonces, avec au moins 30 % de neuf avec étiquette ;
  - plus de 40 % d'annonces de vendeurs professionnels ;
  - nom qui reprend une grande marque, en neuf, à moins de la moitié de son prix médian vendu dans ta collecte.
  Les photos ne sont pas comparées pixel par pixel (il faudrait télécharger chaque image) : les titres clonés et les prix identiques en sont l'empreinte.
- Les pistes « Signal » de l'exploration passent par les mêmes filtres, plus un vendeur au-delà de 25 % des annonces. Sacs, bijoux, montres et lunettes comptent moitié moins, et un même type de produit ne prend pas plus d'un quart des pistes ; les recherches par mots-clés sur ces types passent aussi moins souvent.
- Toujours exclues : grand public (au-delà de `pepite_offre_max`, ou dans `marques_grand_public`), trop confidentielle (sous `pepite_offre_min`, re-vérifiée plus tard) et trop bon marché (prix médian sous `opportunite_prix_min`).
- Chaque exclusion garde sa raison, visible dans l'onglet discret « Exclues » de la page, pour vérifier que les filtres ne jettent pas de bonnes marques. Au premier lancement, toutes les marques déjà connues repassent dans ces filtres.

### 3. Vérification des ventes par marque

Une recherche des pages 1 et 2 de la marque (les plus récentes d'abord). Une annonce suivie encore présente est en vente, sans autre requête. Seules les annonces disparues de la liste et plus récentes que la dernière annonce de la page 2 ouvrent leur page. Les nouvelles annonces vues rejoignent l'échantillon. Les annonces plus anciennes sont vérifiées par l'ancienne méthode, une page par annonce. Le bas de la page indique les requêtes économisées.

### 4. Score sur 100, expliqué

Poids dans `pepite_poids`. Le détail de chaque composante est dans le panneau de la marque.

- **Demande** : borne basse de Wilson à 90 % de la part vendue en 7 jours (2 ventes sur 2 ne valent pas 30 sur 40).
- **Vitesse** : délai médian de vente.
- **Argent** : € vendus estimés par semaine (offre × taux de vente × prix médian vendu), sur une échelle logarithmique.
- **Prix** : bonus progressif entre 40 € et 150 € de prix médian vendu.
- **Prime de revente** : prix médian vendu / prix médian affiché.
- **Goût** : co-occurrence chez les vendeurs de goût.
- **Rareté** : au plus +10 %. Elle ne fait jamais passer une marque devant une marque plus demandée.

Une marque est classée à partir de `pepite_resolues_min` (25) annonces résolues : vendues, retirées (jamais comptées comme vendues) ou toujours en vente après 7 jours. Sous `pepite_confiance_min` (40) annonces résolues, elle affiche « confiance faible ». Le prix de vente n'est affiché qu'à partir de `pepite_ventes_prix` (8) ventes.

### 5. Rythme

Une action toutes les `pepite_pause_s` (45 s), en rotation pondérée (`pepite_rotation`) : vérification 35 %, vendeurs et dressings 30 %, mesure 25 %, mots-clés 10 %. Rien n'est parallélisé. Le moteur a sa propre session Vinted (un 429 ici ne ralentit pas le flux direct) et se met en pause automatiquement après une erreur.

### 6. Sur la page

- Chaque carte affiche « Vendue par X vendeurs de goût · trouvée via vendeurs de Lemaire, Our Legacy » et les composantes du score.
- **Ajouter aux références** fait de la marque une source de vendeurs (et l'ajoute à `marques_reference`).
- **Ce n'est pas une bonne marque** l'exclut et baisse la note des vendeurs qui l'ont fait remonter.
- **Créer le filtre** crée un filtre strict par identifiant de marque.

## Flux direct

- **Nouveauté** = annonce plus récente que la plus récente déjà vue pour ce filtre. Au lancement (et à l'ajout d'un filtre), une première lecture fixe ce repère sans rien signaler : les annonces déjà en ligne ne déclenchent jamais d'alerte.
- **Rattrapage** : si toute une page de 96 annonces est nouvelle, les pages suivantes sont lues (2 au plus par défaut).
- **Doublons** : une annonce trouvée par plusieurs filtres n'apparaît et ne notifie qu'une fois (elle compte quand même dans les statistiques de chaque filtre).
- **Erreurs** : sur 429, 5xx ou coupure réseau, le flux attend 2 s, 4 s, 8 s… jusqu'à 2 min (ou la durée demandée par Vinted via `Retry-After`, jusqu'à 10 min), puis ouvre de nouvelles sessions après 3 échecs d'affilée. Aucune attente cachée : l'état « pause » s'affiche dès le premier 429.
- **Reprise sans perte** : à la fin d'une coupure, chaque filtre relit jusqu'à `direct_pages_reprise` pages (5 × 96 annonces) pour rattraper ce qui a été publié entre-temps. Le repère de chaque filtre est enregistré : après un redémarrage de moins de `direct_reprise_max_min` (30 min), les annonces publiées pendant l'arrêt sont signalées ; au-delà, le filtre est réamorcé sans avalanche.
- **Un site Vinted = une session et un état** : un filtre sur vinted.be est interrogé sur vinted.be, ses liens pointent vers vinted.be, et une panne de vinted.be (429, 5xx, coupure) ne met en pause que vinted.be : les filtres vinted.fr continuent d'être lus et notifiés. La santé globale devient « dégradé · Partiel » (pastille orange) avec une pastille par site dans le flux direct ; « pause » seulement si tous les sites le sont. Détail par site dans `/api/health` → `domains`.
- **Fils supervisés** : l'analyse des ventes et le flux direct tournent dans deux fils indépendants. Un fil qui s'arrête (même sur une erreur inattendue) est relancé automatiquement ; un fil figé est signalé (`/api/health` → `threads`). Après un redémarrage de l'application, les deux reprennent : analyse immédiate, flux direct depuis son repère enregistré.
- **Liens exacts** : `https://<site Vinted>/items/<id>`, sans paramètres de suivi. Un lien vers un autre site ou une autre annonce (API, extension d'un bot) est remplacé par le lien canonique, et la page ne notifie jamais un lien non conforme.
- **Santé** : pastille à côté de « Flux direct » (vert = OK, orange = dégradé, rouge = pause) et détail sur `http://localhost:8765/api/health`.

## Notifications

- **Une notification par annonce**, jamais deux fois la même. **Un clic ouvre l'annonce exacte sur Vinted.**
- **Page « Flux direct » ouverte** (avec la permission du navigateur) : c'est le navigateur qui notifie. Les notifications macOS sont alors suspendues pour éviter les doublons.
- **Page fermée** : notifications macOS. Pour qu'un clic ouvre l'annonce, installe une fois `brew install terminal-notifier`. Sans lui, macOS ne sait pas ouvrir un lien depuis une notification : l'annonce s'ouvre alors directement dans le navigateur (`mac_secours`: `ouvrir`), ou rien ne se passe (`aucun`).
- **Bouton « Notifications : activées / coupées »** : coupe ou réactive tout (navigateur et macOS) sans changer le mode `toutes` / `affaires`. Les annonces continuent d'arriver dans le flux.
  Le bouton affiche toujours l'état confirmé par le serveur : pendant la requête il est désactivé (pas de double clic), et en cas d'échec il l'indique et garde l'état précédent. Un changement de mode dans `config.json` est pris en compte sans recharger la page.
- **Plusieurs onglets** ouverts sur le flux : une seule notification par annonce (registre partagé entre onglets).

## Tests

```bash
python3 -m unittest discover -s tests -p "test_*.py"   # flux direct, filtres, site local (aucune requête Vinted)
python3 -m pip install -r requirements-dev.txt && python3 -m playwright install chromium
python3 tests/browser_notifications.py                 # scénarios navigateur
python3 tests/browser_filters.py
python3 tests/browser_domains.py
python3 tests/browser_opportunities.py
python3 tests/browser_scan.py
VT_ARTIFACTS=artifacts python3 tests/browser_filters.py  # + captures, trace Playwright, console, resultats.json
```

La CI GitHub (`.github/workflows/tests.yml`) lance à chaque push : compilation, pyflakes, tests unitaires et API, puis les cinq scénarios navigateur dans Chromium. Les artefacts « diagnostic-navigateur » (captures des états clés, capture de chaque vérification ratée, trace Playwright, journal de console) sont conservés 14 jours, et le résumé de chaque scénario s'affiche dans l'onglet de l'exécution.

## Réglages (`config.json`)

`config.json` est créé au premier lancement et n'est jamais écrasé : après une mise à jour, recopie les nouvelles clés depuis `config.example.json` (ou supprime `config.json` pour repartir des valeurs par défaut).

<!-- Les réglages « direct » concernent seulement la boucle de nouveautés ;
     les pauses sont adaptatives pour éviter les réponses HTTP 429. -->

| Clé | Défaut | Rôle |
|---|---|---|
| `pages_max` | 10 | Pages de 96 annonces relues par tracker à chaque analyse (l'outil s'arrête avant s'il n'y en a pas autant) |
| `intervalle_cycle_minutes` | 5 | Fréquence des analyses |
| `intervalle_verif_heures` | 12 | Contrôle de fond des annonces trop anciennes pour être dans les pages relues |
| `max_verifs_par_cycle` | 300 | Plafond de pages d'annonces ouvertes par analyse |
| `duree_suivi_jours` | 30 | Après ce délai, une annonce est classée invendue |
| `pause_min_s` / `pause_max_s` | 0,8 / 30 | Bornes du rythme automatique : l'outil accélère quand Vinted répond bien, ralentit dès qu'il freine |
| `min_annonces_marque` | 5 | Seuil d'affichage d'une marque (et d'une taille) |
| `direct_pause_s` | 0,5 | Flux direct : pause minimale entre deux requêtes, rallongée automatiquement si Vinted renvoie 429 |
| `direct_intervalle_filtre_s` | 0 | Flux direct : écart minimal entre deux lectures d'un même filtre (0 = au plus vite) |
| `direct_pages_rattrapage` | 2 | Flux direct : pages lues en plus quand toute une page est nouvelle (grosse vague) |
| `direct_backoff_max_s` | 120 | Flux direct : attente maximale après des erreurs répétées (429, 5xx, réseau) |
| `direct_retry_after_max_s` | 600 | Durée maximale d'un `Retry-After` de Vinted respecté |
| `direct_reprise_max_min` | 30 | Après un arrêt plus court, reprise sans perte ; au-delà, réamorçage |
| `direct_pages_reprise` | 5 | Pages relues au plus pour rattraper une coupure |
| `notifications` | true | Interrupteur général des notifications (bouton du flux direct) |
| `notif_mac` | toutes | `toutes`, `affaires` (bonnes affaires seulement) ou `aucune` |
| `notif_max_par_passage` | 5 | Notifications au plus par lecture d'un filtre (les autres restent dans le flux) |
| `mac_secours` | ouvrir | Sans terminal-notifier : `ouvrir` l'annonce dans le navigateur, ou `aucun` |
| `reco_ventes_min` | 5 | Ventes détectées minimum avant de recommander un prix max |
| `reco_ecart_min_eur` | 3 | Écart minimal (ou 5 %) pour proposer de changer le prix max |
| `frais_protection_pct` / `frais_protection_fixe` | 5 / 0,70 | Frais de protection acheteur estimés, utilisés par la recommandation |
| `scan_pause_s` | 20 | Scans et traces : pause entre deux actions de la file séparée |
| `scan_pages_max` / `scan_repasse_minutes` | 3 / 30 | Pages lues par tranche de scan et délai avant de relire une tranche |
| `scan_fiable_jours` / `scan_fiable_ventes` | 5 / 30 | Seuils de « Résultats fiables » d'un scan |
| `trace_pages_max` / `trace_repasse_minutes` | 4 / 60 | Pages du dressing relues par trace vendeur et fréquence |
| `objectif_coef` | 2 | Objectif par défaut (revente ÷ achat) des onglets Modèles et du formulaire de filtre |

**Comment l'outil limite ses requêtes** : à chaque analyse, il relit tes recherches (96 annonces par requête). Une annonce encore présente est en vente. Il n'ouvre la page d'une annonce que si elle a disparu des résultats, pour savoir si elle a été vendue ou supprimée.

## En cas de problème

- **HTTP 403 ou 401 en boucle** : Vinted te bloque. Arrête quelques heures, augmente les pauses et réduis `max_verifs_par_cycle`. Ne lance pas l'outil depuis un VPN de datacenter.
- **Beaucoup d'« indéterminé » dans le log** : l'API de vérification a changé. Lance `test` et envoie-moi la sortie.
- **Une URL ne donne rien** : certaines pages Vinted (/member, /items) ne sont pas des recherches. Il faut une URL `/catalog?...`.

## Limites

- L'outil utilise l'API web non officielle de Vinted. Elle peut changer sans préavis, et l'extraction automatisée est contraire aux conditions d'utilisation de Vinted. Usage perso uniquement, à volume raisonnable.
- Il ne voit que les ventes postérieures au lancement d'un tracker : pas d'historique.
- Le statut « vendu » se déduit de la fermeture de l'annonce. Une annonce fermée pour une autre raison peut rarement passer pour une vente.
