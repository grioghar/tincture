#!/usr/bin/env bash
# Install or upgrade Tincture inside a Debian 12 LXC container (or any Debian 12 host).
# Run as root:  bash install.sh
# Re-running it upgrades the app in place and keeps your data and settings.
set -euo pipefail
# Don't inherit a locale the container lacks (e.g. forwarded over SSH).
export LC_ALL=C.UTF-8 LANG=C.UTF-8 LANGUAGE=

REPO_URL="${TINCTURE_REPO:-https://github.com/grioghar/tincture.git}"
BRANCH="${TINCTURE_BRANCH:-main}"
APP_DIR=/opt/tincture
DATA_DIR=/var/lib/tincture
ENV_FILE=/etc/tincture/tincture.env

[ "$(id -u)" -eq 0 ] || { echo "Run as root." >&2; exit 1; }

echo "==> Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3 python3-venv python3-pip ffmpeg git curl unzip ca-certificates >/dev/null

if ! command -v deno >/dev/null 2>&1; then
  echo "==> Installing Deno (JavaScript runtime used by yt-dlp for some sites)"
  case "$(uname -m)" in
    x86_64) DENO_ARCH=x86_64-unknown-linux-gnu ;;
    aarch64) DENO_ARCH=aarch64-unknown-linux-gnu ;;
    *) DENO_ARCH="" ;;
  esac
  if [ -n "$DENO_ARCH" ]; then
    tmp=$(mktemp -d)
    curl -fsSL -o "$tmp/deno.zip" "https://github.com/denoland/deno/releases/latest/download/deno-${DENO_ARCH}.zip"
    unzip -q -o "$tmp/deno.zip" -d /usr/local/bin
    chmod 755 /usr/local/bin/deno
    rm -rf "$tmp"
  else
    echo "    (unsupported architecture $(uname -m); skipping — most sites work without it)"
  fi
fi

echo "==> Creating service user and folders"
id tincture >/dev/null 2>&1 || useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin tincture
install -d -o tincture -g tincture -m 750 "$DATA_DIR"
install -d -m 755 /etc/tincture

echo "==> Fetching Tincture ($BRANCH)"
if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" fetch --quiet origin "$BRANCH"
  git -C "$APP_DIR" reset --quiet --hard "origin/$BRANCH"
else
  rm -rf "$APP_DIR"
  git clone --quiet --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
fi

echo "==> Installing Python dependencies"
[ -d "$APP_DIR/.venv" ] || python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$APP_DIR/.venv/bin/pip" install --quiet --upgrade -r "$APP_DIR/requirements.txt"
chown -R tincture:tincture "$APP_DIR/.venv"

if [ ! -f "$ENV_FILE" ]; then
  echo "==> Writing default config to $ENV_FILE"
  sed -e "s|^TINCTURE_YTDLP_AUTO_UPDATE=.*|# (LXC: yt-dlp is updated daily by tincture-update.timer)|" \
      "$APP_DIR/.env.example" > "$ENV_FILE"
  echo "TINCTURE_DATA_DIR=$DATA_DIR" >> "$ENV_FILE"
  chmod 640 "$ENV_FILE"
  chown root:tincture "$ENV_FILE"
fi

echo "==> Installing systemd units"
install -m 644 "$APP_DIR/deploy/lxc/tincture.service" /etc/systemd/system/tincture.service
install -m 644 "$APP_DIR/deploy/lxc/tincture-update.service" /etc/systemd/system/tincture-update.service
install -m 644 "$APP_DIR/deploy/lxc/tincture-update.timer" /etc/systemd/system/tincture-update.timer
systemctl daemon-reload
systemctl enable --quiet --now tincture-update.timer
systemctl enable --quiet tincture.service
systemctl restart tincture.service

port=$(grep -E '^TINCTURE_PORT=' "$ENV_FILE" | cut -d= -f2); port=${port:-8080}
ok=""
for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:${port}/healthz" >/dev/null 2>&1 && { ok=1; break; }
  sleep 2
done
if [ -n "$ok" ]; then
  ip=$(hostname -I | awk '{print $1}')
  echo
  echo "Tincture is running: http://${ip}:${port}"
  echo "Config: $ENV_FILE   Data: $DATA_DIR   Logs: journalctl -u tincture -f"
else
  echo "Tincture did not answer on port ${port}. Check: journalctl -u tincture -n 50" >&2
  exit 1
fi
