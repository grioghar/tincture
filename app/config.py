"""Runtime configuration, read from environment variables."""
from __future__ import annotations

import os
import secrets
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


DATA_DIR = Path(os.getenv("TINCTURE_DATA_DIR", "./data")).resolve()
FILES_DIR = DATA_DIR / "files"
DB_PATH = DATA_DIR / "tincture.db"
COOKIES_PATH = DATA_DIR / "cookies.txt"

# Initial default only; once changed in the UI the stored setting wins.
RETENTION_HOURS = _int("TINCTURE_RETENTION_HOURS", 24)
# How long expired/failed entries stay visible in the history list.
HISTORY_DAYS = _int("TINCTURE_HISTORY_DAYS", 30)
CONCURRENCY = max(1, _int("TINCTURE_CONCURRENCY", 2))
MAX_BATCH = max(1, _int("TINCTURE_MAX_BATCH", 500))
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # link lists, not media

APP_PASSWORD = os.getenv("TINCTURE_PASSWORD", "")
# Request header carrying a username set by an authenticating reverse proxy
# (e.g. X-Auth-User, Remote-User). When present, that profile is used automatically.
# Set to an empty string to ignore such headers.
USER_HEADER = os.getenv("TINCTURE_USER_HEADER", "X-Auth-User")
DEFAULT_FORMAT = os.getenv("TINCTURE_DEFAULT_FORMAT", "mp3")
DEFAULT_QUALITY = os.getenv("TINCTURE_DEFAULT_QUALITY", "")


def ensure_dirs() -> None:
    FILES_DIR.mkdir(parents=True, exist_ok=True)


def secret_key() -> bytes:
    """Signing key for session cookies; generated once and kept in the data dir."""
    env = os.getenv("TINCTURE_SECRET_KEY")
    if env:
        return env.encode()
    path = DATA_DIR / ".secret_key"
    if not path.exists():
        ensure_dirs()
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip().encode()
