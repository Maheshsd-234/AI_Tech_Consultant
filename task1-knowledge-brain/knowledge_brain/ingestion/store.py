"""Persistent store of parsed articles (the normalized collection that can be inspected without HTML)."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone

from .models import ParsedArticle

_SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    article_id   TEXT PRIMARY KEY,
    url          TEXT NOT NULL,
    title        TEXT NOT NULL,
    category     TEXT,
    folder       TEXT,
    lastmod      TEXT,
    content_hash TEXT NOT NULL,
    body_json    TEXT NOT NULL,
    active       INTEGER NOT NULL DEFAULT 1,
    ingested_at  TEXT NOT NULL
);
"""


class ArticleStore:
    def __init__(self, conn: sqlite3.Connection):
        self._db = conn
        self._db.executescript(_SCHEMA)

    def get_hash(self, article_id: str) -> str | None:
        row = self._db.execute(
            "SELECT content_hash FROM articles WHERE article_id=? AND active=1", (article_id,)
        ).fetchone()
        return row["content_hash"] if row else None

    def upsert(self, article: ParsedArticle) -> bool:
        """Insert or update. Returns False (and writes nothing) when the content is identical, which is
        what makes re-processing an unchanged article idempotent."""
        if self.get_hash(article.article_id) == article.content_hash:
            return False
        self._db.execute(
            "INSERT INTO articles(article_id,url,title,category,folder,lastmod,content_hash,body_json,active,ingested_at)"
            " VALUES (?,?,?,?,?,?,?,?,1,?)"
            " ON CONFLICT(article_id) DO UPDATE SET url=excluded.url, title=excluded.title,"
            " category=excluded.category, folder=excluded.folder, lastmod=excluded.lastmod,"
            " content_hash=excluded.content_hash, body_json=excluded.body_json, active=1,"
            " ingested_at=excluded.ingested_at",
            (
                article.article_id, article.url, article.title, article.category, article.folder,
                article.lastmod, article.content_hash,
                json.dumps(asdict(article), ensure_ascii=False),
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        return True

    def deactivate(self, article_id: str) -> None:
        self._db.execute("UPDATE articles SET active=0 WHERE article_id=?", (article_id,))

    def count_active(self) -> int:
        return self._db.execute("SELECT COUNT(*) AS n FROM articles WHERE active=1").fetchone()["n"]
