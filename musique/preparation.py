"""Prépare d'avance les titres qu'on a le plus de chances de lancer (ajout au fournisseur YouTube Music).

Sont préparés : le premier titre de chaque liste, un titre tiré au sort par liste (pour les listes
lancées mélangées), les titres avec un cœur, les 20 derniers joués. Une adresse YouTube vaut environ
six heures ; elle est renouvelée quand rien ne joue, jamais entre 1 h et 6 h du matin.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import sys
import time
from datetime import datetime
from functools import wraps
from urllib.parse import parse_qs, urlparse

from music_assistant_models.enums import MediaType, PlaybackState, QueueOption

MARGE_S = 1800  # une adresse qui expire bientôt ne sert plus : le titre doit pouvoir finir
RENOUVELLE_S = 3600
TOUR_S = 120  # un tour toutes les deux minutes ; il ne coûte rien quand tout est prêt
PAUSE_S = 4  # entre deux titres, pour ménager le mini PC et YouTube
LISTES_S = 1800  # les listes sont relues toutes les demi-heures
ECHEC_S = 3600  # un titre refusé n'est pas redemandé avant une heure
NUIT = range(1, 6)
COEURS = 40
DERNIERS = 20


def _expire(fmt) -> float:
    with contextlib.suppress(KeyError, IndexError, ValueError):
        return float(parse_qs(urlparse(fmt["url"]).query)["expire"][0])
    return 0.0


class Preparation:
    """Les titres prêts et le travail de fond."""

    def __init__(self, fournisseur):
        self.f = fournisseur
        self.mass = fournisseur.mass
        self.log = fournisseur.logger.getChild("preparation")
        self.prets = {}  # titre -> format prêt à jouer
        self.en_cours = {}  # titre -> calcul en cours, partagé par ceux qui l'attendent
        self.tirages = {}  # adresse de liste -> (adresse du titre tiré, titre)
        self.echecs = {}
        self.voulus = []
        self.lu = 0.0
        self.remis_a_zero = 0.0

    def valable(self, titre, marge) -> bool:
        return titre in self.prets and _expire(self.prets[titre]) - time.time() > marge

    async def donne(self, titre, calcule):
        """Rend un titre prêt, ou le calcule. Un titre rendu est refait plus tard : un second
        essai (adresse refusée par YouTube) repart ainsi d'une adresse neuve."""
        if self.valable(titre, MARGE_S):
            self.log.info("Titre prêt d'avance : %s", titre)
            return self.prets.pop(titre)
        self.prets.pop(titre, None)
        debut = time.monotonic()
        fmt = await self.calcule(titre, calcule)
        self.log.info("Titre calculé à la demande en %.1f s : %s", time.monotonic() - debut, titre)
        return fmt

    async def calcule(self, titre, calcule):
        if titre not in self.en_cours:
            tache = asyncio.ensure_future(self._calcule(calcule))
            self.en_cours[titre] = tache
            tache.add_done_callback(lambda _: self.en_cours.pop(titre, None))
        return await asyncio.shield(self.en_cours[titre])

    async def _calcule(self, calcule):
        try:
            return await calcule()
        except Exception:
            # Ce qui est gardé en mémoire est peut-être périmé : un second essai repart de zéro.
            # Pas plus d'une fois par dix minutes, sinon un titre retiré de YouTube coûterait cher.
            if self.remis_a_zero and time.monotonic() - self.remis_a_zero < 600:
                raise
            self.remis_a_zero = time.monotonic()
            if garde := sys.modules.get("yt_dlp_plugins.extractor.calcul_garde"):
                garde.oublie()
            return await calcule()

    def _titre(self, item):
        """L'identifiant YouTube d'un titre, s'il vient de ce compte."""
        for lien in getattr(item, "provider_mappings", None) or ():
            if lien.provider_domain == self.f.domain and lien.available:
                return lien.item_id
        if getattr(item, "provider", None) in (self.f.instance_id, self.f.domain):
            return item.item_id
        return None

    async def relit(self):
        """Refait la liste des titres à tenir prêts."""
        voulus, vues = [], set()
        for liste in await self.mass.music.playlists.library_items(limit=100):
            if liste.is_dynamic or "random" in liste.name.lower():
                continue  # son contenu change à chaque lancement
            try:
                titres = await self.mass.music.playlists.tracks(liste.item_id, "library")
            except Exception as err:  # noqa: BLE001
                self.log.debug("Liste illisible %s : %s", liste.item_id, err)
                continue
            jouables = [(t.uri, i) for t in titres if (i := self._titre(t))]
            if not jouables:
                continue
            vues.add(liste.uri)
            voulus.append(jouables[0][1])
            ancien = self.tirages.get(liste.uri)
            if ancien not in jouables:
                ancien = self.tirages[liste.uri] = random.choice(jouables)
            voulus.append(ancien[1])
        for uri in set(self.tirages) - vues:
            del self.tirages[uri]
        for t in await self.mass.music.recently_played(
            limit=DERNIERS, media_types=[MediaType.TRACK], fully_played_only=False
        ):
            voulus.append(self._titre(t))
        for t in await self.mass.music.tracks.library_items(
            favorite=True, limit=COEURS, order_by="timestamp_added_desc", summary=False
        ):
            voulus.append(self._titre(t))
        self.voulus = [t for t in dict.fromkeys(voulus) if t]
        self.lu = time.monotonic()
        for t in set(self.prets) - set(self.voulus):
            del self.prets[t]

    def tire(self, uri):
        """Le titre tiré d'avance pour une liste mélangée ; le suivant est tiré au prochain tour."""
        choix = self.tirages.get(uri)
        if not choix or not self.valable(choix[1], MARGE_S):
            return None
        del self.tirages[uri]
        self.lu = 0.0
        return choix[0]

    def _occupe(self) -> bool:
        return any(q.state == PlaybackState.PLAYING for q in self.mass.player_queues.all())

    async def tourne(self):
        await asyncio.sleep(30)
        while True:
            try:
                await self._tour()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                self.log.warning("Préparation interrompue : %s", err)
            await asyncio.sleep(TOUR_S)

    async def _tour(self):
        if datetime.now().astimezone().hour in NUIT or self._occupe():
            return
        if not self.lu or time.monotonic() - self.lu > LISTES_S:
            await self.relit()
        faits = 0
        for titre in self.voulus:
            if self.valable(titre, RENOUVELLE_S):
                continue
            if time.monotonic() - self.echecs.get(titre, -ECHEC_S) < ECHEC_S:
                continue
            if self._occupe():
                break
            try:
                self.prets[titre] = await self.calcule(titre, lambda t=titre: self.f.calcule_format(t))
                faits += 1
            except Exception as err:  # noqa: BLE001
                self.echecs[titre] = time.monotonic()
                self.log.debug("Titre non préparé %s : %s", titre, err)
            await asyncio.sleep(PAUSE_S)
        if faits:
            prets = sum(self.valable(t, MARGE_S) for t in self.voulus)
            self.log.info("%d titres préparés, %d prêts sur %d", faits, prets, len(self.voulus))


