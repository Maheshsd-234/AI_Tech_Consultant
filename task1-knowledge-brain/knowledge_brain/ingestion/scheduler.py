"""Incremental daily ingestion cycle + run history + periodic scheduler."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

import httpx

from ..config import Settings
from ..llm import LLMClient
from ..multimodal.vision import VisionStore
from ..retrieval.index import KnowledgeIndex
from .crawler import CrawlJob, PoliteFetcher, ProcessResult
from .manifest import Manifest, PageRecord, PageStatus
from .parser import parse_article
from .sitemap import parse_sitemap
from .store import ArticleStore

_RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id       TEXT PRIMARY KEY,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    status       TEXT NOT NULL,
    added        INTEGER NOT NULL DEFAULT 0,
    updated      INTEGER NOT NULL DEFAULT 0,
    unchanged    INTEGER NOT NULL DEFAULT 0,
    removed      INTEGER NOT NULL DEFAULT 0,
    failed       INTEGER NOT NULL DEFAULT 0,
    chunks_indexed INTEGER NOT NULL DEFAULT 0,
    error_detail TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class IngestionRunReport:
    run_id: str
    started_at: str
    finished_at: str
    status: str
    added: int
    updated: int
    unchanged: int
    removed: int
    failed: int
    chunks_indexed: int
    error_detail: str | None = None


class IngestionRunStore:
    def __init__(self, conn: sqlite3.Connection):
        self._db = conn
        self._db.executescript(_RUNS_SCHEMA)

    def start_run(self) -> str:
        run_id = f"RUN-{uuid.uuid4().hex[:8].upper()}"
        self._db.execute(
            "INSERT INTO ingestion_runs(run_id, started_at, status) VALUES (?, ?, 'running')",
            (run_id, _now()),
        )
        return run_id

    def finish_run(self, report: IngestionRunReport) -> None:
        self._db.execute(
            "UPDATE ingestion_runs SET finished_at=?, status=?, added=?, updated=?, unchanged=?,"
            " removed=?, failed=?, chunks_indexed=?, error_detail=? WHERE run_id=?",
            (
                report.finished_at,
                report.status,
                report.added,
                report.updated,
                report.unchanged,
                report.removed,
                report.failed,
                report.chunks_indexed,
                report.error_detail,
                report.run_id,
            ),
        )

    def latest(self, limit: int = 10) -> list[dict]:
        rows = self._db.execute(
            "SELECT * FROM ingestion_runs ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


async def run_ingestion_cycle(
    conn: sqlite3.Connection,
    settings: Settings,
    index: KnowledgeIndex,
    vision_store: VisionStore,
    llm: LLMClient,
    *,
    limit: int | None = None,
    force_sync: bool = False,
    describe_images: bool = True,
    http_client: httpx.AsyncClient | None = None,
) -> IngestionRunReport:
    """Run one complete incremental ingestion cycle:
    1) Fetch + parse sitemap -> manifest diff
    2) Deactivate removed articles + chunks + images
    3) Crawl pending/changed pages politely -> parse -> describe images -> chunk + embed + index
    4) Record report
    """
    run_store = IngestionRunStore(conn)
    run_id = run_store.start_run()
    started_at = _now()

    manifest = Manifest(conn)
    article_store = ArticleStore(conn)
    own_client = http_client is None
    client = http_client or httpx.AsyncClient(headers={"User-Agent": settings.crawl.user_agent})
    chunks_indexed = 0

    try:
        fetcher = PoliteFetcher(client, settings.crawl)
        out = await fetcher.fetch(settings.sitemap_url)
        if out.status != "ok" or not out.text:
            raise RuntimeError(f"Sitemap fetch failed: {out.status} {out.error}")
        parsed = parse_sitemap(out.text, set(settings.allowed_hosts))
        for child in parsed.child_sitemaps:
            sub = await fetcher.fetch(child)
            if sub.status == "ok" and sub.text:
                more = parse_sitemap(sub.text, set(settings.allowed_hosts))
                parsed.entries.extend(more.entries)

        sync_report = manifest.sync(parsed.entries, force=force_sync)

        for removed_url in sync_report.removed:
            rec = manifest.get(removed_url)
            if rec and rec.article_id:
                article_store.deactivate(rec.article_id)
                index.deactivate_article(rec.article_id)
                vision_store.deactivate_article_images(rec.article_id)

        async def process_page(record: PageRecord, html: str) -> ProcessResult:
            nonlocal chunks_indexed
            article = parse_article(html, record.url, lastmod=record.lastmod)
            changed = article_store.upsert(article)
            if changed or index_missing(conn, article.article_id):
                descriptions = (
                    await vision_store.process_article_images(
                        article,
                        llm,
                        http_client=client,
                        user_agent=settings.crawl.user_agent,
                    )
                    if describe_images
                    else vision_store.get_descriptions_for_article(article.article_id)
                )
                chunks = await index.index_article(article, descriptions=descriptions)
                chunks_indexed += len(chunks)
            return ProcessResult(content_hash=article.content_hash, changed=changed)

        crawl_stats = await CrawlJob(manifest, fetcher, process_page, settings.crawl).run(limit=limit)

        gone_rows = conn.execute(
            "SELECT article_id FROM pages WHERE status=? AND article_id IS NOT NULL",
            (PageStatus.REMOVED.value,),
        ).fetchall()
        for r in gone_rows:
            article_store.deactivate(r["article_id"])
            index.deactivate_article(r["article_id"])
            vision_store.deactivate_article_images(r["article_id"])

        report = IngestionRunReport(
            run_id=run_id,
            started_at=started_at,
            finished_at=_now(),
            status="completed",
            added=len(sync_report.new) + len(sync_report.revived),
            updated=len(sync_report.changed),
            unchanged=len(sync_report.unchanged),
            removed=len(sync_report.removed) + crawl_stats.gone,
            failed=crawl_stats.failed + crawl_stats.blocked,
            chunks_indexed=chunks_indexed,
        )
        run_store.finish_run(report)
        return report
    except Exception as exc:
        report = IngestionRunReport(
            run_id=run_id,
            started_at=started_at,
            finished_at=_now(),
            status="failed",
            added=0,
            updated=0,
            unchanged=0,
            removed=0,
            failed=1,
            chunks_indexed=chunks_indexed,
            error_detail=f"{type(exc).__name__}: {exc}",
        )
        run_store.finish_run(report)
        return report
    finally:
        if own_client:
            await client.aclose()


def index_missing(conn: sqlite3.Connection, article_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM chunks WHERE article_id=? AND active=1 LIMIT 1", (article_id,)).fetchone()
    return row is None


async def reindex_all_stored_articles(
    conn: sqlite3.Connection,
    index: KnowledgeIndex,
    vision_store: VisionStore,
    llm: LLMClient | None = None,
    *,
    describe_images: bool = False,
) -> int:
    """Re-chunk and re-index all active stored articles (e.g., after chunking or embedding changes)."""
    from .models import Block, ImageRef, ParsedArticle, Section

    rows = conn.execute("SELECT body_json FROM articles WHERE active=1").fetchall()
    total_chunks = 0
    for row in rows:
        raw = json.loads(row["body_json"])
        sections = []
        for s in raw.get("sections", []):
            blocks = []
            for b in s.get("blocks", []):
                im_raw = b.get("image")
                img = ImageRef(**im_raw) if im_raw else None
                blocks.append(Block(kind=b["kind"], text=b.get("text", ""), image=img, header=b.get("header")))
            sections.append(Section(heading=s.get("heading"), level=s.get("level", 2), blocks=blocks))
        article = ParsedArticle(
            article_id=raw["article_id"],
            url=raw["url"],
            title=raw["title"],
            category=raw.get("category"),
            category_id=raw.get("category_id"),
            folder=raw.get("folder"),
            folder_id=raw.get("folder_id"),
            keywords=raw.get("keywords", []),
            lastmod=raw.get("lastmod"),
            sections=sections,
            content_hash=raw.get("content_hash", ""),
            warnings=raw.get("warnings", []),
        )
        if describe_images and llm is not None:
            descriptions = await vision_store.process_article_images(article, llm)
        else:
            descriptions = vision_store.get_descriptions_for_article(article.article_id)
        chunks = await index.index_article(article, descriptions=descriptions)
        total_chunks += len(chunks)
    return total_chunks


async def daily_scheduler_loop(
    stop_event: asyncio.Event,
    interval_hours: float,
    runner_coro_factory,
) -> None:
    """Background loop for daily incremental sitemap checks."""
    delay_s = max(60.0, interval_hours * 3600.0)
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay_s)
            break
        except asyncio.TimeoutError:
            await runner_coro_factory()
