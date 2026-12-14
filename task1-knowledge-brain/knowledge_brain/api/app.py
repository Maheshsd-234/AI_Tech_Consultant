"""FastAPI application for Task 1 — The Knowledge Brain."""
from __future__ import annotations

import asyncio
import hmac
import os
import sqlite3
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from ..config import Settings
from ..db import open_db
from ..ingestion.manifest import Manifest
from ..ingestion.scheduler import (
    IngestionRunStore,
    daily_scheduler_loop,
    run_ingestion_cycle,
)
from ..ingestion.store import ArticleStore
from ..llm import LLMClient
from ..multimodal.vision import VisionStore
from ..retrieval.embeddings import MultiEmbedder
from ..retrieval.index import KnowledgeIndex
from ..retrieval.rag import RAGEngine
from .escalations import EscalationStore
from .schemas import (
    EscalationCreate,
    EscalationItem,
    EscalationResolve,
    HealthResponse,
    ImageItem,
    IngestionRunRequest,
    QueryRequest,
    QueryResponse,
    SourceItem,
)


class BrainContainer:
    """Holds initialized SQLite stores and RAG components for dependency injection and testing."""

    def __init__(
        self,
        settings: Settings | None = None,
        conn: sqlite3.Connection | None = None,
        llm: LLMClient | None = None,
        embedder: MultiEmbedder | None = None,
    ):
        self.settings = settings or Settings.from_env()
        self.conn = conn or open_db(self.settings.db_path)
        self.manifest = Manifest(self.conn)
        self.article_store = ArticleStore(self.conn)
        self.vision_store = VisionStore(self.conn, self.settings.images_dir)
        self.llm = llm or LLMClient(self.settings.models)
        self.embedder = embedder or MultiEmbedder(self.settings.models)
        self.index = KnowledgeIndex(self.conn, self.embedder)
        self.rag = RAGEngine(self.index, self.vision_store, self.llm)
        self.escalations = EscalationStore(self.conn)
        self.runs = IngestionRunStore(self.conn)
        self._ingestion_lock = asyncio.Lock()


