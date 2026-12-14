# Task 1 - Knowledge Brain (work in progress)

## Setup
```bash
cd task1-knowledge-brain
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m pytest                                        # 52 tests, no network needed
```

## Ingest the help center (start small!)
```bash
export KB_CONTACT="you@example.com"                    # Windows PowerShell: $env:KB_CONTACT="you@example.com"
python -m knowledge_brain.cli sync                     # read the sitemap -> manifest, prints new/changed/removed
python -m knowledge_brain.cli inspect https://support.brilliantdirectories.com/support/solutions/articles/12000034561-cancellations-from-member-s-perspective --save tests/fixtures/real_cancellations.html
python -m knowledge_brain.cli crawl --limit 15         # first 15 pages only; check status before going further
python -m knowledge_brain.cli status
python -m knowledge_brain.cli crawl                    # the rest (Ctrl+C is safe; run again to resume)
```

Settings (environment variables): `KB_SITEMAP_URL`, `KB_DB_PATH`, `KB_MAX_CONCURRENCY` (default 2),
`KB_MIN_DELAY_S` (default 1.0 s between request starts), `KB_CONTACT` (added to the User-Agent).

## What exists
| Module | Job |
|---|---|
| `ingestion/sitemap.py` | parse + classify sitemap URLs, dedupe, reject off-site hosts |
| `ingestion/manifest.py` | durable queue: new / changed / unchanged / removed, crash recovery, retry limits |
| `ingestion/crawler.py` | polite fetcher (rate limit, robots.txt, backoff, Retry-After) + failure-isolated job |
| `ingestion/parser.py` | HTML -> title, breadcrumb, sections, lists, tables, screenshots with surrounding text |
| `ingestion/store.py`, `pipeline.py` | idempotent article storage keyed by content hash |
| `retrieval/chunker.py` | heading-based chunks with stable ids, split tables keep headers, image refs attached |

## Not built yet (next)
Screenshot descriptions with a vision model, embeddings + hybrid search, grounded answers with citations and
abstention, the FastAPI service, human escalation, the daily scheduler, evaluation set.
