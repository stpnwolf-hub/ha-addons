# Git Sync

Synchronise le dossier de configuration de Home Assistant avec un dépôt GitHub privé.

À chaque démarrage, l'add-on :

1. sauvegarde les modifications faites dans l'interface (commit local) ;
2. récupère les changements de GitHub (PR mergées) ;
3. pousse le tout vers GitHub ;
4. si des changements sont arrivés : vérifie la configuration, puis recharge le YAML
   (`after_pull: reload`), redémarre (`restart`) ou ne fait rien (`none`).
   Si la config est invalide, les fichiers sont remis à l'état précédent.

En cas de conflit (même fichier modifié dans l'UI et sur GitHub), rien n'est appliqué et
les modifs locales sont poussées sur une branche `ha-conflit-...`.

Le statut est publié dans l'entité `sensor.git_sync` (attributs : message, commit,
public_key, detail, last_run).

## Première installation

1. Démarrer l'add-on une fois : il génère une clé SSH et affiche la clé publique dans le journal
   (et dans l'attribut `public_key` de `sensor.git_sync`).
2. Sur GitHub, dépôt de config > Settings > Deploy keys > Add deploy key : coller la clé,
   cocher **Allow write access**.
3. Redémarrer l'add-on : il initialise Git dans le dossier de config et pousse la config
   (sans secrets.yaml, .storage, bases de données ni journaux).

## Options

- `repository` : URL SSH du dépôt.
- `branch` : branche suivie (`main`).
- `after_pull` : `reload` (défaut), `restart` ou `none`.
