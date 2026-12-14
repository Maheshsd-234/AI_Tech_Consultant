"""Orchestrates Task 3's 5-agent pipeline: Analyst -> Feasibility -> Scope -> Estimation -> Proposal."""
from __future__ import annotations

import time
from pathlib import Path

from .agents.estimation_agent import estimate_tasks
from .agents.feasibility_agent import check_feasibility
from .agents.proposal_agent import build_proposal_markdown
from .agents.scope_agent import build_scope_of_work
from .agents.transcript_analyst import analyze_transcript
from .config import ScopeSettings
from .db import ProjectStore
from .kb_client import KnowledgeBrainHTTPClient
from .llm import ScopeLLMClient
from .scope_diff.comparator import compare_against_baseline

TRANSCRIPTS_DIR = Path(__file__).resolve().parents[1] / "transcripts"

TRANSCRIPT_CATALOG: dict[str, dict] = {
    "meeting_a": {
        "transcript_id": "meeting_a",
        "title": "Meeting A — Website Search, Filters & Mobile Improvements",
        "meeting_date": "2026-12-08",
        "project_id": "PRJ-WEB-01",
        "is_followup": False,
        "file": "meeting_a_website_improvements.txt",
    },
    "meeting_b": {
        "transcript_id": "meeting_b",
        "title": "Meeting B — E-Commerce Checkout, Notifications & Payment Gateway",
        "meeting_date": "2026-12-10",
        "project_id": "PRJ-ECOM-02",
        "is_followup": False,
        "file": "meeting_b_ecommerce_workflow.txt",
    },
    "meeting_c": {
        "transcript_id": "meeting_c",
        "title": "Meeting C — Follow-up & Scope Changes (PRJ-WEB-01)",
        "meeting_date": "2026-12-12",
        "project_id": "PRJ-WEB-01",
        "is_followup": True,
        "file": "meeting_c_followup_changes.txt",
    },
}


def load_transcript_text(transcript_id: str) -> str:
    meta = TRANSCRIPT_CATALOG.get(transcript_id)
    if not meta:
        raise KeyError(f"Unknown transcript_id: {transcript_id}")
    return (TRANSCRIPTS_DIR / meta["file"]).read_text(encoding="utf-8")


async def run_scope_pipeline(
    *,
    project_id: str,
    title: str,
    transcript_id: str,
    transcript_text: str,
    store: ProjectStore,
    kb_client: KnowledgeBrainHTTPClient,
    llm: ScopeLLMClient,
    cfg: ScopeSettings,
    hourly_rate: float | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> dict:
    t0 = time.perf_counter()

    analysis, analyst_meta = await analyze_transcript(
        transcript_text, llm, provider=provider, model=model
    )
    feasible_reqs = await check_feasibility(analysis.requirements, kb_client)
    sow = build_scope_of_work(analysis, feasible_reqs)
    estimates, low_h, likely_h, high_h = estimate_tasks(feasible_reqs)
    baseline = store.get_approved_baseline(project_id)
    diffs = (
        compare_against_baseline(
            baseline=baseline,
            new_reqs=feasible_reqs,
            new_estimates=estimates,
            new_deadline=analysis.target_deadline,
        )
        if baseline is not None
        else []
    )
    rate = hourly_rate if hourly_rate is not None else cfg.hourly_rate
    proposal_md = build_proposal_markdown(
        project_id=project_id,
        title=title,
        analysis=analysis,
        reqs=feasible_reqs,
        sow=sow,
        estimates=estimates,
        low_hours=low_h,
        likely_hours=likely_h,
        high_hours=high_h,
        hourly_rate=rate,
        currency=cfg.currency,
        tax_rate=cfg.tax_rate,
        diff=diffs,
    )

    total_ms = int((time.perf_counter() - t0) * 1000)
    payload = {
        "transcript_id": transcript_id,
        "target_deadline": analysis.target_deadline,
        "budget_note": analysis.budget_note,
        "requirements": [r.model_dump() for r in feasible_reqs],
        "scope_of_work": sow.model_dump(),
        "estimates": [e.model_dump() for e in estimates],
        "total_low_hours": low_h,
        "total_likely_hours": likely_h,
        "total_high_hours": high_h,
        "hourly_rate": rate,
        "currency": cfg.currency,
        "proposal_markdown": proposal_md,
        "diff_from_baseline": [d.model_dump() for d in diffs],
        "metrics": {
            "pipeline_latency_ms": total_ms,
            "analyst_cost_usd": analyst_meta.get("cost_usd", 0.0),
            "model": analyst_meta.get("model", "mock"),
        },
    }
    store.save_new_version(project_id, title, transcript_id, payload)
    return store.get_project(project_id)
