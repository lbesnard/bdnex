# bdnex with its web page: `docker compose up`. See docs/guides/docker.md.

# SQLite is built here, not taken from Debian: the version Debian ships (3.46.1) has the "WAL-reset" bug (a checkpoint racing a write, with
# several connections open on a library in write-ahead-log mode, can lose pages and corrupt the file), fixed in 3.51.3 and in every later version.
# The web page opens a connection for every change you make while an import runs: exactly what the bug needs. The source is pinned by its checksum.
FROM python:3.12-slim AS sqlite
ARG SQLITE_YEAR=2026
ARG SQLITE_VERSION=3550000
ARG SQLITE_SHA256=1d9c4569215c99f8e8e1c4a8aa405a89105de45bb1ce010a6bfba9dfa74049e8
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc make libc6-dev curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/sqlite.tar.gz "https://www.sqlite.org/${SQLITE_YEAR}/sqlite-autoconf-${SQLITE_VERSION}.tar.gz" \
    && echo "${SQLITE_SHA256}  /tmp/sqlite.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/sqlite.tar.gz -C /tmp \
    && cd "/tmp/sqlite-autoconf-${SQLITE_VERSION}" \
    && ./configure --prefix=/opt/sqlite --disable-static CFLAGS="-O2 -DSQLITE_ENABLE_COLUMN_METADATA" \
    && make -j"$(nproc)" && make install

FROM python:3.12-slim

# Links the image (ghcr.io) to this repository: it shows under the repo's Packages and takes its visibility.
LABEL org.opencontainers.image.source="https://github.com/lbesnard/bdnex" \
      org.opencontainers.image.description="bdnex: a library manager for French comics, with its web page" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later"

# CBR (RAR) files: unar (free, in Debian's main repository) reads them; rarfile prefers it. bsdtar stays as the last resort, but libarchive's
# RAR reader fails on many real RAR4 files ("Failed the read enough data"). unrar is not here: its license is not free, and this image is AGPL.
# Build tools are not needed, every dependency has a wheel.
RUN apt-get update \
    && apt-get install -y --no-install-recommends unar libarchive-tools \
    && rm -rf /var/lib/apt/lists/*

# Python's sqlite3 module loads libsqlite3.so.0 at run time: the fixed one goes first in the search path, and the build stops if Python does not use it.
COPY --from=sqlite /opt/sqlite/lib/libsqlite3.so.0* /usr/local/lib/
RUN ldconfig
ENV LD_LIBRARY_PATH=/usr/local/lib
RUN python -c "import sqlite3, sys; v = sqlite3.sqlite_version_info; print('SQLite', sqlite3.sqlite_version); sys.exit(0 if v >= (3, 51, 3) else 1)"

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY bdnex ./bdnex
# OpenCV (the cover check, about 100 MB) is a normal dependency
ARG EXTRAS=api,comicvine,text-model
# A slow or flaky connection to PyPI must not sink the build: a long read timeout and more retries, and the downloaded wheels kept in BuildKit's own cache
# (outside the image, so it stays small): a build run again after a failure picks up where it stopped instead of downloading everything.
RUN --mount=type=cache,target=/root/.cache/pip PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=10 pip install ".[${EXTRAS}]" && rm -rf /src

# The container runs as the user and group the compose file gives (PUID / PGID), so the files it writes in
# your comics folder belong to you. Nothing of bdnex lives under the home folder: it only has to be writable.
# `docker build --build-arg GIT_COMMIT=$(git rev-parse --short HEAD) .` for an image of a checkout: the page then shows the commit. A release image is its version.
ARG GIT_COMMIT=""
ENV BDNEX_COMMIT=$GIT_COMMIT
ENV HOME=/tmp/home BDNEX_CONFIG=/config/bdnex.yaml PYTHONUNBUFFERED=1
RUN mkdir -p /tmp/home /config /data /covers /comics && chmod 1777 /tmp/home
COPY docker/bdnex.yaml /usr/share/bdnex-docker.yaml
COPY docker/entrypoint.sh /usr/local/bin/bdnex-entrypoint
RUN chmod +x /usr/local/bin/bdnex-entrypoint

EXPOSE 8765
VOLUME ["/comics", "/config", "/data", "/covers"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8765/healthz', timeout=4)"
ENTRYPOINT ["bdnex-entrypoint"]
CMD ["bdnex", "serve", "--host", "0.0.0.0", "--allow-changes", "-v"]
