# Même base que l'app Music Assistant : mêmes versions de Python et de deno, déjà sur la machine.
FROM ghcr.io/music-assistant/server:2.11.3

RUN uv pip install --no-cache "yt-dlp[default]"
COPY essai.py /essai/essai.py
COPY calcul_garde.py /essai/extension/yt_dlp_plugins/extractor/calcul_garde.py
COPY run.sh /essai/run.sh

ENTRYPOINT []
CMD [ "sh", "/essai/run.sh" ]
