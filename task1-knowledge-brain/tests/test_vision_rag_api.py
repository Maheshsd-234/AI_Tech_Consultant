"""Tests for vision extraction, hybrid retrieval, grounded RAG, escalations, and FastAPI endpoints."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from knowledge_brain.api.app import BrainContainer, create_app
from knowledge_brain.config import CrawlConfig, ModelConfig, Settings
from knowledge_brain.db import open_db
from knowledge_brain.ingestion.parser import parse_article
from knowledge_brain.ingestion.scheduler import run_ingestion_cycle
from knowledge_brain.llm import LLMClient
from knowledge_brain.multimodal.vision import VisionStore
from knowledge_brain.retrieval.embeddings import MultiEmbedder
from knowledge_brain.retrieval.index import KnowledgeIndex
from knowledge_brain.retrieval.rag import RAGEngine

FIX = Path(__file__).parent / "fixtures"
CANCELLATIONS_URL = (
    "https://support.brilliantdirectories.com/support/solutions/articles/"
    "12000034561-cancellations-from-member-s-perspective"
)


def _mock_container(tmp_path: Path, llm_handler=None) -> BrainContainer:
    cfg = Settings(
        db_path=str(tmp_path / "kb.sqlite3"),
        images_dir=str(tmp_path / "images"),
        crawl=CrawlConfig(min_delay_s=0.0, respect_robots=False),
        models=ModelConfig(llm_provider="mock", vision_provider="mock", embedding_provider="local_tfidf"),
    )
    conn = open_db(cfg.db_path)
    llm = LLMClient(cfg.models, http_client=httpx.AsyncClient(transport=httpx.MockTransport(llm_handler)) if llm_handler else None)
    embedder = MultiEmbedder(cfg.models)
    return BrainContainer(settings=cfg, conn=conn, llm=llm, embedder=embedder)


async def test_vision_describes_screenshot_and_makes_ui_label_searchable(tmp_path: Path):
    html = (FIX / "article_cancellations.html").read_text(encoding="utf-8")
    article = parse_article(html, CANCELLATIONS_URL)

    def img_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "image/png"}, content=b"\x89PNG\r\n\x1a\nfakeimg")

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        payload = {
            "summary": "Screenshot of the Close My Account confirmation modal.",
            "ui_elements": ["Confirm Permanent Closure button", "Export Invoices link"],
            "steps_shown": ["Click Confirm Permanent Closure button"],
            "uncertain": False,
            "uncertainty_note": "",
        }
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 30},
            },
        )

    models = ModelConfig(
        llm_provider="gemini",
        vision_provider="gemini",
        embedding_provider="local_tfidf",
        gemini_api_key="test-key",
    )
    conn = open_db(tmp_path / "kb.sqlite3")
    vision = VisionStore(conn, tmp_path / "images")
    llm = LLMClient(models, http_client=httpx.AsyncClient(transport=httpx.MockTransport(gemini_handler)))
    img_client = httpx.AsyncClient(transport=httpx.MockTransport(img_handler))

    descriptions = await vision.process_article_images(article, llm, http_client=img_client)
    assert len(descriptions) == 3
    assert any("Confirm Permanent Closure button" in d for d in descriptions.values())

    index = KnowledgeIndex(conn, MultiEmbedder(models))
    await index.index_article(article, descriptions=descriptions)

    hits = await index.search("Confirm Permanent Closure button", mode="hybrid", top_k=3)
    assert hits and hits[0].article_id == "12000034561"


async def test_hybrid_search_and_deactivation_removes_deleted_article(tmp_path: Path):
    brain = _mock_container(tmp_path)
    article = parse_article((FIX / "article_cancellations.html").read_text(encoding="utf-8"), CANCELLATIONS_URL)
    brain.article_store.upsert(article)
    await brain.index.index_article(article)

    kw_hits = await brain.index.search("member cancellation email", mode="keyword", top_k=3)
    sem_hits = await brain.index.search("member cancellation email", mode="semantic", top_k=3)
    hyb_hits = await brain.index.search("member cancellation email", mode="hybrid", top_k=3)
    assert kw_hits and sem_hits and hyb_hits

    brain.index.deactivate_article(article.article_id)
    assert await brain.index.search("member cancellation email", mode="hybrid", top_k=3) == []


async def test_rag_abstains_on_unknown_question_and_resolves_via_escalation(tmp_path: Path):
    brain = _mock_container(tmp_path)
    article = parse_article((FIX / "article_cancellations.html").read_text(encoding="utf-8"), CANCELLATIONS_URL)
    brain.article_store.upsert(article)
    await brain.index.index_article(article)

    res_unknown = await brain.rag.answer("What is the quantum encryption algorithm for hardware tokens?")
    assert res_unknown.status == "insufficient_evidence"
    assert res_unknown.needs_human is True

    esc = brain.escalations.create(
        question="Does Brilliant Directories support SSO via Okta SAML?",
        reason="No article found",
    )
    await brain.escalations.resolve(
        esc.escalation_id,
        expert_answer="Yes, enterprise plans can configure Okta SAML SSO via the SSO Add-on settings.",
        approved_by="senior-engineer",
        evidence_urls=["https://support.brilliantdirectories.com/support/solutions/articles/12000099999-sso"],
        index=brain.index,
    )
    hits = await brain.index.search("Okta SAML SSO enterprise", mode="hybrid", top_k=3)
    assert any(h.source_kind == "expert" for h in hits)


def test_fastapi_endpoints_query_and_escalation_flow(tmp_path: Path):
    brain = _mock_container(tmp_path)
    article = parse_article((FIX / "article_cancellations.html").read_text(encoding="utf-8"), CANCELLATIONS_URL)
    brain.article_store.upsert(article)

    import asyncio

    asyncio.run(brain.index.index_article(article))

    app = create_app(brain)
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["articles_active"] == 1

    q = client.post("/query", json={"question": "How does a member cancel their account?", "mode": "hybrid"})
    assert q.status_code == 200
    body = q.json()
    assert body["status"] == "answered"
    assert body["sources"]
    assert q.headers.get("X-Request-ID")

    q2 = client.post(
        "/query",
        json={"question": "What is the price of a Mars satellite uplink?", "auto_escalate": True},
    )
    assert q2.status_code == 200
    b2 = q2.json()
    assert b2["status"] == "insufficient_evidence"
    assert b2["needs_human"] is True
    assert b2["escalation_id"] is not None

    r = client.post(
        f"/escalations/{b2['escalation_id']}/resolve",
        json={
            "expert_answer": "We do not offer satellite uplinks.",
            "approved_by": "support-lead",
        },
    )
    assert r.status_code == 200
    assert r.json()["status"] == "resolved"


async def test_incremental_ingestion_cycle_adds_and_removes_articles(tmp_path: Path):
    html = (FIX / "article_cancellations.html").read_text(encoding="utf-8")
    sitemap_v1 = f"""<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>{CANCELLATIONS_URL}</loc><lastmod>2026-06-02</lastmod></url>
    </urlset>"""
    sitemap_v2 = """<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    </urlset>"""

    state = {"sitemap": sitemap_v1}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("sitemap.xml"):
            return httpx.Response(200, text=state["sitemap"])
        if "12000034561" in request.url.path:
            return httpx.Response(200, text=html)
        return httpx.Response(404)

    brain = _mock_container(tmp_path)
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    rep1 = await run_ingestion_cycle(
        brain.conn, brain.settings, brain.index, brain.vision_store, brain.llm,
        describe_images=False, http_client=http_client,
    )
    assert rep1.status == "completed" and rep1.added == 1 and rep1.chunks_indexed >= 1
    assert brain.article_store.count_active() == 1

    # Remove article from sitemap and force sync (100% removal of 1 page < threshold 10)
    state["sitemap"] = sitemap_v2
    rep2 = await run_ingestion_cycle(
        brain.conn, brain.settings, brain.index, brain.vision_store, brain.llm,
        force_sync=True, describe_images=False, http_client=http_client,
    )
    assert rep2.removed == 1
    assert brain.article_store.count_active() == 0
    assert brain.index.count_chunks() == 0
