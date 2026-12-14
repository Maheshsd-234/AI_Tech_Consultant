"""Typed Pydantic API contracts for the Knowledge Brain HTTP service."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000, description="User or downstream agent question.")
    top_k: int = Field(default=5, ge=1, le=15)
    mode: Literal["hybrid", "semantic", "keyword"] = "hybrid"
    provider: str | None = Field(default=None, description="Optional override: anthropic | gemini | groq | mock")
    model: str | None = Field(default=None, description="Optional model name override.")
    tier: Literal["fast", "smart"] = "fast"
    auto_escalate: bool = Field(
        default=False,
        description="When true and evidence is insufficient, automatically open a human escalation task.",
    )
    requester: str = Field(default="api", description="Caller tag (e.g. inbox-agent, scope-agent, knowledge-chat).")


class SourceItem(BaseModel):
    title: str
    url: str
    heading: str
    relevance: float
    snippet: str
    source_kind: str = "article"


class ImageItem(BaseModel):
    image_id: str
    url: str
    local_url: str | None = None
    description: str
    uncertain: bool
    article_id: str


class QueryResponse(BaseModel):
    answer: str
    status: Literal["answered", "insufficient_evidence"]
    sources: list[SourceItem]
    images: list[ImageItem]
    confidence: float
    needs_human: bool
    escalation_id: str | None = None
    escalation_reason: str | None = None
    model: str = ""
    provider: str = ""
    latency_ms: int = 0
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    request_id: str = ""


class IngestionRunRequest(BaseModel):
    limit: int | None = Field(default=20, ge=1, le=5000, description="Max pages to fetch in this run (None = all).")
    force_sync: bool = False
    describe_images: bool = True


class EscalationCreate(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    reason: str = Field(default="Insufficient evidence in help center.")
    evidence: list[dict] = Field(default_factory=list)
    requester: str = "knowledge_chat"


class EscalationResolve(BaseModel):
    expert_answer: str = Field(..., min_length=3, max_length=8000)
    approved_by: str = Field(..., min_length=1, max_length=120)
    evidence_urls: list[str] = Field(default_factory=list)
    scope_note: str = Field(default="general", description="e.g. general | customer-specific | temporary")
    expires_at: str | None = Field(default=None, description="Optional ISO-8601 expiration timestamp.")


class EscalationItem(BaseModel):
    escalation_id: str
    question: str
    reason: str
    evidence: list[dict]
    requester: str
    status: str
    expert_answer: str | None = None
    evidence_urls: list[str] = Field(default_factory=list)
    approved_by: str | None = None
    scope_note: str = "general"
    expires_at: str | None = None
    knowledge_id: str | None = None
    created_at: str
    resolved_at: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str = "knowledge-brain"
    provider: str
    embedding_model: str
    articles_active: int
    chunks_indexed: int
    expert_records: int
    open_escalations: int
