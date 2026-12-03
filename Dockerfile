# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH=/opt/venv/bin:$PATH \
    TINCTURE_DATA_DIR=/data \
    TINCTURE_PORT=8080

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates tini \
 && rm -rf /var/lib/apt/lists/*

# yt-dlp needs a JavaScript runtime for some sites (notably YouTube).
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

RUN useradd --system --uid 1000 --home-dir /app --shell /usr/sbin/nologin tincture \
 && python -m venv /opt/venv \
 && mkdir -p /data \
 && chown -R tincture:tincture /opt/venv /data

WORKDIR /app
COPY --chown=tincture:tincture requirements.txt .
USER tincture
RUN pip install -r requirements.txt
COPY --chown=tincture:tincture app ./app
COPY --chown=tincture:tincture docker/entrypoint.sh /entrypoint.sh

VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"TINCTURE_PORT\"]}/healthz', timeout=4)"

ENTRYPOINT ["tini", "--", "/entrypoint.sh"]
