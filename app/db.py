"""SQLite storage: users, items (videos/posts) and outputs (audio files made from them)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from typing import Any

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None
SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    color       TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT 'local',   -- local | sso
    prefs       TEXT NOT NULL DEFAULT '{}',      -- JSON: default conversion options
    created_at  REAL NOT NULL,
    last_seen   REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_name ON users(name COLLATE NOCASE);

-- One row per post/video. Holds the downloaded source audio.
CREATE TABLE IF NOT EXISTS items (
    id          TEXT PRIMARY KEY,
    url         TEXT NOT NULL,
    user_id     TEXT,
    status      TEXT NOT NULL,          -- queued | processing | done | error | expired
    stage       TEXT,
    progress    REAL DEFAULT 0,
    title       TEXT,
    uploader    TEXT,
    platform    TEXT,
    duration    REAL,
    thumbnail   TEXT,
    source_file TEXT,                   -- path relative to FILES_DIR
    source_codec TEXT,
    error       TEXT,
    pinned      INTEGER NOT NULL DEFAULT 0,
    batch_id    TEXT,
    created_at  REAL NOT NULL,
    finished_at REAL,                   -- source fetched
    touched_at  REAL                    -- last time a file was made; drives expiry
);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_user ON items(user_id);

-- One row per audio file produced from an item.
CREATE TABLE IF NOT EXISTS outputs (
    id          TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    user_id     TEXT,
    status      TEXT NOT NULL,          -- queued | processing | done | error | expired
    options     TEXT NOT NULL,          -- JSON, see formats.normalize
    progress    REAL DEFAULT 0,
    filename    TEXT,                   -- path relative to FILES_DIR
    filesize    INTEGER,
    error       TEXT,
    created_at  REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_outputs_item ON outputs(item_id);
CREATE INDEX IF NOT EXISTS idx_outputs_status ON outputs(status);
"""

ITEM_FIELDS = {
    "status", "stage", "progress", "title", "uploader", "platform", "duration", "thumbnail",
    "source_file", "source_codec", "error", "pinned", "finished_at", "touched_at", "user_id",
}
OUTPUT_FIELDS = {"status", "progress", "filename", "filesize", "error", "finished_at", "options"}
USER_FIELDS = {"name", "color", "prefs", "last_seen", "source"}

COLORS = ["#d97706", "#2563eb", "#16a34a", "#db2777", "#7c3aed", "#0891b2", "#dc2626", "#65a30d",
          "#ea580c", "#4f46e5"]


def init() -> None:
    global _conn
    config.ensure_dirs()
    _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, isolation_level=None)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA foreign_keys=ON")
    with _lock:
        version = _detect_version()
        if version == 1:
            _migrate_v1()
        _conn.executescript(SCHEMA)
        set_setting("schema_version", str(SCHEMA_VERSION))


def _q(sql: str, params: tuple | list = ()) -> list[sqlite3.Row]:
    assert _conn is not None, "db.init() not called"
    with _lock:
        return _conn.execute(sql, params).fetchall()


def _exec(sql: str, params: tuple | list = ()) -> int:
    assert _conn is not None
    with _lock:
        return _conn.execute(sql, params).rowcount


def new_id() -> str:
    return uuid.uuid4().hex[:12]


