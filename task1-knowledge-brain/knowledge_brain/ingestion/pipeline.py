"""Glue between the crawler (fetching) and the knowledge store (parsing + saving)."""
from __future__ import annotations

from .crawler import PageProcessor, ProcessResult
from .manifest import PageRecord
from .parser import parse_article
from .store import ArticleStore


def make_processor(store: ArticleStore) -> PageProcessor:
    """Processor used by the crawler: parse the HTML, then save it only if the content really changed.
    (Chunking/embedding hooks attach here later and run only when ``changed`` is True.)"""

    async def process(record: PageRecord, html: str) -> ProcessResult:
        article = parse_article(html, record.url, lastmod=record.lastmod)
        changed = store.upsert(article)
        return ProcessResult(content_hash=article.content_hash, changed=changed)

    return process
