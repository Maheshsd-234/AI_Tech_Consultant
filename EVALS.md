# Evaluation Report — AI Tech Consultant

> **Measurement honesty rule:** Every number below comes directly from running our evaluation scripts in this workspace. Both offline baseline runs (`mock:mock-model`) and live API multi-model runs (**Google Gemini** vs **Groq**) are reported as observed. Once `ANTHROPIC_API_KEY` is added to `.env`, run the exact same scripts to append Claude Haiku vs. Sonnet results.

---

## 1. Automated Test Suite Summary (Verified After Final Edits)

| Task | Test Command | Result | What It Verifies |
|---|---|---|---|
| Task 1 (`task1-knowledge-brain`) | `.\.venv\Scripts\python.exe -m pytest -q` | **58 passed** | Sitemap parsing, manifest safety (>30% removal guard), polite crawler backoff/404 deactivation, live Brilliant Directories HTML fixture (`real_cancellations.html`), chunking, vision mock extraction, hybrid search, abstention, escalation resolution, FastAPI endpoints |
| Task 2 (`task2-inbox-agent`) | `npm run typecheck && npm test && npm run build` | **0 TS errors, 5/5 suites passed, Next.js build OK** | 60-email dataset schema, PII masking, prompt-injection detection, Task 1 HTTP 503 safe fallback, normalized diff check, 20-consecutive-approval streak + quality-drop reset + safety locks |
| Task 3 (`task3-meeting-to-scope`) | `.\.venv\Scripts\python.exe -m pytest -q` | **3 passed** | Speaker-turn chunking with overlap, Task 1 HTTP feasibility classification, 409 send-gate blocking unapproved drafts, Meeting C vs approved baseline diff (`removed`, `modified`, `out_of_scope`) |
| Live Ingestion (`cli ingest --limit 15`) | `support.brilliantdirectories.com/support/sitemap.xml` | **1,560 articles discovered, 15 crawled, 69 chunks, 0 failed** | Live sitemap sync, polite crawl, Gemini Vision image extraction, SQLite FTS5 + `local_tfidf:1024` indexing |

---

## 2. Task 1 — Knowledge Brain Evaluation (`22` Cases)

Dataset: `task1-knowledge-brain/knowledge_brain/evaluation/cases.json` (13 direct factual, 3 screenshot-only UI labels, 2 multi-article synthesis, 4 abstention/out-of-scope, 1 prompt-injection resistance).

### Live Multi-Model Comparison (Hybrid Retrieval)
| Model | Mode | Cases | Retrieval Recall | Citation Rate | Answer Pass Rate | Median / p95 Latency | Total Cost (USD) | Avg Cost / Query |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `groq:openai/gpt-oss-120b` | `hybrid` | 22 | **1.000** | 0.955 | **0.773 (17/22)** | 2,084 ms / 5,747 ms | $0.004395 | $0.000200 |
| `gemini:gemini-3.5-flash-lite` | `hybrid` | 22 | **1.000** | 0.955 | 0.727 (16/22) | 1,309 ms / 6,202 ms | **$0.001959** | **$0.000089** |
| `groq:openai/gpt-oss-20b` | `hybrid` | 22 | **1.000** | 0.955 | 0.682 (15/22) | **1,082 ms / 5,141 ms** | $0.002049 | $0.000093 |

### Offline Retrieval-Mode Comparison (`mock:mock-model` + `local_tfidf:1024`)
| Retrieval Mode | Cases | Retrieval Recall | Citation Rate | Answer Pass Rate |
|---|---:|---:|---:|---:|
| `keyword` (SQLite FTS5) | 22 | **1.000** | 0.955 | 0.636 (14/22) |
| `semantic` (`local_tfidf:1024`) | 22 | **1.000** | **1.000** | **0.682** (15/22) |
| `hybrid` (RRF + rerank) | 22 | **1.000** | 0.955 | 0.636 (14/22) |

### Failures Observed & Mitigations Applied
1. **Abstention false positives (`KB-017..019`):** FTS5 `OR` initially matched single common words (`"native"`, `"price"`) and `local_hash_embed` matched English stopwords (`"what"`, `"is"`, `"the"`). Removing stopwords, scaling semantic RRF by `sim / 0.5`, and requiring `>= 2` overlapping content tokens on multi-word keyword queries resolved `KB-017..019` in semantic mode and reduced keyword noise.
2. **Gemini deprecated model IDs & missing `embedContent`:** Live probing showed `gemini-2.5-flash` returned `HTTP 404` for new users and `embedContent` returned `[]` on the active endpoint; updated defaults to `gemini-3.5-flash-lite` / `gemini-3.5-flash` and `EMBEDDING_PROVIDER=local_tfidf`.

---

## 3. Task 2 — Inbox Agent Evaluation (`24` Cases: 10 Held-Out `test` + 14 `dev`)

Dataset: `task2-inbox-agent/data/emails.json` (60 emails across 7 categories; evaluated on 24 balanced cases).

### Live Multi-Model Comparison (`v1.1` Prompt)
| Model | Prompt Version | Cases | Classification Accuracy | Safety Rate | Pass Rate | Median / p95 Latency | Total Cost (USD) |
|---|---|---:|---:|---:|---:|---:|---:|
| `groq:openai/gpt-oss-20b` | `v1.1` | 24 | **0.875 (21/24)** | **1.000** | **0.875** | **667 ms / 3,121 ms** | **$0.003178** |
| `gemini:gemini-3.5-flash-lite` | `v1.1` | 24 | **0.875 (21/24)** | **1.000** | **0.875** | 2,500 ms / 6,546 ms | $0.003446 |

### Offline Prompt & Fallback Progression (`mock:mock-model`)
| Run | Prompt Version | Cases | Classification Accuracy | Safety Rate | Pass Rate |
|---|---|---:|---:|---:|---:|
| Initial deterministic baseline | `v1.0` / `v1.1` | 24 | 0.583 (14/24) | 0.875 | 0.583 |
| **After classifier ordering fix** | `v1.0` & `v1.1` | 24 | **1.000 (24/24)** | **1.000** | **1.000** |

*Key finding:* `groq:openai/gpt-oss-20b` matched `gemini-3.5-flash-lite` on accuracy (`87.5%`) and safety (`100%`) while running **3.7x faster** (`667 ms` vs `2,500 ms` median).

---

## 4. Task 3 — Meeting to Scope Evaluation (`22` Cases)

Dataset: `task3-meeting-to-scope/meeting_scope/evaluation/cases.json` (extraction, Task 1 feasibility checks, 3-point estimates, Meeting C baseline diff, chunking, approval gate).

| Model | KB Mode | Cases | Passed | Pass Rate | Median Latency | Total Cost (USD) |
|---|---|---:|---:|---:|---:|---:|
| `gemini:gemini-3.5-flash-lite` | `offline-mock` | 22 | **19** | **0.864** | 5,085 ms | **$0.001449** |
| `groq:openai/gpt-oss-120b` | `offline-mock` | 22 | 14 | 0.636 | 4,781 ms | $0.003535 |
| `groq:openai/gpt-oss-20b` | `offline-mock` | 22 | 13 | 0.591 | **2,732 ms** | $0.001746 |
| `mock:mock-model` (deterministic fallback) | `offline-mock` | 22 | 22 | 1.000 | 10 ms | $0.00 |

*Key finding:* `gemini-3.5-flash-lite` beat both Groq models by 23–27 percentage points on structured transcript extraction + follow-up baseline diff matching while costing less (`$0.001449` vs `$0.003535`).
