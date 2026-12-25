FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/Xpoteka/ManhuaScraper" \
      org.opencontainers.image.description="Sonarr-like indexer and downloader for manhua"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MALLOC_ARENA_MAX=2 \
    MALLOC_MMAP_THRESHOLD_=131072 \
    MALLOC_TRIM_THRESHOLD_=131072 \
    MANHUASCRAPER_DATA=/config \
    MANHUASCRAPER_LIBRARY=/library \
    MANHUASCRAPER_PORT=8787 \
    HOME=/tmp

WORKDIR /app
COPY pyproject.toml README.md ./
COPY manhuascraper ./manhuascraper
# Runs as any user (TrueNAS apps use 568:568); the folders are writable for all
# when no volume is mounted.
RUN pip install . && mkdir -p /config /library && chmod 777 /config /library

VOLUME ["/config", "/library"]
EXPOSE 8787
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"MANHUASCRAPER_PORT\"]}/api/health')"
CMD ["manhuascraper", "serve"]
