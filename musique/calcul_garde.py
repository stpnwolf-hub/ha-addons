"""Garde en mémoire le calcul que YouTube impose (extension yt-dlp, chargée toute seule).

Sans elle, yt-dlp télécharge et analyse le lecteur de YouTube (2,8 Mo de code) à chaque titre.
Ici, un seul processus deno reste ouvert et garde les fonctions déjà extraites : seul le petit
calcul propre au titre reste à faire. Au moindre problème, yt-dlp reprend son calcul habituel.
"""

from __future__ import annotations

import collections
import contextlib
import copy
import json
import subprocess
import threading
import time

from yt_dlp.extractor.youtube import YoutubeIE
from yt_dlp.extractor.youtube.jsc._builtin.deno import DenoJCP
from yt_dlp.extractor.youtube.jsc.provider import (
    JsChallengeProviderError,
    JsChallengeProviderResponse,
    JsChallengeResponse,
    JsChallengeType,
    NChallengeOutput,
    SigChallengeOutput,
    register_preference,
    register_provider,
)

LECTEURS_GARDES = 2  # YouTube en sert parfois deux pendant un changement de version
DELAI_S = 40

_BOUCLE = """
const gardes = new Map();
const enc = new TextEncoder();
const dit = (o) => { const b = enc.encode(JSON.stringify(o) + "\\n"); let i = 0; while (i < b.length) i += Deno.stdout.writeSync(b.subarray(i)); };
console.log = () => {};
const traite = (q) => {
  if (q.player) {
    const pre = jsc.default({type: "player", player: q.player, requests: [], output_preprocessed: true}).preprocessed_player;
    const r = {n: null, sig: null};
    Function("_result", pre)(r);
    gardes.delete(q.url);
    gardes.set(q.url, r);
    while (gardes.size > q.max) gardes.delete(gardes.keys().next().value);
  }
  const f = gardes.get(q.url);
  if (!f) return {inconnu: true};
  return {ok: q.requests.map((d) => Object.fromEntries(d.challenges.map((c) => [c, f[d.type](c)])))};
};
dit({pret: true});
let reste = "";
const dec = new TextDecoder();
for await (const bout of Deno.stdin.readable) {
  const morceaux = (reste + dec.decode(bout, {stream: true})).split("\\n");
  reste = morceaux.pop();
  for (const l of morceaux) {
    if (!l) continue;
    let rep;
    try { rep = traite(JSON.parse(l)); } catch (e) { rep = {erreur: String(e).slice(0, 300)}; }
    dit(rep);
  }
}
"""


class _Calculateur:
    """Le processus deno gardé ouvert ; un seul calcul à la fois."""

    def __init__(self):
        self.verrou = threading.Lock()
        self.proc = None

    def _demarre(self, code, cmd, env):
        import os
        import tempfile

        fd, self.script = tempfile.mkstemp(suffix=".js", prefix="calcul-garde-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(code + _BOUCLE)
        self.proc = subprocess.Popen(  # noqa: S603
            [*cmd, self.script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env,
        )
        if not json.loads(self._ligne()).get("pret"):
            raise JsChallengeProviderError("calcul gardé : démarrage refusé")

    def _ligne(self):
        garde = threading.Timer(DELAI_S, self.proc.kill)
        garde.start()
        try:
            ligne = self.proc.stdout.readline()
        finally:
            garde.cancel()
        if not ligne:
            raise JsChallengeProviderError("calcul gardé : processus arrêté")
        return ligne

    def _demande(self, q):
        self.proc.stdin.write(json.dumps(q) + "\n")
        self.proc.stdin.flush()
        return json.loads(self._ligne())

    def resous(self, url, requests, lecteur, code, cmd, env):
        with self.verrou:
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self._demarre(code(), cmd, env)
                q = {"url": url, "requests": requests, "max": LECTEURS_GARDES}
                rep = self._demande(q)
                if rep.get("inconnu"):
                    rep = self._demande({**q, "player": lecteur()})
                if "ok" not in rep:
                    raise JsChallengeProviderError(f"calcul gardé : {rep.get('erreur')}")
                return rep["ok"]
            except (OSError, ValueError) as err:
                self.arrete()
                raise JsChallengeProviderError(f"calcul gardé : {err}") from err
            except JsChallengeProviderError:
                self.arrete()
                raise

    def arrete(self):
        if self.proc is not None:
            with contextlib.suppress(OSError):
                self.proc.kill()
            self.proc = None


CALCULATEUR = _Calculateur()


@register_provider
class CalculGardeJCP(DenoJCP):
    PROVIDER_NAME = "calcul-garde"

    def _real_bulk_solve(self, /, requests):
        groupes = collections.defaultdict(list)
        for r in requests:
            groupes[r.input.player_url].append(r)
        for url, lot in groupes.items():
            code = lambda: (  # noqa: E731
                f"{self._lib_script.code}\nfunction require(n) {{ const r = (lib?.lib ?? lib)[n]; "
                f"if (!r) throw `Missing ${{n}}`; return r; }}\n{self._core_script.code}\n"
            )
            self.logger.info("Calcul YouTube gardé en mémoire")
            oks = CALCULATEUR.resous(
                url,
                [{"type": r.type.value, "challenges": r.input.challenges} for r in lot],
                lambda: self._get_player(lot[0].video_id, url),  # noqa: B023
                code,
                [self.runtime_info.path, "run", *self._DENO_BASE_OPTIONS, "--no-npm", "--cached-only"],
                self._get_env_options(),
            )
            for r, ok in zip(lot, oks, strict=True):
                sortie = NChallengeOutput if r.type is JsChallengeType.N else SigChallengeOutput
                yield JsChallengeProviderResponse(r, JsChallengeResponse(r.type, sortie(ok)))


@register_preference(CalculGardeJCP)
def _avant_les_autres(provider, requests):
    return 2000


# Le lecteur téléchargé, gardé d'un titre à l'autre (yt-dlp l'oublie à chaque titre).
_lecteurs = collections.OrderedDict()
_charge = YoutubeIE._load_player


def _load_player(self, video_id, player_url, fatal=True):
    cle = self._player_js_cache_key(player_url)
    if cle in _lecteurs:
        self._code_cache.setdefault(cle, _lecteurs[cle])
    code = _charge(self, video_id, player_url, fatal=fatal)
    if code:
        _lecteurs[cle] = code
        while len(_lecteurs) > LECTEURS_GARDES:
            _lecteurs.popitem(last=False)
    return code


if not getattr(YoutubeIE, "_lecteur_garde", False):
    YoutubeIE._load_player = _load_player
    YoutubeIE._lecteur_garde = True


# Le réglage du client (une page de music.youtube.com relue à chaque titre), gardé une heure.
CLIENT_GARDE_S = 3600
_clients = {}
_reglage = YoutubeIE._download_ytcfg


def _download_ytcfg(self, client, video_id):
    if client != "web_music":
        return _reglage(self, client, video_id)
    cle = (client, self.is_authenticated)
    garde = _clients.get(cle)
    if garde and time.monotonic() - garde[0] < CLIENT_GARDE_S:
        return copy.deepcopy(garde[1])
    reglage = _reglage(self, client, video_id)
    if reglage:
        _clients[cle] = (time.monotonic(), copy.deepcopy(reglage))
    return reglage


def oublie():
    """Repart de zéro : appelé quand un titre refuse de se préparer."""
    _clients.clear()
    _lecteurs.clear()


if not getattr(YoutubeIE, "_client_garde", False):
    YoutubeIE._download_ytcfg = _download_ytcfg
    YoutubeIE._client_garde = True
