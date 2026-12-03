"""Tiny SQLite layer. One connection, guarded by a lock (the app is low traffic)."""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from typing import Any

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          TEXT PRIMARY KEY,
    url         TEXT NOT NULL,
    status      TEXT NOT NULL,          -- queued | processing | done | error | expired
    stage       TEXT,                   -- human-readable step while processing
    progress    REAL DEFAULT 0,
    title       TEXT,
    uploader    TEXT,
    platform    TEXT,
    duration    REAL,
    thumbnail   TEXT,
    format      TEXT NOT NULL,
    quality     TEXT NOT NULL DEFAULT '',
    filename    TEXT,
    filesize    INTEGER,
    error       TEXT,
    pinned      INTEGER NOT NULL DEFAULT 0,
    batch_id    TEXT,
    created_at  REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_created ON items(created_at);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

UPDATABLE = {
    "status", "stage", "progress", "title", "uploader", "platform", "duration", "thumbnail",
    "filename", "filesize", "error", "pinned", "finished_at", "format", "quality",
}


def init() -> None:
    global _conn
    config.ensure_dirs()
    _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, isolation_level=None)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.executescript(SCHEMA)


def _q(sql: str, params: tuple | list = ()) -> list[sqlite3.Row]:
    assert _conn is not None, "db.init() not called"
    with _lock:
        return _conn.execute(sql, params).fetchall()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def create_item(url: str, fmt: str, quality: str, batch_id: str | None = None, **extra: Any) -> str:
    item_id = new_id()
    row = {
        "id": item_id, "url": url, "status": "queued", "format": fmt, "quality": quality,
        "batch_id": batch_id, "created_at": time.time(), **extra,
    }
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    _q(f"INSERT INTO items ({cols}) VALUES ({marks})", list(row.values()))
    return item_id


def update(item_id: str, **fields: Any) -> None:
    bad = set(fields) - UPDATABLE
    if bad:
        raise ValueError(f"not updatable: {bad}")
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    _q(f"UPDATE items SET {sets} WHERE id = ?", [*fields.values(), item_id])


def get(item_id: str) -> dict | None:
    rows = _q("SELECT * FROM items WHERE id = ?", (item_id,))
    return dict(rows[0]) if rows else None


def all_items() -> list[dict]:
    return [dict(r) for r in _q("SELECT * FROM items ORDER BY created_at DESC, rowid DESC")]


def by_status(*statuses: str) -> list[dict]:
    marks = ", ".join("?" for _ in statuses)
    return [dict(r) for r in _q(f"SELECT * FROM items WHERE status IN ({marks}) ORDER BY created_at", statuses)]


def delete(item_id: str) -> None:
    _q("DELETE FROM items WHERE id = ?", (item_id,))


def get_setting(key: str, default: str | None = None) -> str | None:
    rows = _q("SELECT value FROM settings WHERE key = ?", (key,))
    return rows[0]["value"] if rows else default


def set_setting(key: str, value: str) -> None:
    _q("INSERT INTO settings (key, value) VALUES (?, ?) "
       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
