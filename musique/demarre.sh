#!/bin/sh
# Si la reprise échoue, l'app s'arrête : elle ne doit pas repartir d'un Music Assistant vide.
set -e
python /ajouts/reprise.py
exec /usr/local/bin/entrypoint.sh --data-dir /data --cache-dir /data/.cache
