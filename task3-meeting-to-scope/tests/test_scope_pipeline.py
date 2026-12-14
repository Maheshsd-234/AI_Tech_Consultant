"""Tests for Task 3: staged transcript chunking, Task 1 feasibility checks, estimation, baseline diff, and approval gate."""
from __future__ import annotations

import json
import httpx
from fastapi.testclient import TestClient

from meeting_scope.agents.transcript_analyst import chunk_transcript
from meeting_scope.api.app import ScopeContainer, create_app
from meeting_scope.config import ScopeSettings
from meeting_scope.db import open_scope_db
from meeting_scope.kb_client import KnowledgeBrainHTTPClient
from meeting_scope.llm import ScopeLLMClient


def _mock_kb_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/health"):
        return httpx.Response(200, json={"status": "ok"})
    body = json.loads(request.content.decode("utf-8"))
    q = body.get("question", "").lower()
    if "logo" in q or "search" in q or "paypal" in q or "cancellation" in q or "mobile" in q:
        return httpx.Response(
            200,
            json={
                "status": "answered",
                "answer": "Configure via Design Settings, Sidebar Manager, Payment Settings, or Email Templates.",
                "sources": [{"title": "BD Guide", "url": "https://support.brilliantdirectories.com/1"}],
                "confidence": 0.9,
                "needs_human": False,
            },
        )
    return httpx.Response(
        200,
        json={
            "status": "insufficient_evidence",
            "answer": "Not covered in docs.",
            "sources": [],
            "confidence": 0.1,
            "needs_human": True,
        },
    )


def _make_container(kb_handler=_mock_kb_handler) -> ScopeContainer:
    cfg = ScopeSettings(db_path=":memory:", llm_provider="mock")
    conn = open_scope_db(":memory:")
    kb = KnowledgeBrainHTTPClient(
        "http://127.0.0.1:8001",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(kb_handler)),
    )
    llm = ScopeLLMClient(cfg)
    return ScopeContainer(settings=cfg, conn=conn, kb_client=kb, llm=llm)


def test_long_transcript_chunking_preserves_speaker_overlap():
    turns = "\n".join(f"[00:0{i}:00] Client: Requirement detail line {i} " + ("word " * 30) for i in range(10))
    chunks = chunk_transcript(turns, max_chars=700, overlap_turns=1)
    assert len(chunks) >= 3
    # Last line of chunk 0 should repeat as first line of chunk 1
    assert chunks[0].splitlines()[-1] == chunks[1].splitlines()[0]


def test_meeting_a_approve_then_meeting_c_diff_and_send_gate():
    app = create_app(_make_container())
    client = TestClient(app)

    res_a = client.post("/projects/analyze", json={"transcript_id": "meeting_a", "project_id": "PRJ-WEB-01"})
    assert res_a.status_code == 200
    proj_a = res_a.json()
    v1 = proj_a["latest_version"]
    assert v1["status"] == "draft"
    assert len(v1["requirements"]) >= 3
    assert any(r["feasibility"] == "existing_configuration" for r in v1["requirements"])

    blocked_send = client.post("/projects/PRJ-WEB-01/send")
    assert blocked_send.status_code == 409

    approved = client.post("/projects/PRJ-WEB-01/approve", json={"approved_by": "Lead Consultant"})
    assert approved.status_code == 200
    assert approved.json()["approved_version"] == 1

    res_c = client.post("/projects/analyze", json={"transcript_id": "meeting_c", "project_id": "PRJ-WEB-01"})
    assert res_c.status_code == 200
    v2 = res_c.json()["latest_version"]
    assert v2["version"] == 2
    diff_types = {d["change_type"] for d in v2["diff_from_baseline"]}
    assert "removed" in diff_types
    assert "modified" in diff_types
    assert "out_of_scope" in diff_types

    client.post("/projects/PRJ-WEB-01/approve", json={"approved_by": "Lead Consultant"})
    sent = client.post("/projects/PRJ-WEB-01/send")
    assert sent.status_code == 200
    assert sent.json()["latest_version"]["status"] == "sent"


def test_meeting_b_and_unavailable_kb_graceful_fallback():
    def down_kb(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    app = create_app(_make_container(down_kb))
    client = TestClient(app)

    res_b = client.post("/projects/analyze", json={"transcript_id": "meeting_b", "project_id": "PRJ-ECOM-02"})
    assert res_b.status_code == 200
    v1 = res_b.json()["latest_version"]
    assert len(v1["requirements"]) >= 4
    # When KB is down, configurable items fall back safely to needs_clarification
    assert any(r["feasibility"] == "needs_clarification" for r in v1["requirements"])
