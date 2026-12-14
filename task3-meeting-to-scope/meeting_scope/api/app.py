"""FastAPI application for Task 3 — Meeting to Scope of Work."""
from __future__ import annotations

import hmac
import os
import sqlite3
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..config import ScopeSettings
from ..db import ProjectStore, open_scope_db
from ..kb_client import KnowledgeBrainHTTPClient
from ..llm import ScopeLLMClient
from ..pipeline import TRANSCRIPT_CATALOG, load_transcript_text, run_scope_pipeline


class AnalyzeRequest(BaseModel):
    transcript_id: str | None = None
    custom_transcript: str | None = None
    project_id: str = Field(default="PRJ-CUSTOM-01", min_length=2)
    title: str | None = None
    hourly_rate: float | None = Field(default=None, gt=0)
    provider: str | None = None
    model: str | None = None


class ApproveRequest(BaseModel):
    approved_by: str = Field(..., min_length=1)
    note: str = ""


class ScopeContainer:
    def __init__(
        self,
        settings: ScopeSettings | None = None,
        conn: sqlite3.Connection | None = None,
        kb_client: KnowledgeBrainHTTPClient | None = None,
        llm: ScopeLLMClient | None = None,
    ):
        self.settings = settings or ScopeSettings.from_env()
        self.conn = conn or open_scope_db(self.settings.db_path)
        self.store = ProjectStore(self.conn)
        self.kb_client = kb_client or KnowledgeBrainHTTPClient(self.settings.kb_api_url)
        self.llm = llm or ScopeLLMClient(self.settings)


def create_app(container: ScopeContainer | None = None) -> FastAPI:
    ctx = container or ScopeContainer()
    app = FastAPI(
        title="AI Tech Consultant — Task 3: Meeting to Scope API",
        version="1.0.0",
        description="Multi-agent pipeline converting meeting transcripts into feasibility-checked SOWs, estimates, proposals, and baseline diffs.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def check_internal_api_key(request: Request, call_next):
        expected_key = os.getenv("INTERNAL_API_KEY", "").strip()
        if (
            expected_key
            and request.method != "OPTIONS"
            and request.url.path not in ("/health", "/docs", "/openapi.json", "/redoc")
        ):
            provided = request.headers.get("X-API-Key", "")
            if not hmac.compare_digest(provided, expected_key):
                return JSONResponse(status_code=401, content={"detail": "Unauthorized: invalid or missing X-API-Key"})
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        kb_ok = await ctx.kb_client.health()
        return {
            "status": "ok",
            "service": "meeting-to-scope",
            "provider": ctx.settings.resolve_provider(),
            "kb_api_url": ctx.settings.kb_api_url,
            "kb_reachable": kb_ok,
        }

    @app.get("/transcripts")
    def list_transcripts() -> dict[str, Any]:
        items = []
        for tid, meta in TRANSCRIPT_CATALOG.items():
            txt = load_transcript_text(tid)
            items.append({**meta, "preview": txt[:240]})
        return {"transcripts": items}

    @app.post("/projects/analyze")
    async def analyze(req: AnalyzeRequest) -> dict[str, Any]:
        if req.transcript_id:
            if req.transcript_id not in TRANSCRIPT_CATALOG:
                raise HTTPException(status_code=404, detail=f"Transcript {req.transcript_id} not found")
            meta = TRANSCRIPT_CATALOG[req.transcript_id]
            text = load_transcript_text(req.transcript_id)
            title = req.title or meta["title"]
            tid = req.transcript_id
        elif req.custom_transcript and len(req.custom_transcript.strip()) >= 20:
            text = req.custom_transcript
            title = req.title or f"Custom Scope ({req.project_id})"
            tid = "custom"
        else:
            raise HTTPException(status_code=400, detail="Provide transcript_id or custom_transcript")

        return await run_scope_pipeline(
            project_id=req.project_id,
            title=title,
            transcript_id=tid,
            transcript_text=text,
            store=ctx.store,
            kb_client=ctx.kb_client,
            llm=ctx.llm,
            cfg=ctx.settings,
            hourly_rate=req.hourly_rate,
            provider=req.provider,
            model=req.model,
        )

    @app.get("/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        try:
            return ctx.store.get_project(project_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Project {project_id} not found")

    @app.post("/projects/{project_id}/approve")
    def approve_project(project_id: str, req: ApproveRequest) -> dict[str, Any]:
        try:
            return ctx.store.approve_latest(project_id, approved_by=req.approved_by, note=req.note)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Project {project_id} not found")

    @app.post("/projects/{project_id}/send")
    def send_project(project_id: str) -> dict[str, Any]:
        try:
            return ctx.store.mark_sent(project_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Project {project_id} not found")
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    return app


app = create_app()
