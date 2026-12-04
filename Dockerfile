FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MANHUASCRAPER_DATA=/config \
    MANHUASCRAPER_LIBRARY=/library \
    MANHUASCRAPER_PORT=8787

WORKDIR /app
COPY pyproject.toml README.md ./
COPY manhuascraper ./manhuascraper
RUN pip install . && mkdir -p /config /library

VOLUME ["/config", "/library"]
EXPOSE 8787
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"MANHUASCRAPER_PORT\"]}/api/status')"
CMD ["manhuascraper", "serve"]
