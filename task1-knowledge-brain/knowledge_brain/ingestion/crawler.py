"""A polite, resumable, failure-isolated crawler.

Politeness:  shared minimum delay between request starts, bounded concurrency, robots.txt (incl.
             Crawl-delay), honest User-Agent, Retry-After honoured.
Reliability: retries with exponential backoff + jitter for transient errors only; 404/410 are
             permanent (page deactivated); every page's outcome is checkpointed in the manifest;
             a failing page never stops the job; interrupted pages are recovered on restart.
Time and randomness are injected so tests run instantly and deterministically.
"""
from __future__ import annotations

import asyncio
import random
import time
import urllib.robotparser
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Literal
from urllib.parse import urlsplit

import httpx

from ..config import CrawlConfig
from .manifest import Manifest, PageRecord

TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504}


@dataclass
class FetchOutcome:
    url: str
    status: Literal["ok", "gone", "permanent", "transient", "blocked"]
    text: str | None = None
    http_status: int | None = None
    error: str | None = None
    attempts: int = 0


class RateLimiter:
    """Hands out request start slots at least ``min_interval`` apart, shared by all workers."""

    def __init__(self, min_interval: float, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.min_interval = min_interval
        self._clock, self._sleep = clock, sleep
        self._next_slot = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:                      # reserve a slot...
            now = self._clock()
            start = max(now, self._next_slot)
            self._next_slot = start + self.min_interval
        if start > now:
            await self._sleep(start - now)          # ...and sleep outside the lock


class PoliteFetcher:
    def __init__(self, client: httpx.AsyncClient, config: CrawlConfig, *,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 rng: Callable[[], float] = random.random):
        self._client, self._cfg, self._sleep, self._rng = client, config, sleep, rng
        self._limiter = RateLimiter(config.min_delay_s, clock, sleep)
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    # -- robots.txt -----------------------------------------------------------------------------
    async def _robots_for(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        """None means 'cannot be determined right now' -> treated as blocked (RFC 9309: 5xx = disallow)."""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self._robots:
            return self._robots[origin]
        parser: urllib.robotparser.RobotFileParser | None
        try:
            await self._limiter.wait()
            resp = await self._client.get(f"{origin}/robots.txt", timeout=self._cfg.timeout_s)
            if resp.status_code >= 500:
                parser = None
            else:
                parser = urllib.robotparser.RobotFileParser()
                if resp.status_code >= 400:
                    parser.parse([])                         # no robots.txt: everything allowed
                else:
                    parser.parse(resp.text.splitlines())
        except httpx.HTTPError:
            parser = None
        if parser is not None and (delay := parser.crawl_delay(self._cfg.user_agent)):
            self._limiter.min_interval = max(self._limiter.min_interval, float(delay))
        self._robots[origin] = parser
        return parser

    # -- fetching -------------------------------------------------------------------------------
    def _delay(self, attempt: int, retry_after: str | None) -> float:
        if retry_after and retry_after.strip().isdigit():
            return min(float(retry_after), self._cfg.retry_after_cap_s)
        backoff = min(self._cfg.backoff_max_s, self._cfg.backoff_base_s * (2 ** attempt))
        return backoff * (0.5 + self._rng() / 2)            # jitter: 50-100% of the backoff

    async def fetch(self, url: str) -> FetchOutcome:
        if self._cfg.respect_robots:
            robots = await self._robots_for(url)
            if robots is None:
                return FetchOutcome(url, "blocked", error="robots.txt unavailable (5xx/network); not crawling")
            if not robots.can_fetch(self._cfg.user_agent, url):
                return FetchOutcome(url, "blocked", error="disallowed by robots.txt")

        last_error = ""
        for attempt in range(self._cfg.max_retries + 1):
            await self._limiter.wait()
            retry_after: str | None = None
            try:
                resp = await self._client.get(
                    url, timeout=self._cfg.timeout_s, headers={"User-Agent": self._cfg.user_agent},
                    follow_redirects=True,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                code = resp.status_code
                if code == 200:
                    return FetchOutcome(url, "ok", text=resp.text, http_status=code, attempts=attempt + 1)
                if code in (404, 410):
                    return FetchOutcome(url, "gone", http_status=code, error=f"HTTP {code}", attempts=attempt + 1)
                if code not in TRANSIENT_STATUS:
                    return FetchOutcome(url, "permanent", http_status=code, error=f"HTTP {code}", attempts=attempt + 1)
                last_error = f"HTTP {code}"
                retry_after = resp.headers.get("Retry-After")
            if attempt < self._cfg.max_retries:
                await self._sleep(self._delay(attempt, retry_after))
        return FetchOutcome(url, "transient", error=f"gave up after retries: {last_error}",
                            attempts=self._cfg.max_retries + 1)


# -- the crawl job -----------------------------------------------------------------------------
@dataclass
class ProcessResult:
    content_hash: str
    changed: bool      # False when the fetched content was identical to what is already stored


PageProcessor = Callable[[PageRecord, str], Awaitable[ProcessResult]]


@dataclass
class CrawlStats:
    done: int = 0
    content_unchanged: int = 0
    failed: int = 0
    gone: int = 0
    blocked: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)

    def summary(self) -> dict[str, int]:
        return {k: getattr(self, k) for k in ("done", "content_unchanged", "failed", "gone", "blocked")}


class CrawlJob:
    def __init__(self, manifest: Manifest, fetcher: PoliteFetcher, process: PageProcessor, config: CrawlConfig):
        self._m, self._fetcher, self._process, self._cfg = manifest, fetcher, process, config

    async def run(self, *, limit: int | None = None, stop: asyncio.Event | None = None) -> CrawlStats:
        """Process pending pages until none are left, ``limit`` pages were attempted, or ``stop`` is set."""
        stats = CrawlStats()
        self._m.recover_interrupted()
        sem = asyncio.Semaphore(self._cfg.max_concurrency)
        remaining = limit
        attempted: set[str] = set()      # each page is tried at most once per run
        while not (stop and stop.is_set()):
            size = self._cfg.max_concurrency * 2 if remaining is None else min(self._cfg.max_concurrency * 2, remaining)
            if size <= 0:
                break
            batch = self._m.claim_batch(size, self._cfg.max_page_attempts, exclude=attempted)
            if not batch:
                break
            attempted.update(r.url for r in batch)
            if remaining is not None:
                remaining -= len(batch)
            await asyncio.gather(*(self._one(r, sem, stats) for r in batch))
        return stats

    async def _one(self, rec: PageRecord, sem: asyncio.Semaphore, stats: CrawlStats) -> None:
        async with sem:
            try:
                out = await self._fetcher.fetch(rec.url)
                if out.status == "ok":
                    result = await self._process(rec, out.text or "")
                    self._m.mark_done(rec.url, result.content_hash)       # checkpoint immediately
                    stats.done += 1
                    stats.content_unchanged += 0 if result.changed else 1
                elif out.status == "gone":
                    self._m.mark_gone(rec.url, out.error or "gone")
                    stats.gone += 1
                elif out.status == "blocked":
                    self._m.mark_failed(rec.url, out.error or "blocked", permanent=True,
                                        max_attempts=self._cfg.max_page_attempts)
                    stats.blocked += 1
                else:
                    self._m.mark_failed(rec.url, out.error or "failed", permanent=(out.status == "permanent"),
                                        max_attempts=self._cfg.max_page_attempts)
                    stats.failed += 1
                    stats.errors.append((rec.url, out.error or ""))
            except Exception as exc:   # failure isolation: one bad page never stops the job
                self._m.mark_failed(rec.url, f"{type(exc).__name__}: {exc}", max_attempts=self._cfg.max_page_attempts)
                stats.failed += 1
                stats.errors.append((rec.url, repr(exc)))
