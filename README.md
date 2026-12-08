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

## Flux direct

- **Nouveauté** = annonce plus récente que la plus récente déjà vue pour ce filtre. Au lancement (et à l'ajout d'un filtre), une première lecture fixe ce repère sans rien signaler : les annonces déjà en ligne ne déclenchent jamais d'alerte.
- **Rattrapage** : si toute une page de 96 annonces est nouvelle, les pages suivantes sont lues (2 au plus par défaut).
- **Doublons** : une annonce trouvée par plusieurs filtres n'apparaît et ne notifie qu'une fois (elle compte quand même dans les statistiques de chaque filtre).
- **Erreurs** : sur 429, 5xx ou coupure réseau, le flux attend 2 s, 4 s, 8 s… jusqu'à 2 min, puis ouvre une nouvelle session après 3 échecs d'affilée.
- **Santé** : pastille à côté de « Flux direct » (vert = OK, orange = dégradé, rouge = pause) et détail sur `http://localhost:8765/api/health`.

## Notifications

- **Une notification par annonce**, jamais deux fois la même. **Un clic ouvre l'annonce exacte sur Vinted.**
- **Page « Flux direct » ouverte** (avec la permission du navigateur) : c'est le navigateur qui notifie. Les notifications macOS sont alors suspendues pour éviter les doublons.
- **Page fermée** : notifications macOS. Pour qu'un clic ouvre l'annonce, installe une fois `brew install terminal-notifier`. Sans lui, macOS ne sait pas ouvrir un lien depuis une notification : l'annonce s'ouvre alors directement dans le navigateur (`mac_secours`: `ouvrir`), ou rien ne se passe (`aucun`).
- **Bouton « Notifications : activées / coupées »** : coupe ou réactive tout (navigateur et macOS) sans changer le mode `toutes` / `affaires`. Les annonces continuent d'arriver dans le flux.

## Tests

```bash
python3 -m unittest discover -s tests -p "test_*.py"   # flux direct, filtres, site local (aucune requête Vinted)
python3 tests/browser_notifications.py                 # scénario navigateur (nécessite Playwright + Chromium)
```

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
| `notifications` | true | Interrupteur général des notifications (bouton du flux direct) |
| `notif_mac` | toutes | `toutes`, `affaires` (bonnes affaires seulement) ou `aucune` |
| `notif_max_par_passage` | 5 | Notifications au plus par lecture d'un filtre (les autres restent dans le flux) |
| `mac_secours` | ouvrir | Sans terminal-notifier : `ouvrir` l'annonce dans le navigateur, ou `aucun` |

**Comment l'outil limite ses requêtes** : à chaque analyse, il relit tes recherches (96 annonces par requête). Une annonce encore présente est en vente. Il n'ouvre la page d'une annonce que si elle a disparu des résultats, pour savoir si elle a été vendue ou supprimée.

## En cas de problème

- **HTTP 403 ou 401 en boucle** : Vinted te bloque. Arrête quelques heures, augmente les pauses et réduis `max_verifs_par_cycle`. Ne lance pas l'outil depuis un VPN de datacenter.
- **Beaucoup d'« indéterminé » dans le log** : l'API de vérification a changé. Lance `test` et envoie-moi la sortie.
- **Une URL ne donne rien** : certaines pages Vinted (/member, /items) ne sont pas des recherches. Il faut une URL `/catalog?...`.

## Limites

- L'outil utilise l'API web non officielle de Vinted. Elle peut changer sans préavis, et l'extraction automatisée est contraire aux conditions d'utilisation de Vinted. Usage perso uniquement, à volume raisonnable.
- Il ne voit que les ventes postérieures au lancement d'un tracker : pas d'historique.
- Le statut « vendu » se déduit de la fermeture de l'annonce. Une annonce fermée pour une autre raison peut rarement passer pour une vente.
