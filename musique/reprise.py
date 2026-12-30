"""Au tout premier démarrage, reprend les données de l'app Music Assistant d'origine.

Demande au Supervisor une sauvegarde de cette seule app, la recopie ici, puis l'efface.
Rien ne sort du mini PC. L'app d'origine n'est pas modifiée : elle reste le chemin de retour.
"""

import json
import os
import shutil
import sys
import tarfile
import urllib.request

DONNEES = "/data"
TEMOIN = f"{DONNEES}/settings.json"


def appelle(methode, chemin, corps=None):
    demande = urllib.request.Request(
        "http://supervisor" + chemin, method=methode,
        data=None if corps is None else json.dumps(corps).encode(),
        headers={"Authorization": f"Bearer {os.environ['SUPERVISOR_TOKEN']}", "Content-Type": "application/json"},
    )
    return urllib.request.urlopen(demande, timeout=900)  # noqa: S310


def reprend(origine):
    attente = f"{DONNEES}/reprise"
    shutil.rmtree(attente, ignore_errors=True)
    os.makedirs(attente)
    rep = json.load(appelle("POST", "/backups/new/partial", {"name": "Passage à Musique", "addons": [origine]}))
    code = rep["data"]["slug"]
    try:
        with appelle("GET", f"/backups/{code}/download") as r, open(f"{attente}/tout.tar", "wb") as f:
            shutil.copyfileobj(r, f)
        with tarfile.open(f"{attente}/tout.tar") as tout:
            nom = next(n for n in tout.getnames() if n.endswith((f"{origine}.tar.gz", f"{origine}.tar")))
            with tarfile.open(fileobj=tout.extractfile(nom), mode="r|*") as app:
                app.extractall(f"{attente}/app", filter="data")
        source = f"{attente}/app/data"
        if not os.path.isfile(f"{source}/settings.json"):
            raise RuntimeError("la sauvegarde ne contient pas les réglages")
        # Les réglages en dernier : leur présence dit que la reprise est complète.
        for nom in sorted(os.listdir(source), key=lambda n: n == "settings.json"):
            if nom == "options.json":
                continue
            cible = f"{DONNEES}/{nom}"
            if os.path.isdir(cible):
                shutil.rmtree(cible)
            shutil.move(f"{source}/{nom}", cible)
    finally:
        appelle("DELETE", f"/backups/{code}").close()
        shutil.rmtree(attente, ignore_errors=True)


if os.path.isfile(TEMOIN):
    sys.exit(0)
origine = json.load(open(f"{DONNEES}/options.json")).get("reprendre_de")
if not origine:
    sys.exit(0)
print(f"Premier démarrage : reprise des données de {origine}", flush=True)
reprend(origine)
print("Reprise terminée", flush=True)
