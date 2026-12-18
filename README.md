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

## Copilote local sur Mac M5

1. Sur le Mac personnel, installe [Ollama pour macOS](https://ollama.com/download/mac) en le glissant dans Applications. Le lanceur peut aussi ouvrir le site officiel si Ollama est absent.
2. Ferme l’ancien tracker puis double-clique sur `Lancer.command`. Depuis le dossier du projet, `bash Lancer.command` fonctionne aussi. Sur M5, réponds **o** pour activer le modèle local. Le premier lancement télécharge [Qwen3 4B](https://ollama.com/library/qwen3:4b) si nécessaire (environ 2,5 Go).
3. Le lanceur vérifie le modèle sur une question fictive. Lors du premier démarrage de cette version, il évalue aussi cinq formulations en français et affiche le nombre de réponses correctement interprétées. Ce contrôle s’exécute sur ton Mac, sans lire ton carnet. Pour le rejouer pendant que le tracker et son modèle tournent, lance `python3 ia_locale.py --verifier` depuis le dossier du projet. L’activation est mémorisée sur ce Mac après un test réussi. En cas d’échec, le mode classique reste disponible. Relance le tracker pour réessayer.

### Essai en trois questions

Dans la même conversation, demande « Combien de ventes ces 3 derniers jours ? », « Il me reste quoi dans la poche ? », puis « Et je fais mieux qu’avant ? ». Tu peux aussi essayer « Combien dort dans mes placards ? » ou « Compare mes ventes cette semaine et la semaine dernière ». Le bouton ↺ efface les messages et le contexte de la page.

Autres exemples de questions

- « J’ai vendu pour combien hier ? » donne le montant des ventes. « Combien de ventes hier ? » donne le nombre.
- « Mes ventes sur trois jours », puis « Et comparé aux trois jours d’avant ? » compare deux périodes. Si les coûts sont incomplets, la comparaison des bénéfices est signalée comme indisponible.
- « Combien de bénéfice par mois ? » détaille au maximum les 12 derniers mois. La moyenne exclut le mois en cours. Les mois sans vente entre deux mois actifs comptent dans la moyenne.
- « Achat 90 €, revente 150 €, frais 5 € » calcule un bénéfice estimé. « Je veux 60 € de bénéfice en revendant 150 €, frais 5 €, combien mettre max ? » donne un plafond de 85 €. Les simulations ne passent aucune commande et ne modifient pas le carnet.

Le libellé sous Copilote indique comment la dernière réponse a été obtenue. « Qwen3 · local » indique une interprétation par le modèle, « Calcul local » un traitement direct. Le mode classique fonctionne sans Ollama. Le modèle peut se tromper de sujet. Vérifie l’indicateur, la période et la marque affichés. Le tracker calcule les chiffres et signale les coûts manquants. Les comparaisons du mois en cours portent sur les jours communs aux deux mois et celles de la semaine en cours sur les mêmes jours de la semaine précédente.

### Conversation mains libres et mémoire locale

Le bouton **Mains libres** lance une conversation sur un navigateur équipé de la reconnaissance française sur l’appareil et d’une voix française locale. Parle une fois le micro actif. Le copilote lit sa réponse, puis écoute la suite. Touche le micro pour interrompre la lecture. Dis « stop », clique sur Arrêter ou ferme le panneau pour quitter. L’écoute s’arrête aussi en quittant la page, après dix réponses, en cas d’erreur ou quand l’onglet est masqué. Le bouton microphone reste utilisable pour une seule demande si seule la reconnaissance est disponible. Les fonctions vocales dépendent du navigateur, de ses autorisations et des langues installées.

Les confirmations sont séparées de la compréhension par le modèle. Une nouvelle vente, une correction de prix, un réglage ou une modification de filtre produit un récapitulatif. Relis-le puis clique sur **Confirmer** ou dis « confirme » suivi des quatre chiffres affichés. Le code expire au bout de trois minutes et le bouton est lié à cette proposition. Il évite des validations accidentelles et ne remplace pas une authentification. Une autre demande remplace la proposition en cours. Les contrôles portent sur les données qui existaient au moment du récapitulatif.

« Annule la dernière modification » prépare le retour à l’état précédent. Confirme ce retour avec le nouveau code. Cette possibilité dure dix minutes, dans le même onglet et tant que le serveur tourne. Elle concerne les changements effectués via le chat, hors formulaires classiques. Un conflit sur une seule fiche empêche l’application de l’ensemble d’une modification groupée. Les actions externes, les achats, les suppressions générales et l’édition des fiches synchronisées restent hors du chat.

| Parcours | Demandes à essayer |
| --- | --- |
| Préférences | « Retiens mon budget de 90 € et ma marge minimum de 30 € », « retiens mes marques préférées Nike et Barbour », « ma stratégie », « oublie mes préférences » |
| Objectif | « Retiens mon objectif mensuel de 2 000 euros », « mon objectif mensuel » |
| Priorités | « Mon briefing », « quelles sont mes erreurs ? », « désactive les conseils » |
| Décisions | « Quelle marque rapporte le plus par euro et par jour ? », « pourquoi mon bénéfice baisse ? », « combien réinvestir à 50 % ? » |
| Recherche | « Trouve-moi des vestes Barbour », « 90 euros maximum frais compris », « enlève les modèles noirs et crée-moi un filtre avec le reste » |
| Marché | « Trouve des marques comme Barbour avec moins de concurrence », « trouve des pièces selon ma stratégie habituelle » |
| Ventes | « Marque parka vendu à 85 € », « corrige les frais de parka à 5 € » |
| Filtres | « Mets les filtres cuir et polo à 75 € », « active le filtre polo », « mets en pause le filtre cuir » |
| Virements | « Marque le virement de 50 € reçu » |
| Alertes | « Coupe les notifications », « active les notifications » |
| Auto Buy | « Prépare une règle Auto Buy veste à 80 € ». Le chat remplit uniquement les champs du mode simulation. Il ne valide ni règle, ni consentement, ni achat. |

Une recommandation peut apparaître à l’ouverture de l’accueil, au plus une fois par jour dans l’onglet. Le bilan détaillé reste disponible sur demande. Les comparaisons utilisent les ventes et les annonces observées, avec les limites d’échantillon indiquées. Pour le diagnostic mensuel, le logiciel compare le même nombre de jours. Le rendement par jour exclut les invendus. Pour les alternatives de marché, il compare les ventes observées, le nombre de vendeurs visibles et le rendement personnel sur 90 jours. Les boosts peuvent être estimés et leur effet causal sur une vente reste inconnu.

### Photos sur le Mac personnel

La vision est facultative. Ferme l’ancien tracker puis lance cette commande dans son dossier pour proposer le téléchargement de Gemma 3 4B, environ 3,4 Go en plus du modèle texte.

```bash
VT_VISION=1 bash Lancer.command
```

Accepte l’installation sur le Mac personnel uniquement. Une fois le modèle présent, le lanceur le détecte au démarrage. Choisis l’appareil photo dans le copilote ou « Examiner la photo » après avoir ouvert une annonce du flux. Si le site bloque la lecture de l’image, sélectionne un fichier JPEG, PNG ou WebP de moins de 12 Mo. Le navigateur convertit la photo avant de l’envoyer au modèle local. Le tracker ne l’ajoute pas au carnet. La description visuelle doit être vérifiée et ne certifie pas l’authenticité d’un article.

### Piloter le tracker à la voix ou au clavier

Ouvre le copilote et appuie sur le micro pour une demande en français. Une seconde pression annule l’écoute. Une fois la phrase reconnue, elle part au copilote local. Si tu as déjà commencé à écrire, la dictée complète ton texte et te laisse l’envoyer. Le bouton ↺ démarre une nouvelle conversation.

Le bouton utilise la reconnaissance vocale du navigateur seulement s’il sait traiter le français sur cet appareil. Si un module est disponible au téléchargement, le bouton d’installation te laisse choisir. Sinon, saisis la demande au clavier ou utilise la dictée de ton système selon tes propres réglages. Le tracker ne conserve pas d’enregistrement sonore.

| Pour… | Dis par exemple… |
| --- | --- |
| Changer de page | « Ouvre mon stock », « va sur Explorer », « ouvre les virements » |
| Chercher dans le flux | « Cherche une veste en cuir sous 90 euros avec une marge de 25 euros » |
| Ajuster une recherche | « Budget 80 » |
| Préparer un filtre | « Crée un filtre veste wax sous quatre-vingt-dix euros » |
| Préparer une vente | « Ajoute une vente manteau à 150 euros, achat 90 euros, frais 5 euros » |
| Corriger le brouillon | « Mets la vente à 140 », « marque Nike », « sans boost » |
| Ajouter au stock | « Ajoute au stock un pull à 35 euros » |
| Préparer un virement en attente | « Ajoute un virement de 50 euros hier » |
| Identifier une pièce | « Le blouson aviateur m’a rapporté combien ? » puis « le deuxième » |
| Comparer et simuler | « Ça fait beaucoup ? » puis « et si je l’avais vendu 175 euros ? » |
| Examiner les invendus | « Combien de stock dort depuis plus de 30 jours ? » |
| Repérer les pertes | « Combien j’ai perdu sur les ventes à perte ? » |

**Un brouillon ne modifie rien.** Tu peux le corriger, le confirmer, dire « ouvre le formulaire » lorsqu’il est proposé, ou « annule le brouillon ». Les filtres créés dans le chat démarrent en pause. L’activation est une modification séparée. Le budget du flux est un total estimé. Quand une recherche devient un filtre, le prix affiché maximum tient compte des frais configurés. L’exclusion d’un mot ou d’une couleur concerne seulement l’affichage du flux local. Elle ne modifie pas la collecte Vinted. Les filtres reliés aux bots et les modifications de filtres pendant la surveillance des achats sont bloqués.

Le sous-titre du copilote indique la mesure, la marque et la période en cours. Par exemple, demande « Mon CA en novembre », puis « Et en bénéfice sur cette même période ? », « Juste pour Nike » et « Reviens au calcul précédent ». Le copilote recalcule les montants depuis le carnet. Pour comparer deux marques, essaie « Compare le CA de Nike et Barbour en décembre », puis « Et le bénéfice ? ». « Toutes marques confondues » retire le filtre de marque.

Le contexte structuré de la dernière demande et jusqu’à quatre calculs précédents du carnet restent dans le même onglet pendant 20 minutes d’inactivité. Il peut inclure les champs d’un brouillon. Le jeton de confirmation reste dans la page et ne survit pas à la navigation. Le transfert vers un formulaire expire après 30 secondes. Le bouton ↺ efface le contexte de conversation. Les préférences explicitement mémorisées sont dans la base locale, partagée par les personnes qui utilisent ce tracker sans connexion. « Oublie mes préférences » les efface après confirmation. L’annulation reste possible pendant dix minutes. Ne rends pas le serveur accessible à d’autres appareils.

### Fonctionnement et limites

- Le service Ollama lancé par le tracker écoute sur `127.0.0.1:11435`, avec le cloud désactivé. Il s'arrête avec le lanceur. Aucun abonnement ou clé d’API de génération requis. Les fonctions de collecte Vinted du tracker restent distinctes.
- L’interprétation transmet à ce service local la question, le type d’indicateur précédent et des repères indiquant la présence de filtres. Évite de saisir des secrets. Le modèle ne reçoit ni le fichier du carnet, ni la configuration, ni les réponses précédentes. Il choisit une analyse dans une liste fermée. Il ne peut ni modifier le carnet ni commander des articles.
- Pour démarrer sans modèle, utilise `VT_SANS_IA=1 bash Lancer.command`. Pour proposer l’activation sur un autre Mac compatible, utilise `VT_ACTIVER_IA=1 bash Lancer.command`. Lancer directement `python3 lancer_copilote.py` conserve le mode classique par défaut.
- Les tests `python3 -m unittest test_ia_locale test_coach test_dialogue_fr test_commandes_fr test_assistant_complet test_conversation_fr` utilisent une base temporaire et un service simulé. Avec Node.js, `node test_widget_fr.cjs` simule le navigateur et la dictée. Le test du lanceur interroge le vrai modèle local sans consulter le carnet.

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

## Opportunités (Marques de niche, Top Vendeurs, Catégories, Favoris)

Dans le menu, « Marques de niche » puis « Opportunités », qui se déplie en trois pages. `/opportunities` ouvre Marques de niche ; les anciennes adresses redirigent.

- **Top Vendeurs** (`/opportunities/sellers`) propose quatre vues. Découverte trie les profils actifs relevés depuis moins de 14 jours par ventes cumulées, avec au plus trois vendeurs par famille de marque principale sauf recherche explicite. Ventes observées classe les annonces vendues de la collecte, filtres personnels compris. Rythme des profils compare deux relevés du compteur espacés d’au moins 18 h. Profils à vérifier montre les 100 premières places de la file. Toutes les trois minutes, `seller_pool.py` regroupe les annonces de l’exploration générale sur 14 jours par vendeur identifiable. Les ventes aussi vues par un filtre personnel sont écartées sauf vérification indépendante. La file alterne ventes observées et publications sur plusieurs jours. Un vendeur repéré peut avoir un compteur encore inconnu. Les contrôles Vinted restent espacés et les pauses réseau sont conservées au redémarrage. La couverture reste limitée aux vendeurs observés.
- **Catégories** (`/opportunities/categories`) : les types de vêtements qui se vendent le mieux. Un échantillon d'annonces neuves de l'exploration, tiré au hasard, est vérifié vers 48 h puis vers 7 jours : part vendue (indépendante de tes filtres), ventes repérées par l'outil, prix vendu et demandé, délai. Page d'une catégorie : marques les plus vendues et modèles qui se vendent (ancien onglet Modèles du Scan), avec un bouton pour créer le filtre.
- **Favoris** (`/opportunities/favorites`) : niches, modèles et vendeurs rangés en dossiers.

Ces deux mesures passent par une file lente à part (`marche.py`, une requête toutes les `marche_pause_s` secondes).

Scan et Traces ne sont plus au menu (Traces faisait doublon avec Filtres). Leurs pages restent accessibles par leur adresse et leurs données sont gardées, mais leur file de fond est arrêtée ; `"scans_actifs": true` dans `config.json` la relance.

Prix et CA sont des estimations (dernier prix affiché). Une annonce retirée n'est jamais comptée comme vendue.

## Trouver → Marques de niche

Ouvre `/opportunities/niches`. Les anciens liens vers `/opportunities/pepites` y mènent également.

- **Sélection** regroupe les pièces par marque, en dehors des filtres personnels et des grandes enseignes. Le menu sous le nom de la marque permet de changer de pièce. L’étoile enregistre la niche dans les favoris. « Préparer un filtre » ouvre le formulaire avec les critères disponibles. Rien n’est activé avant enregistrement.
- **À explorer** présente les marques repérées dans les annonces publiques sur 14 jours, chez au moins six vendeurs distincts pour une même pièce. Le prix médian affiché est un prix demandé. Le tracker renouvelle cette liste toutes les 30 minutes. Une mesure sur trois donne la priorité à ces candidates, en conservant les contrôles d’identité, d’offre et de diversité des vendeurs. « Analyser en priorité » met une marque en tête de la file habituelle.
- **Marques proches** propose les marques présentes chez au moins deux particuliers qui vendent aussi la marque choisie. Cette association aide à découvrir des marques. Elle ne démontre ni une similitude de prix ni une forte demande.

### Lecture des résultats

Les niches confirmées utilisent les annonces uniques vues pour la première fois il y a 2 à 30 jours. Il faut au moins 20 annonces, 70 % de suivi vérifié et 15 % de ventes détectées dans les 48 heures suivant la première observation. Il faut aussi au moins cinq ventes avec prix chez trois vendeurs ou plus. Le classement pondère la borne basse de Wilson par la vitesse et la régularité des prix. Le plafond part du quart inférieur des prix avant vente, avec un objectif de coefficient 2 par défaut après protection acheteur. La livraison est exclue sauf si `niche_livraison_eur` est renseigné.

Les premières ventes et les signaux d’intérêt portent sur sept jours. Ils ne donnent pas de plafond conseillé. Une disparition, une réservation ou des favoris ne sont jamais comptés comme une vente. Le tracker observe un échantillon de Vinted. Les montants négociés et la date exacte de publication sont inconnus.

La collecte continue si le navigateur est fermé. Le processus lancé par `Lancer.command` doit rester ouvert, le Mac éveillé et connecté à Internet. Les notifications du navigateur nécessitent un onglet Flux direct ouvert.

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
| `marche_pause_s` | 30 | Top Vendeurs et Catégories : une requête toutes les N secondes |
| `vendeurs_suivis_max` | 1500 | Vendeurs dont le compteur de ventes est relevé chaque jour |
| `vendeurs_rythme_min` | 0.15 | En dessous de ce rythme (ventes / jour), un vendeur n'est plus relevé |
| `categorie_echantillon_min` | 25 | Annonces vérifiées avant d'afficher la vitesse d'une catégorie |
| `scans_actifs` | false | Relance la file des scans et traces (pages retirées du menu) |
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

### Du vendeur au filtre d'achat

- **Accueil** propose jusqu’à trois pièces hors des filtres personnels avec des ventes chez plusieurs vendeurs, dont une vente détectée dans les sept derniers jours.
- **Top Vendeurs → Pièces vendues** compare 7, 14 ou 30 jours de ventes observées. La sélection privilégie la diversité des vendeurs et la stabilité du prix. Une recherche de marque inclut aussi les marques déjà suivies. **Comparer ses ventes** sur une fiche vendeur limite la sélection aux pièces qu’un autre vendeur a également vendues.
- La simulation d’achat exige au moins cinq ventes chez trois vendeurs, aucun n’en concentrant plus de la moitié. L’écart interquartile ne doit pas dépasser 60 % de la médiane. Le plafond calculé à partir du quart inférieur tient compte des frais configurés et du coefficient cible. Chaque filtre est à valider dans l’éditeur.
- **Flux direct** consulte un index local de ventes dédoublonnées sur 30 jours, y compris les observations de marques de niche et les autres recherches. La comparaison porte sur la marque, le type, le modèle et le public reconnus. Une différence d’état renseignée exclut les références issues d’autres recherches. Le mode « Marge prudente positive » est facultatif.
- Le dernier prix affiché avant détection d’une vente peut différer du prix négocié. Le nombre de ventes observées ne donne pas le taux de rotation. Celui-ci est calculé dans **Marques de niche** sur les échantillons suffisamment suivis.
