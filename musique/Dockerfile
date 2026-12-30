# Music Assistant officiel, à l'identique, plus deux fichiers (voir README.md).
FROM ghcr.io/music-assistant/server:2.11.3

COPY reprise.py demarre.sh /ajouts/
COPY calcul_garde.py /tmp/ajouts/
COPY preparation.py /tmp/ajouts/
# La construction s'arrête si Music Assistant a changé là où on se branche.
COPY pose.py /tmp/ajouts/
RUN python /tmp/ajouts/pose.py && rm -r /tmp/ajouts

ENTRYPOINT [ "/usr/bin/tini", "-s", "--", "sh", "/ajouts/demarre.sh" ]
