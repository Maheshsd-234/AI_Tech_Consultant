"""The ingestion manifest: a durable to-do list and checkpoint for the crawler.

One row per article URL. The manifest answers three questions after any crash or restart:
  * what is new / changed / unchanged / removed compared with the last sitemap?   -> ``sync``
  * which pages still have to be fetched?                                         -> ``claim_batch``
  * what happened to each page (attempts, error, content hash)?                   -> columns below

Status life cycle:
    pending -> in_progress -> done
                           -> failed   (retried on later runs until max_attempts)
                           -> removed  (404/410, or no longer in the sitemap)
A crash leaves rows in ``in_progress``; ``recover_interrupted`` puts them back to ``pending``.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Collection, Iterable

from .sitemap import PageKind, SitemapEntry


class PageStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    REMOVED = "removed"


class SuspiciousSitemapError(RuntimeError):
    """The new sitemap would remove an implausibly large share of known pages (likely a broken fetch)."""


@dataclass
class PageRecord:
    url: str
    article_id: str | None
    lastmod: str | None
    content_hash: str | None
    status: PageStatus
    attempts: int
    last_error: str | None


@dataclass
class SyncReport:
    new: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    revived: list[str] = field(default_factory=list)   # previously removed, back in the sitemap

    def summary(self) -> dict[str, int]:
        return {k: len(getattr(self, k)) for k in ("new", "changed", "unchanged", "removed", "revived")}


_SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    url          TEXT PRIMARY KEY,
    article_id   TEXT,
    lastmod      TEXT,
    content_hash TEXT,
    status       TEXT NOT NULL CHECK (status IN ('pending','in_progress','done','failed','removed')),
    attempts     INTEGER NOT NULL DEFAULT 0,
    last_error   TEXT,
    first_seen   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pages_status ON pages(status);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _record(row: sqlite3.Row) -> PageRecord:
    return PageRecord(
        url=row["url"], article_id=row["article_id"], lastmod=row["lastmod"],
        content_hash=row["content_hash"], status=PageStatus(row["status"]),
        attempts=row["attempts"], last_error=row["last_error"],
    )


class Manifest:
    def __init__(self, conn: sqlite3.Connection, max_removal_fraction: float = 0.3):
        self._db = conn
        self._max_removal_fraction = max_removal_fraction
        self._db.executescript(_SCHEMA)

    # -- sitemap comparison -------------------------------------------------------------------
    def sync(self, entries: Iterable[SitemapEntry], *, force: bool = False) -> SyncReport:
        """Compare the sitemap with the manifest and update it. Only ARTICLE entries are tracked
        (category/folder pages are navigation; the breadcrumb on each article carries that info).

        ``lastmod`` is the first, cheap change signal. It is not trusted blindly: after a re-fetch the
        crawler also compares a content hash, so a bumped lastmod with identical content costs one
        request but never creates duplicate chunks.
        """
        articles = {e.url: e for e in entries if e.kind is PageKind.ARTICLE}
        report = SyncReport()
        existing = {r["url"]: r for r in self._db.execute("SELECT * FROM pages")}
        active = [u for u, r in existing.items() if r["status"] != PageStatus.REMOVED.value]
        vanished = [u for u in active if u not in articles]

        # Safety valve: a truncated or broken sitemap must not wipe the knowledge base.
        if not force and len(active) >= 10 and len(vanished) > self._max_removal_fraction * len(active):
            raise SuspiciousSitemapError(
                f"Refusing to remove {len(vanished)} of {len(active)} pages in one sync; "
                "inspect the sitemap or re-run with force=True."
            )

        now = _now()
        self._db.execute("BEGIN")
        try:
            for url, entry in articles.items():
                row = existing.get(url)
                if row is None:
                    self._db.execute(
                        "INSERT INTO pages(url, article_id, lastmod, status, attempts, first_seen, updated_at)"
                        " VALUES (?,?,?,?,0,?,?)",
                        (url, entry.item_id, entry.lastmod, PageStatus.PENDING.value, now, now),
                    )
                    report.new.append(url)
                elif row["status"] == PageStatus.REMOVED.value:
                    self._reset(url, entry, now)
                    report.revived.append(url)
                elif row["lastmod"] != entry.lastmod:
                    self._reset(url, entry, now)
                    report.changed.append(url)
                else:
                    report.unchanged.append(url)   # includes pending/failed rows: they stay queued
            for url in vanished:
                self._db.execute(
                    "UPDATE pages SET status=?, updated_at=? WHERE url=?",
                    (PageStatus.REMOVED.value, now, url),
                )
                report.removed.append(url)
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return report

    def _reset(self, url: str, entry: SitemapEntry, now: str) -> None:
        self._db.execute(
            "UPDATE pages SET lastmod=?, status=?, attempts=0, last_error=NULL, updated_at=? WHERE url=?",
            (entry.lastmod, PageStatus.PENDING.value, now, url),
        )

    # -- work queue ---------------------------------------------------------------------------
    def recover_interrupted(self) -> int:
        """After a crash, rows stuck in_progress go back to pending so the job resumes, not restarts."""
        cur = self._db.execute(
            "UPDATE pages SET status=?, updated_at=? WHERE status=?",
            (PageStatus.PENDING.value, _now(), PageStatus.IN_PROGRESS.value),
        )
        return cur.rowcount

    def claim_batch(self, limit: int, max_attempts: int, exclude: Collection[str] = ()) -> list[PageRecord]:
        """Take up to ``limit`` pages to work on (pending first, then retryable failures).
        ``exclude`` lets one crawl run skip pages it already tried, so a failing page is retried on a
        *later* run rather than hammered immediately."""
        rows = self._db.execute(
            "SELECT * FROM pages WHERE status=? OR (status=? AND attempts < ?)"
            " ORDER BY (status = 'pending') DESC, attempts ASC, url LIMIT ?",
            (PageStatus.PENDING.value, PageStatus.FAILED.value, max_attempts, limit + len(exclude)),
        ).fetchall()
        rows = [r for r in rows if r["url"] not in exclude][:limit]
        now = _now()
        self._db.execute("BEGIN")
        for r in rows:
            self._db.execute(
                "UPDATE pages SET status=?, attempts=attempts+1, updated_at=? WHERE url=?",
                (PageStatus.IN_PROGRESS.value, now, r["url"]),
            )
        self._db.execute("COMMIT")
        claimed = [_record(r) for r in rows]
        for rec in claimed:
            rec.attempts += 1
            rec.status = PageStatus.IN_PROGRESS
        return claimed

    def mark_done(self, url: str, content_hash: str) -> None:
        self._db.execute(
            "UPDATE pages SET status=?, content_hash=?, last_error=NULL, updated_at=? WHERE url=?",
            (PageStatus.DONE.value, content_hash, _now(), url),
        )

    def mark_failed(self, url: str, error: str, *, permanent: bool = False, max_attempts: int = 3) -> None:
        """Record a failure. ``permanent`` parks the page immediately (no more automatic retries)."""
        attempts_sql = "attempts" if not permanent else str(max(max_attempts, 1))
        self._db.execute(
            f"UPDATE pages SET status=?, last_error=?, attempts={attempts_sql}, updated_at=? WHERE url=?",
            (PageStatus.FAILED.value, error[:500], _now(), url),
        )

    def mark_gone(self, url: str, reason: str) -> None:
        """The page returned 404/410: deactivate it so it can never appear in answers."""
        self._db.execute(
            "UPDATE pages SET status=?, last_error=?, updated_at=? WHERE url=?",
            (PageStatus.REMOVED.value, reason[:500], _now(), url),
        )

    def reset_failed(self) -> int:
        cur = self._db.execute(
            "UPDATE pages SET status=?, attempts=0, updated_at=? WHERE status=?",
            (PageStatus.PENDING.value, _now(), PageStatus.FAILED.value),
        )
        return cur.rowcount

    # -- inspection ---------------------------------------------------------------------------
    def get(self, url: str) -> PageRecord | None:
        row = self._db.execute("SELECT * FROM pages WHERE url=?", (url,)).fetchone()
        return _record(row) if row else None

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in PageStatus}
        for row in self._db.execute("SELECT status, COUNT(*) AS n FROM pages GROUP BY status"):
            out[row["status"]] = row["n"]
        return out
