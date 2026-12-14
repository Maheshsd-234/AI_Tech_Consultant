import pytest

from knowledge_brain.db import open_db
from knowledge_brain.ingestion.manifest import Manifest, PageStatus, SuspiciousSitemapError
from knowledge_brain.ingestion.sitemap import PageKind, SitemapEntry


def entry(n: int, lastmod: str | None = "v1") -> SitemapEntry:
    return SitemapEntry(f"https://x.test/support/solutions/articles/{n}-a", lastmod, PageKind.ARTICLE, str(n))


def finish(m: Manifest, limit=1000):
    for rec in m.claim_batch(limit, 3):
        m.mark_done(rec.url, f"hash-{rec.article_id}")


def test_first_sync_marks_everything_new_and_pending():
    m = Manifest(open_db())
    report = m.sync([entry(1), entry(2)])
    assert report.summary() == {"new": 2, "changed": 0, "unchanged": 0, "removed": 0, "revived": 0}
    assert m.counts()["pending"] == 2


def test_new_changed_unchanged_removed_are_all_detected():
    m = Manifest(open_db(), max_removal_fraction=0.5)
    m.sync([entry(i) for i in range(1, 31)])
    finish(m)
    # Next day's sitemap: 29 and 30 are gone, 5 has a newer lastmod, 100 is brand new.
    today = [entry(i) for i in range(1, 29) if i != 5] + [entry(5, "v2"), entry(100)]
    report = m.sync(today)
    assert report.summary() == {"new": 1, "changed": 1, "unchanged": 27, "removed": 2, "revived": 0}
    assert m.get(entry(5).url).status is PageStatus.PENDING        # only the changed page is queued again
    assert m.get(entry(29).url).status is PageStatus.REMOVED       # deactivated
    assert m.get(entry(1).url).status is PageStatus.DONE           # untouched


def test_removed_page_that_returns_is_revived():
    m = Manifest(open_db(), max_removal_fraction=1.0)
    m.sync([entry(1), entry(2)]); finish(m)
    m.sync([entry(1)])
    assert m.get(entry(2).url).status is PageStatus.REMOVED
    rep = m.sync([entry(1), entry(2)])
    assert rep.revived == [entry(2).url] and m.get(entry(2).url).status is PageStatus.PENDING


def test_broken_sitemap_cannot_wipe_the_knowledge_base():
    m = Manifest(open_db())
    m.sync([entry(i) for i in range(1, 51)]); finish(m)
    with pytest.raises(SuspiciousSitemapError):
        m.sync([entry(1)])                                         # 49 of 50 would vanish
    assert m.counts()["done"] == 50                                # nothing was changed
    m.sync([entry(1)], force=True)                                 # explicit override still possible
    assert m.counts()["removed"] == 49


def test_crash_recovery_resumes_instead_of_restarting(tmp_path):
    db = tmp_path / "kb.sqlite3"
    m = Manifest(open_db(db))
    m.sync([entry(i) for i in range(1, 6)])
    claimed = m.claim_batch(3, 3)                                  # job "crashes" holding 3 pages in_progress
    m.mark_done(claimed[0].url, "h")
    assert m.counts()["in_progress"] == 2
    m2 = Manifest(open_db(db))                                     # restart: brand-new process, same file
    assert m2.recover_interrupted() == 2
    assert m2.counts() == {"pending": 4, "in_progress": 0, "done": 1, "failed": 0, "removed": 0}


def test_failed_pages_retry_until_max_attempts_then_park():
    m = Manifest(open_db())
    m.sync([entry(1)])
    for _ in range(3):
        rec = m.claim_batch(1, 3)[0]
        m.mark_failed(rec.url, "boom")
    assert m.claim_batch(1, 3) == []                               # parked after 3 attempts
    assert m.reset_failed() == 1 and len(m.claim_batch(1, 3)) == 1 # explicit retry-failed


def test_permanent_failure_is_parked_immediately():
    m = Manifest(open_db())
    m.sync([entry(1)])
    rec = m.claim_batch(1, 3)[0]
    m.mark_failed(rec.url, "HTTP 403", permanent=True, max_attempts=3)
    assert m.claim_batch(1, 3) == []
