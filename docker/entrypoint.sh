#!/bin/sh
set -e

# Sites change often and yt-dlp keeps up; refresh it on every container start
# unless TINCTURE_YTDLP_AUTO_UPDATE=false.
if [ "${TINCTURE_YTDLP_AUTO_UPDATE:-true}" != "false" ]; then
  echo "Updating yt-dlp…"
  pip install --quiet --upgrade "yt-dlp[default,curl-cffi]" || echo "yt-dlp update failed; continuing with the installed version"
fi

exec uvicorn app.main:app \
  --host "${TINCTURE_HOST:-0.0.0.0}" \
  --port "${TINCTURE_PORT:-8080}" \
  --proxy-headers --forwarded-allow-ips="${TINCTURE_TRUSTED_PROXIES:-*}" \
  --no-server-header
