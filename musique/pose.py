"""Pose nos deux fichiers dans Music Assistant, à la construction de l'app."""

import inspect
import pathlib
import shutil
import sysconfig

from music_assistant.controllers.player_queues import PlayerQueuesController
from music_assistant.providers import ytmusic

ICI = pathlib.Path(__file__).parent
fournisseur = ytmusic.YoutubeMusicProvider

attendus = {
    fournisseur._get_stream_format: ["self", "item_id", "require_login"],
    fournisseur.loaded_in_mass: ["self"],
    fournisseur.unload: ["self", "is_removed"],
    PlayerQueuesController._handle_play_media: [
        "self", "queue_id", "media", "option", "radio_mode", "start_item",
        "sort_field", "sort_direction", "shuffle", "start_position",
    ],
}
for fonction, noms in attendus.items():
    trouves = list(inspect.signature(fonction).parameters)
    if trouves != noms:
        raise SystemExit(f"Music Assistant a changé : {fonction.__qualname__}{trouves}")

extension = pathlib.Path(sysconfig.get_path("purelib")) / "yt_dlp_plugins/extractor"
extension.mkdir(parents=True)
shutil.copy(ICI / "calcul_garde.py", extension)

module = pathlib.Path(ytmusic.__file__)
shutil.copy(ICI / "preparation.py", module.parent)
with module.open("a") as f:
    f.write(
        "\n\nfrom music_assistant.controllers.player_queues import PlayerQueuesController  # noqa: E402\n"
        "from .preparation import branche  # noqa: E402\n\n"
        "branche(YoutubeMusicProvider, PlayerQueuesController)\n"
    )
