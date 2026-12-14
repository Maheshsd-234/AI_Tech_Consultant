import asyncio

import httpx
import pytest

from knowledge_brain.config import CrawlConfig
from knowledge_brain.db import open_db
from knowledge_brain.ingestion.crawler import CrawlJob, PoliteFetcher, ProcessResult, RateLimiter
from knowledge_brain.ingestion.manifest import Manifest, PageStatus
from knowledge_brain.ingestion.sitemap import PageKind, SitemapEntry

BASE = "https://x.test"
UA = "TestBot/1.0"


def cfg(**kw) -> CrawlConfig:
    base = dict(user_agent=UA, max_concurrency=2, min_delay_s=0.0, max_retries=3, backoff_base_s=1.0,
                backoff_max_s=60.0, retry_after_cap_s=30.0, respect_robots=False, max_page_attempts=3)
    base.update(kw)
    return CrawlConfig(**base)


class Recorder:
    """A fake sleep that records requested delays and returns immediately (tests never wait)."""
    def __init__(self):
        self.sleeps: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await asyncio.sleep(0)


def fetcher(handler, config=None, rec=None) -> tuple[PoliteFetcher, Recorder]:
    rec = rec or Recorder()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return PoliteFetcher(client, config or cfg(), sleep=rec, rng=lambda: 1.0), rec


def sequence(*responses):
    """Handler answering successive requests with the given (status, headers) tuples, then 200."""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        i = calls["n"]
        calls["n"] += 1
        if i < len(responses):
            status, headers = responses[i]
            return httpx.Response(status, headers=headers, text="x")
        return httpx.Response(200, text="<html>ok</html>")
    handler.calls = calls  # type: ignore[attr-defined]
    return handler


# ---------------------------------------------------------------- fetcher: retries and failure kinds
async def test_transient_errors_retry_with_exponential_backoff_then_succeed():
    h = sequence((503, {}), (503, {}))
    f, rec = fetcher(h)
    out = await f.fetch(f"{BASE}/a")
    assert out.status == "ok" and out.attempts == 3
    assert rec.sleeps == [1.0, 2.0]                       # base * 2**attempt


async def test_retry_after_header_is_honoured_and_capped():
    f, rec = fetcher(sequence((429, {"Retry-After": "7"})))
    await f.fetch(f"{BASE}/a")
    assert rec.sleeps == [7.0]
    f, rec = fetcher(sequence((429, {"Retry-After": "9999"})))
    await f.fetch(f"{BASE}/a")
    assert rec.sleeps == [30.0]                           # capped by retry_after_cap_s


async def test_404_is_permanent_gone_and_never_retried():
    h = sequence((404, {}))
    f, rec = fetcher(h)
    out = await f.fetch(f"{BASE}/a")
    assert out.status == "gone" and h.calls["n"] == 1 and rec.sleeps == []


async def test_other_4xx_is_permanent_and_never_retried():
    h = sequence((403, {}))
    f, _ = fetcher(h)
    assert (await f.fetch(f"{BASE}/a")).status == "permanent" and h.calls["n"] == 1


async def test_retries_are_bounded():
    h = sequence(*[(500, {})] * 20)
    f, _ = fetcher(h, cfg(max_retries=3))
    out = await f.fetch(f"{BASE}/a")
    assert out.status == "transient" and h.calls["n"] == 4        # 1 try + 3 retries, then give up


async def test_network_errors_are_retried():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, text="fine")
    f, _ = fetcher(handler)
    assert (await f.fetch(f"{BASE}/a")).status == "ok"


# ---------------------------------------------------------------- politeness
async def test_rate_limiter_spaces_request_starts():
    rec = Recorder()
    t = {"now": 0.0}
    limiter = RateLimiter(1.0, clock=lambda: t["now"], sleep=rec)
    await asyncio.gather(*(limiter.wait() for _ in range(4)))
    assert sorted(rec.sleeps) == [1.0, 2.0, 3.0]          # first goes immediately, the rest are spaced


