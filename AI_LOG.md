# AI Coding Log (`AI_LOG.md`)

Tool used: **Antigravity** (building across Python 3.11 and TypeScript / Next.js 15).

## 5 Useful Prompts That Drove Real Progress
1. **Live HTML selector verification before scaling:**
   *"Inspect `https://support.brilliantdirectories.com/support/solutions/articles/12000034561-cancellations-from-member-s-perspective` with `cli inspect --save` and lock the real HTML into `tests/test_parser.py`."*
   -> Confirmed `0` parser warnings, exact breadcrumb extraction (`Finance -> General Billing`), and `7` screenshot attachments on real live HTML.
2. **Built-in SQLite in Node 22 without native C++ toolchains:**
   *"Use Node 22's built-in `node:sqlite` for `task2-inbox-agent` persistence and verify `tsc --noEmit` + `vitest` + `next build` cleanly on Windows."*
   -> Eliminated `better-sqlite3` `node-gyp` build failures on Windows while keeping real ACID SQLite tables.
3. **Normalized diff & safety locks for the 20-consecutive-approval rule:**
   *"Compare `generatedDraft` vs `finalSentReply` with normalized line whitespace instead of trusting the Approve button click, and permanently safety-lock `refund_cancellation`, `complaint`, `quote_request`, and `project_request`."*
   -> Caught sneaking edits during testing and guaranteed financial/reputation categories never auto-send.
4. **Diagnosis-driven classifier hardening via `eval_task2.csv`:**
   *"Inspect the failing rows in `task2-inbox-agent/data/eval_task2.csv` (`58.3%` pass rate) and fix the fallback classifier ordering and patterns."*
   -> Exposed `EM-034`, `EM-040`, and `EM-059` failures and raised offline accuracy from `58.3%` to `100%` (safety `87.5%` -> `100%`).
5. **Cross-process Task 1 <-> Task 3 HTTP verification:**
   *"Start Task 1 on `:8101` and Task 3 on `:8102`, run `/projects/analyze` on `meeting_a`, and confirm Task 3 calls Task 1 `POST /query` over HTTP."*
   -> Verified clean service boundaries with real HTTP 200 logs across both processes.

## One Time AI-Generated Behavior Was Rejected & Fixed
* **What happened:** In the first version of `KnowledgeIndex.search` (`task1-knowledge-brain/knowledge_brain/retrieval/index.py`), unrelated out-of-scope queries like *"What is the price of a Mars satellite uplink?"* failed abstention tests (`status="answered"` instead of `"insufficient_evidence"`).
* **Why the first AI implementation was wrong:**
  1. `_fts_query` sent English stopwords (`what`, `is`, `the`, `for`) as `OR` terms to SQLite FTS5, matching unrelated articles.
  2. `local_hash_embed` used 3-character trigrams in 384 dimensions, creating ~0.25 background cosine similarity on random English suffixes (`-ing`, `-ate`).
  3. RRF gave rank-1 hits `(1/61) * 30 * 0.55 = 0.27` unconditionally, exceeding `MIN_EVIDENCE_SCORE = 0.22` even for weak matches.
* **Fix applied:** Filtered stopwords in both FTS5 and `local_hash_embed`, increased embedding dimension to `1024` with 4-gram subwords, scaled semantic RRF by `sim / 0.5`, and added a 2-token overlap guard on multi-word keyword hits — fixing both abstention tests and raising `semantic` abstention accuracy in `eval_task1.csv` to 4/4.