# ----------------------------------------------------------------- migration
def _detect_version() -> int:
    tables = {r[0] for r in _conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "items" not in tables:
        return SCHEMA_VERSION  # fresh database
    if "outputs" in tables:
        return SCHEMA_VERSION
    return 1


def _migrate_v1() -> None:
    """v1 had one file per item and no users. Keep every file; give them to a 'Household' profile."""
    import shutil
    c = _conn
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    shutil.copy2(config.DB_PATH, f"{config.DB_PATH}.bak-v1-{int(time.time())}")
    c.execute("DROP INDEX IF EXISTS idx_items_status")
    c.execute("DROP INDEX IF EXISTS idx_items_created")
    c.execute("ALTER TABLE items RENAME TO items_v1")
    c.executescript(SCHEMA)
    c.execute("BEGIN")
    try:
        rows = c.execute("SELECT * FROM items_v1").fetchall()
        owner = None
        if rows:
            owner = new_id()
            c.execute("INSERT INTO users (id, name, color, source, prefs, created_at) VALUES (?,?,?,?,?,?)",
                      (owner, "Household", COLORS[0], "local", "{}", time.time()))
        for r in rows:
            r = dict(r)
            status = r["status"]
            c.execute(
                "INSERT INTO items (id, url, user_id, status, title, uploader, platform, duration, thumbnail,"
                " error, pinned, batch_id, created_at, finished_at, touched_at, progress)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["id"], r["url"], owner, status, r["title"], r["uploader"], r["platform"], r["duration"],
                 r["thumbnail"], r["error"], r["pinned"], r["batch_id"], r["created_at"], r["finished_at"],
                 r["finished_at"], 1 if status == "done" else 0))
            opts = {"format": r["format"], "quality": r["quality"] or "", "sample_rate": "", "channels": "",
                    "bit_depth": "", "normalize": False, "trim_start": None, "trim_end": None}
            out_status = {"done": "done", "error": "error", "expired": "expired"}.get(status, "queued")
            c.execute(
                "INSERT INTO outputs (id, item_id, user_id, status, options, progress, filename, filesize,"
                " error, created_at, finished_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (new_id(), r["id"], owner, out_status, json.dumps(opts), 1 if status == "done" else 0,
                 f"{r['id']}/{r['filename']}" if r["filename"] else None, r["filesize"], None,
                 r["created_at"], r["finished_at"]))
        c.execute("DROP TABLE items_v1")
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise


# --------------------------------------------------------------------- users
def create_user(name: str, source: str = "local") -> dict:
    count = _q("SELECT COUNT(*) AS n FROM users")[0]["n"]
    uid = new_id()
    _exec("INSERT INTO users (id, name, color, source, prefs, created_at, last_seen) VALUES (?,?,?,?,?,?,?)",
          (uid, name, COLORS[count % len(COLORS)], source, "{}", time.time(), time.time()))
    return get_user(uid)


def get_user(uid: str | None) -> dict | None:
    if not uid:
        return None
    rows = _q("SELECT * FROM users WHERE id = ?", (uid,))
    return _user(rows[0]) if rows else None


def user_by_name(name: str) -> dict | None:
    rows = _q("SELECT * FROM users WHERE name = ? COLLATE NOCASE", (name,))
    return _user(rows[0]) if rows else None


def _user(row) -> dict:
    d = dict(row)
    d["prefs"] = json.loads(d.get("prefs") or "{}")
    return d


def all_users() -> list[dict]:
    rows = _q("""
        SELECT u.*,
          (SELECT COUNT(*) FROM items i WHERE i.user_id = u.id) AS item_count,
          (SELECT COUNT(*) FROM outputs o WHERE o.user_id = u.id AND o.status = 'done') AS file_count,
          (SELECT MAX(created_at) FROM outputs o WHERE o.user_id = u.id) AS last_active
        FROM users u ORDER BY COALESCE(last_active, u.created_at) DESC""")
    return [_user(r) for r in rows]


def update_user(uid: str, **fields: Any) -> None:
    _check(fields, USER_FIELDS)
    if "prefs" in fields and not isinstance(fields["prefs"], str):
        fields["prefs"] = json.dumps(fields["prefs"])
    _update("users", uid, fields)


def delete_user(uid: str) -> None:
    _exec("DELETE FROM users WHERE id = ?", (uid,))