def _uri_de_liste(media):
    if isinstance(media, list):
        media = media[0] if len(media) == 1 else None
    uri = media if isinstance(media, str) else getattr(media, "uri", None)
    return uri if uri and "playlist" in uri else None


def branche(fournisseur, file_de_lecture):
    """Ajoute la préparation au fournisseur YouTube Music et à la file de lecture."""
    format_origine = fournisseur._get_stream_format
    charge_origine = fournisseur.loaded_in_mass
    decharge_origine = fournisseur.unload
    joue_origine = file_de_lecture._handle_play_media

    async def calcule_format(self, titre):
        return await format_origine(self, item_id=titre)

    @wraps(format_origine)
    async def _get_stream_format(self, item_id, *, require_login=False):
        prep = getattr(self, "preparation", None)
        if require_login or prep is None:
            return await format_origine(self, item_id=item_id, require_login=require_login)
        return await prep.donne(item_id, lambda: format_origine(self, item_id=item_id))

    @wraps(charge_origine)
    async def loaded_in_mass(self):
        await charge_origine(self)
        self.preparation = Preparation(self)
        self.tache_preparation = self.mass.create_task(self.preparation.tourne())

    @wraps(decharge_origine)
    async def unload(self, is_removed=False):
        if tache := getattr(self, "tache_preparation", None):
            tache.cancel()
        await decharge_origine(self, is_removed)

    fournisseur.calcule_format = calcule_format
    fournisseur._get_stream_format = _get_stream_format
    fournisseur.loaded_in_mass = loaded_in_mass
    fournisseur.unload = unload

    if getattr(file_de_lecture, "_tirage_prepare", False):
        return

    @wraps(joue_origine)
    async def _handle_play_media(
        self, queue_id, media, option, radio_mode, start_item, sort_field, sort_direction, shuffle, start_position
    ):
        with contextlib.suppress(Exception):
            file = self.get(queue_id)
            melange = file.shuffle_enabled if shuffle is None else shuffle
            uri = _uri_de_liste(media)
            if melange and uri and start_item is None and not radio_mode and option in (None, QueueOption.PLAY, QueueOption.REPLACE):
                for f in self.mass.providers:
                    if prep := getattr(f, "preparation", None):
                        start_item = prep.tire(uri)
                        break
        return await joue_origine(
            self, queue_id, media, option, radio_mode, start_item, sort_field, sort_direction, shuffle, start_position
        )

    file_de_lecture._handle_play_media = _handle_play_media
    file_de_lecture._tirage_prepare = True
