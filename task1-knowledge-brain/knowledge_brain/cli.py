"""Command line for the Knowledge Brain (ingestion, indexing, Q&A, and API server).

    python -m knowledge_brain.cli sync               # read the sitemap, update the manifest, print what changed
    python -m knowledge_brain.cli crawl --limit 15   # fetch + parse + store pending pages (start small!)
    python -m knowledge_brain.cli ingest --limit 20  # sync + crawl + vision + embed/index in one command
    python -m knowledge_brain.cli reindex            # re-chunk & re-embed all stored articles
    python -m knowledge_brain.cli ask "How do I..."  # query the RAG pipeline from CLI
    python -m knowledge_brain.cli serve              # run the FastAPI HTTP service (port 8001)
    python -m knowledge_brain.cli status             # progress counts
    python -m knowledge_brain.cli retry-failed       # give parked pages another chance
    python -m knowledge_brain.cli inspect URL        # fetch ONE page, show what the parser extracts

Ctrl+C is safe: finished pages are already checkpointed, and interrupted ones are re-queued next run.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

import httpx
import uvicorn

from .config import Settings
from .db import open_db
from .ingestion.crawler import CrawlJob, PoliteFetcher
from .ingestion.manifest import Manifest
from .ingestion.parser import parse_article
from .ingestion.pipeline import make_processor
from .ingestion.scheduler import reindex_all_stored_articles, run_ingestion_cycle
from .ingestion.sitemap import parse_sitemap
from .ingestion.store import ArticleStore
from .llm import LLMClient
from .multimodal.vision import VisionStore
from .retrieval.embeddings import MultiEmbedder
from .retrieval.index import KnowledgeIndex
from .retrieval.rag import RAGEngine


def _client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(headers={"User-Agent": settings.crawl.user_agent})


async def cmd_sync(settings: Settings, force: bool) -> None:
    conn = open_db(settings.db_path)
    manifest = Manifest(conn)
    async with _client(settings) as client:
        fetcher = PoliteFetcher(client, settings.crawl)
        out = await fetcher.fetch(settings.sitemap_url)
        if out.status != "ok" or not out.text:
            sys.exit(f"Could not fetch the sitemap: {out.status} {out.error}")
        parsed = parse_sitemap(out.text, set(settings.allowed_hosts))
        for child in parsed.child_sitemaps:
            sub = await fetcher.fetch(child)
            if sub.status == "ok" and sub.text:
                more = parse_sitemap(sub.text, set(settings.allowed_hosts))
                parsed.entries.extend(more.entries)
                parsed.skipped.extend(more.skipped)
    report = manifest.sync(parsed.entries, force=force)
    print(json.dumps({"sitemap_articles": len(parsed.articles), "skipped_urls": len(parsed.skipped),
                      **report.summary()}, indent=2))


async def cmd_crawl(settings: Settings, limit: int | None) -> None:
    conn = open_db(settings.db_path)
    manifest, store = Manifest(conn), ArticleStore(conn)
    async with _client(settings) as client:
        job = CrawlJob(manifest, PoliteFetcher(client, settings.crawl), make_processor(store), settings.crawl)
        stats = await job.run(limit=limit)
    print(json.dumps({"crawl": stats.summary(), "manifest": manifest.counts(), "articles_active": store.count_active()}, indent=2))
    for url, err in stats.errors[:10]:
        print(f"  FAILED {url}: {err}")


async def cmd_ingest(settings: Settings, limit: int | None, force_sync: bool, no_images: bool) -> None:
    conn = open_db(settings.db_path)
    llm = LLMClient(settings.models)
    embedder = MultiEmbedder(settings.models)
    index = KnowledgeIndex(conn, embedder)
    vision = VisionStore(conn, settings.images_dir)
    report = await run_ingestion_cycle(
        conn,
        settings,
        index,
        vision,
        llm,
        limit=limit,
        force_sync=force_sync,
        describe_images=not no_images,
    )
    print(json.dumps(asdict(report), indent=2))


async def cmd_reindex(settings: Settings, describe_images: bool) -> None:
    conn = open_db(settings.db_path)
    llm = LLMClient(settings.models)
    embedder = MultiEmbedder(settings.models)
    index = KnowledgeIndex(conn, embedder)
    vision = VisionStore(conn, settings.images_dir)
    n = await reindex_all_stored_articles(conn, index, vision, llm, describe_images=describe_images)
    print(json.dumps({"chunks_indexed": n, "embedding_model": embedder.model_name}, indent=2))


async def cmd_ask(settings: Settings, question: str, mode: str) -> None:
    conn = open_db(settings.db_path)
    llm = LLMClient(settings.models)
    embedder = MultiEmbedder(settings.models)
    index = KnowledgeIndex(conn, embedder)
    vision = VisionStore(conn, settings.images_dir)
    rag = RAGEngine(index, vision, llm)
    res = await rag.answer(question, mode=mode)  # type: ignore[arg-type]
    print(json.dumps(asdict(res), indent=2))


def cmd_status(settings: Settings) -> None:
    conn = open_db(settings.db_path)
    embedder = MultiEmbedder(settings.models)
    index = KnowledgeIndex(conn, embedder)
    print(
        json.dumps(
            {
                "manifest": Manifest(conn).counts(),
                "articles_active": ArticleStore(conn).count_active(),
                "chunks_indexed": index.count_chunks(),
                "expert_records": index.count_expert_records(),
                "llm_provider": settings.models.resolve_llm_provider(),
                "embedding_model": embedder.model_name,
            },
            indent=2,
        )
    )


def cmd_retry_failed(settings: Settings) -> None:
    print(f"re-queued {Manifest(open_db(settings.db_path)).reset_failed()} failed pages")


async def cmd_inspect(settings: Settings, url: str | None, file: str | None, save: str | None) -> None:
    if file:
        html = Path(file).read_text(encoding="utf-8")
        page_url = url or "https://support.brilliantdirectories.com/support/solutions/articles/0-local-file"
    else:
        if not url:
            sys.exit("give a URL or --file")
        async with _client(settings) as client:
            out = await PoliteFetcher(client, settings.crawl).fetch(url)
        if out.status != "ok" or out.text is None:
            sys.exit(f"fetch failed: {out.status} {out.error}")
        html, page_url = out.text, url
        if save:
            Path(save).write_text(html, encoding="utf-8")
            print(f"saved raw HTML to {save} (add it to tests/fixtures to lock in the parser)")
    a = parse_article(html, page_url)
    print(f"title      : {a.title}\narticle id : {a.article_id}\ncategory   : {a.category}\nfolder     : {a.folder}")
    print(f"images     : {len(a.images)}   text chars: {a.text_length}   warnings: {a.warnings or 'none'}")
    for s in a.sections:
        print(f"\n## {s.heading or '(intro)'}")
        for b in s.blocks:
            print(f"   [{b.kind}] " + (f"image {b.image.image_id}  before: {b.image.context_before[:60]!r}" if b.image else b.text[:90].replace("\n", " / ")))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="knowledge_brain.cli", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sync"); p.add_argument("--force", action="store_true", help="allow removing >30%% of pages")
    p = sub.add_parser("crawl"); p.add_argument("--limit", type=int, default=None)
    p = sub.add_parser("ingest"); p.add_argument("--limit", type=int, default=20); p.add_argument("--force", action="store_true"); p.add_argument("--no-images", action="store_true")
    p = sub.add_parser("reindex"); p.add_argument("--describe-images", action="store_true")
    p = sub.add_parser("ask"); p.add_argument("question"); p.add_argument("--mode", default="hybrid", choices=["hybrid", "semantic", "keyword"])
    p = sub.add_parser("serve"); p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, default=None)
    sub.add_parser("status"); sub.add_parser("retry-failed")
    p = sub.add_parser("inspect"); p.add_argument("url", nargs="?"); p.add_argument("--url", dest="url_opt", help="page URL when using --file")
    p.add_argument("--file"); p.add_argument("--save", help="write the raw fetched HTML here (to use as a test fixture)")
    args = ap.parse_args(argv)
    settings = Settings.from_env()
    try:
        if args.cmd == "sync":
            asyncio.run(cmd_sync(settings, args.force))
        elif args.cmd == "crawl":
            asyncio.run(cmd_crawl(settings, args.limit))
        elif args.cmd == "ingest":
            asyncio.run(cmd_ingest(settings, args.limit, args.force, args.no_images))
        elif args.cmd == "reindex":
            asyncio.run(cmd_reindex(settings, args.describe_images))
        elif args.cmd == "ask":
            asyncio.run(cmd_ask(settings, args.question, args.mode))
        elif args.cmd == "serve":
            uvicorn.run("knowledge_brain.api.app:app", host=args.host, port=args.port or settings.api_port, reload=False)
        elif args.cmd == "status":
            cmd_status(settings)
        elif args.cmd == "retry-failed":
            cmd_retry_failed(settings)
        elif args.cmd == "inspect":
            asyncio.run(cmd_inspect(settings, args.url_opt or args.url, args.file, args.save))
    except KeyboardInterrupt:
        print("\nInterrupted. Progress is saved; run the same command again to resume.")


if __name__ == "__main__":
    main()