async def test_robots_disallow_blocks_without_fetching_the_page():
    seen: list[str] = []

    def handler(request):
        seen.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        return httpx.Response(200, text="ok")
    f, _ = fetcher(handler, cfg(respect_robots=True))
    assert (await f.fetch(f"{BASE}/private/a")).status == "blocked"
    assert "/private/a" not in seen
    assert (await f.fetch(f"{BASE}/public/a")).status == "ok"


async def test_robots_5xx_means_do_not_crawl_but_404_means_allowed():
    def broken(request):
        return httpx.Response(503) if request.url.path == "/robots.txt" else httpx.Response(200, text="ok")
    f, _ = fetcher(broken, cfg(respect_robots=True))
    assert (await f.fetch(f"{BASE}/a")).status == "blocked"

    def missing(request):
        return httpx.Response(404) if request.url.path == "/robots.txt" else httpx.Response(200, text="ok")
    f, _ = fetcher(missing, cfg(respect_robots=True))
    assert (await f.fetch(f"{BASE}/a")).status == "ok"


async def test_robots_crawl_delay_slows_the_crawler_down():
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 5\n")
        return httpx.Response(200, text="ok")
    f, _ = fetcher(handler, cfg(respect_robots=True, min_delay_s=1.0))
    await f.fetch(f"{BASE}/a")
    assert f._limiter.min_interval == 5.0


# ---------------------------------------------------------------- the crawl job
def entries(n: int):
    return [SitemapEntry(f"{BASE}/support/solutions/articles/{i}-a", "v1", PageKind.ARTICLE, str(i)) for i in range(1, n + 1)]


def job(handler, n=6, process=None, config=None):
    m = Manifest(open_db())
    m.sync(entries(n))
    c = config or cfg()
    f, _ = fetcher(handler, c)

    async def default(rec, html):
        return ProcessResult(content_hash="h" + rec.article_id, changed=True)
    return m, CrawlJob(m, f, process or default, c)


async def test_one_failing_page_does_not_stop_the_job():
    def handler(request):
        return httpx.Response(200, text="ok")

    async def process(rec, html):
        if rec.article_id == "3":
            raise ValueError("parser exploded")
        return ProcessResult("h", True)
    m, j = job(handler, process=process)
    stats = await j.run()
    assert stats.done == 5 and stats.failed == 1
    bad = m.get(entries(6)[2].url)
    assert bad.status is PageStatus.FAILED and "parser exploded" in bad.last_error


async def test_job_resumes_where_it_left_off():
    requested: list[str] = []

    def handler(request):
        requested.append(request.url.path)
        return httpx.Response(200, text="ok")
    m, j = job(handler, n=10)
    first = await j.run(limit=4)
    assert first.done == 4 and m.counts()["pending"] == 6
    second = await j.run()
    assert second.done == 6 and m.counts()["done"] == 10
    assert len(requested) == len(set(requested)) == 10               # nothing was fetched twice


async def test_gone_pages_are_deactivated():
    def handler(request):
        return httpx.Response(410 if request.url.path.endswith("2-a") else 200, text="ok")
    m, j = job(handler, n=3)
    stats = await j.run()
    assert stats.gone == 1 and m.get(entries(3)[1].url).status is PageStatus.REMOVED


async def test_concurrency_never_exceeds_the_configured_limit():
    state = {"now": 0, "peak": 0}

    async def handler(request):
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await asyncio.sleep(0.01)
        state["now"] -= 1
        return httpx.Response(200, text="ok")
    m, j = job(handler, n=12, config=cfg(max_concurrency=3))
    await j.run()
    assert 1 < state["peak"] <= 3


async def test_stop_event_ends_the_job_cleanly():
    stop = asyncio.Event()

    async def process(rec, html):
        stop.set()                                                    # operator presses Ctrl+C after first batch
        return ProcessResult("h", True)
    m, j = job(lambda r: httpx.Response(200, text="ok"), n=20, process=process)
    stats = await j.run(stop=stop)
    assert 0 < stats.done < 20 and m.counts()["pending"] == 20 - stats.done
