# Design notes (running log - becomes DESIGN.md)

## What the real help center looks like (observed, Dec 2026)
* A Freshdesk Solution Center. Sitemap lists `home`, categories (`/solutions/<id>`), folders
  (`/solutions/folders/<id>`) and articles (`/solutions/articles/<id>-<slug>`), each with a `lastmod`.
  Many articles are old release notes (2017-2018); a few are updated daily - so most days only a handful of pages change.
* Article pages carry a breadcrumb (Category -> Folder -> Article), a permalink line, promo banners,
  a feedback box and related articles - all noise for retrieval.
* Screenshots are hosted on `cdn.freshdesk.com/.../attachments/production/<id>/...` and have **no alt text**;
  the sentence just before a screenshot usually names the exact menu path, so image + context are stored together.

## Decisions so far (and why)
| Decision | Why |
|---|---|
| SQLite for manifest + store (one file, real transactions) | One-command run, no server; transactions make resume/idempotency simple. Revisit vector storage next. |
| Track only article URLs; take category/folder names from each article's breadcrumb | Category/folder pages add no content and cost extra requests |
| Two change signals: sitemap `lastmod`, then content hash | `lastmod` is cheap but not fully trustworthy; the hash prevents duplicate work/chunks |
| Refuse a sync that would remove >30% of known pages | A truncated sitemap must not wipe the knowledge base |
| Retry transient errors only, once per page per run; 404/410 deactivate the page | Never hammer a failing page; removed articles must stop appearing in answers |
| Parser selectors are candidates + fallback that records a warning | Real HTML was not available while building; `cli inspect` validates against live pages |
| Stable chunk ids `<article_id>:<n>` | Re-ingest replaces chunks, never duplicates them |

## Known risks / open items
* Parser selectors are **unverified against raw live HTML** (only rendered text was seen). First action on a
  machine with network access: run `cli inspect --save` on 3-5 pages and check the output.
* `lastmod` changes can be noise; a periodic full re-verify is a possible add-on.
* Embedding model, vector index and vision model are not chosen yet (need an API key / budget decision, then measured on real questions).
