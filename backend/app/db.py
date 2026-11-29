"""SQLite storage. The chain is the source of truth; this database is an
index of decoded events plus off-chain app data (provider profiles,
issued interaction tokens, epochs, issued credentials)."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS events (
    block INTEGER NOT NULL,
    log_index INTEGER NOT NULL,
    tx TEXT NOT NULL,
    contract TEXT NOT NULL,
    name TEXT NOT NULL,
    args TEXT NOT NULL,
    block_ts INTEGER NOT NULL,
    PRIMARY KEY (block, log_index)
);
CREATE INDEX IF NOT EXISTS events_name ON events(name);
CREATE TABLE IF NOT EXISTS providers (
    address TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    context TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS interactions (
    token_id TEXT PRIMARY KEY,
    rater TEXT NOT NULL,
    subject TEXT NOT NULL,
    context TEXT NOT NULL,
    signature TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS epochs (
    epoch INTEGER PRIMARY KEY,
    root TEXT NOT NULL,
    last_block INTEGER NOT NULL,
    computed_at INTEGER NOT NULL,
    tx TEXT,
    snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS credentials (
    id TEXT PRIMARY KEY,
    subject TEXT NOT NULL,
    context TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS confirmed_accounts (
    address TEXT PRIMARY KEY,
    note TEXT,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS used_nonces (sig TEXT PRIMARY KEY, created_at INTEGER NOT NULL);
"""


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, tuple(params))
            self.conn.commit()
            return cur

    def executemany(self, sql: str, rows) -> None:
        with self.lock:
            self.conn.executemany(sql, rows)
            self.conn.commit()

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> Optional[dict]:
        with self.lock:
            r = self.conn.execute(sql, tuple(params)).fetchone()
            return dict(r) if r else None

    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        r = self.one("SELECT value FROM meta WHERE key = ?", (key,))
        return r["value"] if r else default

    def set_meta(self, key: str, value: Any) -> None:
        self.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, str(value)))

    def events(self, names: Optional[list[str]] = None, max_block: Optional[int] = None) -> list[dict]:
        sql = "SELECT * FROM events"
        cond, params = [], []
        if names:
            cond.append(f"name IN ({','.join('?' * len(names))})")
            params += names
        if max_block is not None:
            cond.append("block <= ?")
            params.append(max_block)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY block, log_index"
        rows = self.all(sql, params)
        for r in rows:
            r["args"] = json.loads(r["args"])
        return rows

    def reset_chain_data(self) -> None:
        """Called when a fresh deployment is detected (e.g. local chain restarted)."""
        with self.lock:
            for t in ("events", "interactions", "epochs", "credentials", "confirmed_accounts", "used_nonces"):
                self.conn.execute(f"DELETE FROM {t}")
            self.conn.execute("DELETE FROM meta")
            self.conn.commit()