def create_app(container: BrainContainer | None = None) -> FastAPI:
    brain = container or BrainContainer()
    stop_event = asyncio.Event()
    scheduler_task: asyncio.Task[None] | None = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal scheduler_task
        if brain.settings.daily_schedule_enabled:
            async def _run_scheduled():
                async with brain._ingestion_lock:
                    await run_ingestion_cycle(
                        brain.conn,
                        brain.settings,
                        brain.index,
                        brain.vision_store,
                        brain.llm,
                        limit=None,
                    )

            scheduler_task = asyncio.create_task(
                daily_scheduler_loop(stop_event, brain.settings.daily_interval_hours, _run_scheduled)
            )
        yield
        stop_event.set()
        if scheduler_task is not None:
            scheduler_task.cancel()
            try:
                await scheduler_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="AI Tech Consultant — Task 1: Knowledge Brain API",
        version="1.0.0",
        description=(
            "Shared product knowledge API backed by polite sitemap ingestion, "
            "vision-described screenshots, hybrid SQLite FTS5 + vector retrieval, "
            "grounded citations, and human-expert escalations."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request.state.request_id = rid
        expected_key = os.getenv("INTERNAL_API_KEY", "").strip()
        if (
            expected_key
            and request.method != "OPTIONS"
            and request.url.path not in ("/health", "/docs", "/openapi.json", "/redoc")
        ):
            provided = request.headers.get("X-API-Key", "")
            if not hmac.compare_digest(provided, expected_key):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Unauthorized: invalid or missing X-API-Key", "request_id": rid},
                    headers={"X-Request-ID": rid},
                )
        try:
            response = await call_next(request)
        except Exception as exc:
            return JSONResponse(
                status_code=500,
                content={"detail": f"Internal error: {type(exc).__name__}", "request_id": rid},
                headers={"X-Request-ID": rid},
            )
        response.headers["X-Request-ID"] = rid
        return response

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            provider=brain.settings.models.resolve_llm_provider(),
            embedding_model=brain.embedder.model_name,
            articles_active=brain.article_store.count_active(),
            chunks_indexed=brain.index.count_chunks(),
            expert_records=brain.index.count_expert_records(),
            open_escalations=len(brain.escalations.list(status="open")),
        )

    @app.post("/query", response_model=QueryResponse, tags=["knowledge"])
    async def query_knowledge(req: QueryRequest, request: Request) -> QueryResponse:
        res = await brain.rag.answer(
            req.question,
            top_k=req.top_k,
            mode=req.mode,
            provider=req.provider,
            model=req.model,
            tier=req.tier,
        )
        escalation_id: str | None = None
        if res.needs_human and req.auto_escalate:
            esc = brain.escalations.create(
                question=req.question,
                reason=res.escalation_reason or "Insufficient evidence in knowledge base.",
                evidence=[asdict(s) for s in res.sources],
                requester=req.requester,
            )
            escalation_id = esc.escalation_id

        return QueryResponse(
            answer=res.answer,
            status=res.status,
            sources=[SourceItem(**asdict(s)) for s in res.sources],
            images=[ImageItem(**asdict(im)) for im in res.images],
            confidence=res.confidence,
            needs_human=res.needs_human,
            escalation_id=escalation_id,
            escalation_reason=res.escalation_reason,
            model=res.model,
            provider=res.provider,
            latency_ms=res.latency_ms,
            cost_usd=res.cost_usd,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens,
            request_id=getattr(request.state, "request_id", ""),
        )

    @app.get("/articles", tags=["knowledge"])
    def list_articles(limit: int = 50, q: str = "") -> dict[str, Any]:
        if q.strip():
            like = f"%{q.strip()}%"
            rows = brain.conn.execute(
                "SELECT article_id, url, title, category, folder, lastmod, ingested_at "
                "FROM articles WHERE active=1 AND (title LIKE ? OR category LIKE ? OR folder LIKE ?) "
                "ORDER BY ingested_at DESC LIMIT ?",
                (like, like, like, limit),
            ).fetchall()
        else:
            rows = brain.conn.execute(
                "SELECT article_id, url, title, category, folder, lastmod, ingested_at "
                "FROM articles WHERE active=1 ORDER BY ingested_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return {"articles": [dict(r) for r in rows], "total_active": brain.article_store.count_active()}

    @app.get("/images/{image_id}", tags=["knowledge"])
    def get_image(image_id: str):
        found = brain.vision_store.get_image_file(image_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Image not cached locally")
        path, mime = found
        return FileResponse(path, media_type=mime)

    @app.post("/ingestion/run", tags=["ingestion"])
    async def trigger_ingestion(req: IngestionRunRequest) -> dict[str, Any]:
        if brain._ingestion_lock.locked():
            raise HTTPException(status_code=409, detail="An ingestion job is already running.")
        async with brain._ingestion_lock:
            report = await run_ingestion_cycle(
                brain.conn,
                brain.settings,
                brain.index,
                brain.vision_store,
                brain.llm,
                limit=req.limit,
                force_sync=req.force_sync,
                describe_images=req.describe_images,
            )
            return {"report": asdict(report), "manifest": brain.manifest.counts()}

    @app.get("/ingestion/status", tags=["ingestion"])
    def ingestion_status() -> dict[str, Any]:
        return {
            "running": brain._ingestion_lock.locked(),
            "manifest": brain.manifest.counts(),
            "articles_active": brain.article_store.count_active(),
            "chunks_indexed": brain.index.count_chunks(),
            "recent_runs": brain.runs.latest(limit=10),
        }

    @app.get("/escalations", response_model=list[EscalationItem], tags=["escalations"])
    def list_escalations(status: str | None = None) -> list[EscalationItem]:
        return [EscalationItem(**asdict(e)) for e in brain.escalations.list(status=status)]

    @app.post("/escalations", response_model=EscalationItem, status_code=201, tags=["escalations"])
    def create_escalation(req: EscalationCreate) -> EscalationItem:
        rec = brain.escalations.create(
            question=req.question,
            reason=req.reason,
            evidence=req.evidence,
            requester=req.requester,
        )
        return EscalationItem(**asdict(rec))

    @app.post("/escalations/{escalation_id}/resolve", response_model=EscalationItem, tags=["escalations"])
    async def resolve_escalation(escalation_id: str, req: EscalationResolve) -> EscalationItem:
        try:
            rec = await brain.escalations.resolve(
                escalation_id,
                expert_answer=req.expert_answer,
                approved_by=req.approved_by,
                evidence_urls=req.evidence_urls,
                scope_note=req.scope_note,
                expires_at=req.expires_at,
                index=brain.index,
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Escalation {escalation_id} not found")
        return EscalationItem(**asdict(rec))

    return app


# Module-level ASGI entrypoint: `uvicorn knowledge_brain.api.app:app`
app = create_app()
