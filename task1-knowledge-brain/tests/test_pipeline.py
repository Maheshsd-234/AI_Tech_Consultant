"""End to end with no network: sitemap -> manifest -> crawler -> parser -> store."""
from pathlib import Path

import httpx

from knowledge_brain.config import CrawlConfig
from knowledge_brain.db import open_db
from knowledge_brain.ingestion.crawler import CrawlJob, PoliteFetcher
from knowledge_brain.ingestion.manifest import Manifest, PageStatus
from knowledge_brain.ingestion.pipeline import make_processor
from knowledge_brain.ingestion.sitemap import parse_sitemap
from knowledge_brain.ingestion.store import ArticleStore

FIX = Path(__file__).parent / "fixtures"
HOSTS = {"support.brilliantdirectories.com"}
ARTICLE_HTML = (FIX / "article_cancellations.html").read_text()
CFG = CrawlConfig(user_agent="T/1", min_delay_s=0.0, max_retries=1, backoff_base_s=0.0, respect_robots=False)


async def nosleep(_: float) -> None:
    return None


def make(handler):
    conn = open_db()
    manifest, store = Manifest(conn), ArticleStore(conn)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    fetcher = PoliteFetcher(client, CFG, sleep=nosleep)
    return manifest, store, CrawlJob(manifest, fetcher, make_processor(store), CFG)


def sync_from_fixture(manifest):
    return manifest.sync(parse_sitemap((FIX / "sitemap_sample.xml").read_text(), HOSTS).entries)


async def test_full_flow_then_unchanged_rerun_stores_nothing_new():
    served: list[str] = []

    def handler(request):
        served.append(str(request.url))
        return httpx.Response(200, text=ARTICLE_HTML)
    manifest, store, job = make(handler)
    assert sync_from_fixture(manifest).summary()["new"] == 3
    first = await job.run()
    assert first.done == 3
    # All three URLs served the same fixture HTML, so they map to ids from their own URLs.
    assert store.count_active() >= 1

    # "Tomorrow": identical sitemap -> nothing new to fetch at all.
    report = sync_from_fixture(manifest)
    assert report.summary()["unchanged"] == 3 and report.summary()["new"] == 0
    before = len(served)
    second = await job.run()
    assert second.done == 0 and len(served) == before                       # zero requests


async def test_lastmod_bump_with_identical_content_does_not_rewrite_the_article():
    manifest, store, job = make(lambda r: httpx.Response(200, text=ARTICLE_HTML))
    sync_from_fixture(manifest)
    await job.run()
    url = next(e.url for e in parse_sitemap((FIX / "sitemap_sample.xml").read_text(), HOSTS).articles if "12000034561" in e.url)
    from dataclasses import replace
    bumped = [replace(e, lastmod="2099-01-01T00:00:00+00:00") if e.url == url else e
              for e in parse_sitemap((FIX / "sitemap_sample.xml").read_text(), HOSTS).entries]
    assert manifest.sync(bumped).changed == [url]
    stats = await job.run()
    assert stats.done == 1 and stats.content_unchanged == 1                  # re-fetched, but nothing rewritten


async def test_broken_page_is_isolated_and_recorded():
    def handler(request):
        if "5000674165" in str(request.url):
            return httpx.Response(200, text="<html><body>maintenance page</body></html>")
        return httpx.Response(200, text=ARTICLE_HTML)
    manifest, store, job = make(handler)
    sync_from_fixture(manifest)
    stats = await job.run()
    assert stats.done == 2 and stats.failed == 1
    bad = next(r for r in [manifest.get(u) for u in
               [e.url for e in parse_sitemap((FIX / "sitemap_sample.xml").read_text(), HOSTS).articles]] if r.status is PageStatus.FAILED)
    assert "ParseError" in bad.last_error
