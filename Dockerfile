# bdnex with its web page: `docker compose up`. See docs/guides/docker.md.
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

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY bdnex ./bdnex
# OpenCV (the cover check, about 100 MB) is a normal dependency
ARG EXTRAS=api,comicvine,text-model
RUN pip install --no-cache-dir ".[${EXTRAS}]" && rm -rf /src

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
