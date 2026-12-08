# Résumé de la conversation

## Objectif initial

Améliorer le bot Vinted Tracker pour recevoir les nouvelles annonces le plus rapidement possible dans le flux `/feed`, avec notifications et fonctionnement local sur macOS.

## Projet concerné

- Projet local : `/Users/leo/Desktop/vinted-tracker/`
- Interface locale : `http://localhost:8765/feed`
- Lancement : `Lancer.command`

## Corrections réalisées

- Démarrage explicite et journalisé du thread « Flux direct ».
- Ajout de commentaires explicatifs dans les grandes parties du code et du README.
- Affichage des annonces directes une par une au lieu de publier tout un lot dans le même passage.
- Ajout d’en-têtes HTTP anti-cache et d’un paramètre de rafraîchissement unique.
- Ajout de `new_since` pour demander les annonces récentes à Vinted.
- Ralentissement adaptatif en cas de réponse HTTP `429`.
- Priorité donnée au flux direct : l’analyse classique est reportée lorsqu’un flux direct est actif afin d’éviter les blocages Vinted.
- Ajout de `.gitignore` pour exclure la base SQLite, les journaux, les diagnostics, les archives et la configuration locale.
- Ajout de `config.example.json` comme modèle de configuration publiable.

## Tests réalisés

- Le serveur local a été démarré et vérifié sur le port `8765`.
- Le flux a été ouvert et vérifié dans Chrome.
- Les logs ont confirmé des annonces reçues individuellement.
- Des erreurs `429` ont été observées avec un rythme trop agressif, puis réduites en donnant la priorité au flux direct.
- Les captures comparant Vinted et le bot ont montré un délai d’environ 2 à 3 minutes avant que Vinted rende certaines annonces visibles dans son catalogue public.

## Limite importante

Le bot utilise une API web non officielle et le catalogue public Vinted. Vinted peut donc publier une annonce dans son catalogue avec plusieurs minutes de retard. Accélérer les requêtes ne supprime pas ce délai et augmente le risque de `429` ou de blocage.

Souk annonce un flux « instantané », mais ne publie pas sa méthode technique ni un délai garanti. Il utilise vraisemblablement une infrastructure propriétaire différente du simple polling public.

## État final local

- Le tracker peut être relancé avec `Lancer.command`.
- L’analyse classique est mise en pause quand le flux direct est actif.
- Les notifications macOS et le son du flux sont disponibles.
- Le délai réellement atteignable dépend de la disponibilité des annonces dans les services Vinted.

## Publication GitHub

Le code commenté a été publié dans le dépôt public :

https://github.com/declochezzleo-pixel/vinted-tracker

Fichiers exclus de la publication : base de données, journaux, diagnostics, archives ZIP et configuration locale.


