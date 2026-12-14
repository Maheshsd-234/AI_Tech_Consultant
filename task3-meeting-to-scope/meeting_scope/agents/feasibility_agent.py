"""Agent 2: Product Feasibility Agent — checks existing capabilities via Task 1's HTTP API."""
from __future__ import annotations

import re

from ..kb_client import KnowledgeBrainHTTPClient
from ..models import ExtractedRequirement, FeasibleRequirement, FeasibilityKind


def _classify_feasibility(req: ExtractedRequirement, kb_answer: str, kb_status: str, kb_ok: bool) -> tuple[FeasibilityKind, str]:
    desc = req.description.lower()
    ans = kb_answer.lower()

    if not kb_ok:
        return (
            "needs_clarification",
            "Knowledge Brain API unavailable — flag for manual product capability check before estimating custom work.",
        )

    # Clear custom / external integrations not supported natively
    if any(k in desc for k in ("ai semantic", "mercadopago", "slack", "webhook", "verified studio", "saved-search", "tax-id", "gst")):
        if "paypal" in desc and "paypal" in ans:
            return "existing_configuration", f"Supported natively per Knowledge Brain: {kb_answer[:220]}"
        if "tax-id" in desc or "gst" in desc:
            return (
                "existing_feature_with_limitation",
                "Transaction History & invoices exist natively, but custom GST/Tax-ID fields on PDF invoices require custom template/backend extension.",
            )
        return (
            "potential_custom_development",
            "No native turnkey support found in Knowledge Brain; requires custom development or third-party integration.",
        )

    if kb_status == "answered":
        if any(k in desc for k in ("slide-out filter drawer", "collapsible")):
            return (
                "existing_feature_with_limitation",
                f"Built-in Mobile & Tablet Settings handle single-column layout, while a collapsible slide-out drawer requires custom CSS/JS. KB note: {kb_answer[:160]}",
            )
        if any(k in ans for k in ("design settings", "sidebar manager", "payment settings", "email templates", "mobile & tablet", "header design")):
            return (
                "existing_configuration",
                f"Achievable via existing product settings (saves custom dev cost): {kb_answer[:220]}",
            )
        return (
            "existing_feature_with_limitation",
            f"Partially supported by existing product documentation: {kb_answer[:220]}",
        )

    return (
        "needs_clarification",
        "Knowledge Brain returned insufficient evidence — confirm with a senior product engineer before committing.",
    )


def _acceptance_for(req: ExtractedRequirement, feasibility: FeasibilityKind) -> str:
    if req.status == "removed":
        return "Removed from active deliverables."
    if feasibility == "existing_configuration":
        return f"Configured in admin settings and verified on staging against '{req.description}'."
    if feasibility == "needs_clarification":
        return f"Pending discovery clarification; define measurable pass/fail criteria before development for '{req.description}'."
    return f"Automated tests and client UAT sign-off pass on staging for '{req.description}'."


async def check_feasibility(
    requirements: list[ExtractedRequirement],
    kb_client: KnowledgeBrainHTTPClient,
) -> list[FeasibleRequirement]:
    out: list[FeasibleRequirement] = []
    for req in requirements:
        if req.status == "removed":
            out.append(
                FeasibleRequirement(
                    **req.model_dump(),
                    feasibility="needs_clarification",
                    feasibility_notes="Feature removed by client in follow-up discussion.",
                    kb_sources=[],
                    acceptance_criteria="Removed from scope.",
                )
            )
            continue

        # Query Task 1 HTTP API
        kb_res = await kb_client.query(f"Does Brilliant Directories support: {req.description}", top_k=4)
        kind, notes = _classify_feasibility(req, kb_res.answer, kb_res.status, kb_res.ok)
        out.append(
            FeasibleRequirement(
                **req.model_dump(),
                feasibility=kind,
                feasibility_notes=notes,
                kb_sources=kb_res.sources[:3],
                acceptance_criteria=_acceptance_for(req, kind),
            )
        )
    return out
