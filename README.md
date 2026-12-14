# AI Tech Consultant

One connected system for a software/SaaS consulting team built around a single shared Knowledge Brain API:

| Folder | Service | Language / Stack | Port |
|---|---|---|---|
| `task1-knowledge-brain/` | **Knowledge Brain**: polite sitemap crawl, vision screenshot descriptions, hybrid FTS5 + vector RAG, citations, human escalations | Python 3.11 + FastAPI + SQLite | `8001` |
| `task2-inbox-agent/` | **Inbox Agent + Unified UI**: classifies emails, calls Task 1 HTTP API, drafts structured replies, tracks edits & 20-consecutive-approval autonomy | TypeScript + Next.js 15 + `node:sqlite` | `3000` |
| `task3-meeting-to-scope/` | **Meeting to Scope**: 5-agent pipeline turning meeting transcripts into Task 1 feasibility checks, SOWs, 3-point hour estimates, proposals & baseline diffs | Python 3.11 + FastAPI + SQLite | `8002` |

Tasks 2 and 3 talk to Task 1 **strictly over HTTP** (`POST /query`, `POST /escalations`, `GET /health`). Neither duplicates retrieval or parsing code.

## Prerequisites
- Python `3.11+`
- Node.js `22+` and `npm` (uses built-in `node:sqlite` — no native C++ build tools needed)
- At least one API key in `.env` (copy `.env.example` to `.env`):
  - `ANTHROPIC_API_KEY` (required for final Claude evaluations), or `GEMINI_API_KEY` / `GROQ_API_KEY` for development/comparison.

## Setup (one-time)
```powershell
copy .env.example .env
# Add your API key(s) in .env and set LLM_PROVIDER=anthropic | gemini | groq

cd task1-knowledge-brain
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
cd ..

cd task3-meeting-to-scope
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
cd ..

cd task2-inbox-agent
npm install
cd ..
```

## Run Everything with One Command
First ingest a batch of real help-center articles (optional if starting from UI "Run Incremental Sync"):
```powershell
cd task1-knowledge-brain
.\.venv\Scripts\python.exe -m knowledge_brain.cli ingest --limit 20
cd ..
```

Then start all three services together from the repo root:
```powershell
python run.py
```
Open **http://127.0.0.1:3000** for the 3-tab UI:
1. **Knowledge Chat** (`task1-knowledge-brain` at `:8001/docs`)
2. **Inbox Review** (`task2-inbox-agent` Next.js API routes)
3. **Scope Builder** (`task3-meeting-to-scope` at `:8002/docs`)

## Deploy Publicly (Docker / Render / Railway)
The repo includes [Dockerfile](Dockerfile) and [render.yaml](render.yaml). Set `APP_PASSWORD` and `INTERNAL_API_KEY` in your host environment variables (plus your LLM API key) so the UI requires login at `/login` and `/api/kb/*` + `/api/scope/*` proxy securely on port `3000`.

## Reproducible Tests & Evaluations
```powershell
# Task 1 (58 tests + 22-case eval)
cd task1-knowledge-brain
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m knowledge_brain.evaluation.eval_runner data/eval_task1.csv

# Task 2 (typecheck + 5 test suites + 24-case eval)
cd ..\task2-inbox-agent
npm run typecheck
npm test
npm run eval

# Task 3 (3 integration tests + 22-case eval)
cd ..\task3-meeting-to-scope
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m meeting_scope.evaluation.eval_runner data/eval_task3.csv
```
