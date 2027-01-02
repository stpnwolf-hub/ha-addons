# Musique

Music Assistant officiel (même image, même version), avec deux ajouts :

- `calcul_garde.py` : extension yt-dlp. Le calcul que YouTube impose reste en mémoire au lieu d'être refait à chaque titre.
- `preparation.py` : tient prêts le premier titre de chaque liste, un titre tiré au sort par liste (listes mélangées),
  les titres avec un cœur et les 20 derniers joués. Rien n'est préparé pendant qu'une enceinte joue, ni entre 1 h et 6 h.

`pose.py` les pose à la construction et l'arrête si Music Assistant a changé à ces endroits.

**Premier démarrage** : avec l'option `reprendre_de` (le nom interne de l'app d'origine), les données de celle-ci sont
recopiées une seule fois. L'arrêter avant (elles utilisent les mêmes ports) et la garder arrêtée : c'est le retour arrière.

**Image** : fabriquée par GitHub (`.github/workflows/musique.yml`) et téléchargée par le mini PC. Fabriquée sur place, elle
alourdissait chaque sauvegarde d'environ 750 Mo.

**Mettre à jour** : changer la version dans `Dockerfile` et `config.yaml`, fusionner, attendre que l'image soit publiée,
puis mettre l'app à jour dans Home Assistant. À supprimer le jour où Music Assistant garde
lui-même ce calcul.
