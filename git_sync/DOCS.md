# Git Sync

Synchronise le dossier de configuration de Home Assistant avec un dépôt GitHub privé.

À chaque démarrage, l'add-on :

1. sauvegarde les modifications faites dans l'interface (commit local) ;
2. récupère les changements de GitHub (PR mergées) ;
3. pousse le tout vers GitHub ;
4. si des changements sont arrivés : vérifie la configuration, puis recharge le YAML
   (`after_pull: reload`), redémarre (`restart`) ou ne fait rien (`none`).
   Si la config est invalide, les fichiers sont remis à l'état précédent.

## Ce qui est rechargé (depuis 1.2.0)

Avec `after_pull: reload`, recharger tout le YAML relance toutes les automatisations : leurs
attentes en cours et les scripts qui tournent sont perdus. Git Sync regarde donc les fichiers
arrivés de GitHub :

| Fichiers changés | Ce qui est fait |
|---|---|
| seulement `dashboards/`, `www/`, `tests/`, `.github/`, `*.md`, `.gitignore` | rien (un tableau de bord YAML est relu au prochain chargement de la page) |
| les mêmes, plus `themes/` | `frontend.reload_themes` |
| n'importe quel autre fichier | `homeassistant.reload_all`, comme avant |

La configuration est vérifiée dans tous les cas. `restart` et `none` ne changent pas.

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

## Apps déclarées dans `apps.yaml` (depuis 1.1.0)

Si la config contient un fichier `apps.yaml`, Git Sync l'applique à chaque exécution
(sans rien toucher si tout est déjà conforme) :

```yaml
repositories:              # dépôts à ajouter à la boutique d'apps
  - https://github.com/bokub/ha-linky
apps:
  linky:                   # slug court ou complet (cf6b56a3_linky)
    state: started         # started (défaut) ou stopped
    boot: auto             # facultatif : auto / manual
    watchdog: true         # facultatif
    auto_update: false     # facultatif
    options:               # réglages de l'app (fusionnés avec les réglages actuels ;
                           #  les listes sont fusionnées élément par élément)
      meters:
        - prm: "00000000000000"
          token: !secret linky_token   # valeur lue dans secrets.yaml, jamais sur GitHub
```

1. ajoute les dépôts manquants ;
2. installe les apps absentes ;
3. met à jour les réglages qui diffèrent, puis redémarre l'app si elle tournait ;
4. démarre ou arrête l'app selon `state`.

Un `!secret` absent de `secrets.yaml` bloque l'étape apps (le statut l'indique) sans
toucher au reste. Les valeurs des secrets ne sont jamais écrites dans le journal.
Cette fonction demande le rôle Supervisor `manager`.
