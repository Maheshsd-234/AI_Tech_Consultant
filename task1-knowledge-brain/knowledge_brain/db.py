"""One SQLite connection shared by the manifest and the article store.

SQLite keeps the project one-command-runnable (no database server) while still giving real
transactions, which is what makes ingestion resumable and idempotent.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path


def open_db(path: str | Path = ":memory:") -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)  # autocommit; we use explicit BEGIN
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")  # readers do not block the crawler's writes
    return conn
