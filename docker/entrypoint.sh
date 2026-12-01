#!/bin/sh
# Each start: a configuration and a library for `bdnex serve` to open (an empty one the first time, an upgraded one after an update).
set -e
# The three folders must exist and be writable by the user the container runs as (PUID:PGID). A missing one is created by
# Docker as root, and then nothing can be written: say so, rather than a traceback from deep inside bdnex.
for folder in /config /data /covers; do
    if [ ! -w "$folder" ]; then
        echo "bdnex: $folder is not writable by $(id -u):$(id -g). Create the folder on the host first (mkdir -p config data covers)," >&2
        echo "bdnex: make it yours (chown $(id -u):$(id -g) ...), or set PUID / PGID in .env to its owner (id -u, id -g)." >&2
        exit 1
    fi
done
if [ ! -f "$BDNEX_CONFIG" ]; then
    cp /usr/share/bdnex-docker.yaml "$BDNEX_CONFIG"
    chmod 600 "$BDNEX_CONFIG"  # you will put passwords and tokens in it: nobody else on the host should read it
    echo "bdnex: wrote $BDNEX_CONFIG (edit it to change the settings)" >&2
fi
python - <<'PY'
from bdnex.config import load_config
from bdnex.library import Library

settings = load_config().settings
# An empty library on the first start. On a later one, opening it for writing is what upgrades a library made by an older release (a copy is
# kept beside it first): the page only reads, and says "this bdnex needs schema vN" until something has upgraded it.
Library.for_settings(settings).close()
PY
exec "$@"