# --------------------------------------------------------------------- items
def create_item(url: str, user_id: str | None, batch_id: str | None = None, **extra: Any) -> str:
    item_id = new_id()
    row = {"id": item_id, "url": url, "user_id": user_id, "status": "queued", "batch_id": batch_id,
           "created_at": time.time(), **extra}
    _insert("items", row)
    return item_id


def get_item(item_id: str) -> dict | None:
    rows = _q("SELECT * FROM items WHERE id = ?", (item_id,))
    return dict(rows[0]) if rows else None


def update_item(item_id: str, **fields: Any) -> None:
    _check(fields, ITEM_FIELDS)
    _update("items", item_id, fields)


def claim_item(item_id: str) -> bool:
    """queued -> processing, atomically. False if someone else got it first."""
    return _exec("UPDATE items SET status='processing', stage='Fetching', progress=0, error=NULL "
                 "WHERE id = ? AND status = 'queued'", (item_id,)) == 1


def items_by_status(*statuses: str) -> list[dict]:
    marks = ", ".join("?" for _ in statuses)
    return [dict(r) for r in _q(f"SELECT * FROM items WHERE status IN ({marks}) ORDER BY created_at", statuses)]


def all_items(limit: int = 2000) -> list[dict]:
    return [dict(r) for r in _q("SELECT * FROM items ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))]


def delete_item(item_id: str) -> None:
    _exec("DELETE FROM outputs WHERE item_id = ?", (item_id,))
    _exec("DELETE FROM items WHERE id = ?", (item_id,))


# ------------------------------------------------------------------- outputs
def create_output(item_id: str, user_id: str | None, options: dict, status: str = "queued") -> str:
    oid = new_id()
    _insert("outputs", {"id": oid, "item_id": item_id, "user_id": user_id, "status": status,
                        "options": json.dumps(options), "created_at": time.time()})
    return oid


def _output(row) -> dict:
    d = dict(row)
    d["options"] = json.loads(d["options"])
    return d


def get_output(oid: str) -> dict | None:
    rows = _q("SELECT * FROM outputs WHERE id = ?", (oid,))
    return _output(rows[0]) if rows else None


def outputs_for(item_id: str) -> list[dict]:
    return [_output(r) for r in _q("SELECT * FROM outputs WHERE item_id = ? ORDER BY created_at", (item_id,))]


def all_outputs() -> list[dict]:
    return [_output(r) for r in _q("SELECT * FROM outputs ORDER BY created_at")]


def outputs_by_status(*statuses: str) -> list[dict]:
    marks = ", ".join("?" for _ in statuses)
    return [_output(r) for r in _q(f"SELECT * FROM outputs WHERE status IN ({marks}) ORDER BY created_at",
                                   statuses)]


def update_output(oid: str, **fields: Any) -> None:
    _check(fields, OUTPUT_FIELDS)
    if "options" in fields and not isinstance(fields["options"], str):
        fields["options"] = json.dumps(fields["options"])
    _update("outputs", oid, fields)


def claim_output(oid: str) -> bool:
    return _exec("UPDATE outputs SET status='processing', progress=0, error=NULL "
                 "WHERE id = ? AND status = 'queued'", (oid,)) == 1


def delete_output(oid: str) -> None:
    _exec("DELETE FROM outputs WHERE id = ?", (oid,))


# ------------------------------------------------------------------ settings
def get_setting(key: str, default: str | None = None) -> str | None:
    rows = _q("SELECT value FROM settings WHERE key = ?", (key,))
    return rows[0]["value"] if rows else default


def set_setting(key: str, value: str) -> None:
    _exec("INSERT INTO settings (key, value) VALUES (?, ?) "
          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


# ------------------------------------------------------------------- helpers
def _check(fields: dict, allowed: set) -> None:
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"not updatable: {bad}")


def _update(table: str, row_id: str, fields: dict) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    _exec(f"UPDATE {table} SET {sets} WHERE id = ?", [*fields.values(), row_id])


def _insert(table: str, row: dict) -> None:
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    _exec(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(row.values()))
