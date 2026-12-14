"""Agent 5: Proposal & Review Agent — produces consistent client-ready proposal markdown."""
from __future__ import annotations

from ..models import FeasibleRequirement, ScopeDiffItem, ScopeOfWork, TaskEstimate, TranscriptAnalysisResult


def build_proposal_markdown(
    *,
    project_id: str,
    title: str,
    analysis: TranscriptAnalysisResult,
    reqs: list[FeasibleRequirement],
    sow: ScopeOfWork,
    estimates: list[TaskEstimate],
    low_hours: float,
    likely_hours: float,
    high_hours: float,
    hourly_rate: float,
    currency: str = "USD",
    tax_rate: float = 0.0,
    diff: list[ScopeDiffItem] | None = None,
) -> str:
    subtotal_likely = likely_hours * hourly_rate
    subtotal_low = low_hours * hourly_rate
    subtotal_high = high_hours * hourly_rate
    tax_likely = subtotal_likely * tax_rate
    total_likely = subtotal_likely + tax_likely

    lines: list[str] = [
        f"# Client Proposal: {title} ({project_id})",
        f"> **Status:** DRAFT — Requires human consultant approval before sending.",
        "",
        "## 1. Executive Summary",
        sow.project_objective,
        "",
    ]
    if analysis.target_deadline:
        lines.append(f"- **Target Delivery Date:** {analysis.target_deadline}")
    if analysis.budget_note:
        lines.append(f"- **Client Budget Note:** {analysis.budget_note}")

    lines.extend(["", "## 2. Feasibility & Cost-Saving Highlights (Verified via Knowledge Brain)"])
    for r in reqs:
        if r.status == "removed":
            continue
        lines.append(f"- **{r.req_id}** ({r.feasibility.replace('_', ' ')}): {r.description} — {r.feasibility_notes}")

    lines.extend(["", "## 3. Deliverables & Acceptance Criteria"])
    for ac in sow.acceptance_criteria:
        lines.append(f"- **{ac['req_id']}**: {ac['criterion']}")

    lines.extend(
        [
            "",
            "## 4. Effort & Pricing Estimate (Configurable Rate)",
            f"- **Rate:** {currency} {hourly_rate:,.2f}/hr · **Tax:** {tax_rate * 100:.1f}%",
            f"- **Hours Range:** {low_hours}h (Low) / **{likely_hours}h (Likely)** / {high_hours}h (High)",
            f"- **Estimated Subtotal Range:** {currency} {subtotal_low:,.2f} – {currency} {subtotal_high:,.2f}",
            f"- **Likely Total (incl. tax):** **{currency} {total_likely:,.2f}**",
            "",
            "| Req | Task | Low | Likely | High |",
            "|---|---|---:|---:|---:|",
        ]
    )
    for t in estimates:
        lines.append(f"| {t.req_id} | {t.task_name} | {t.low_hours}h | {t.likely_hours}h | {t.high_hours}h |")

    if diff:
        lines.extend(["", "## 5. Changes vs Approved Baseline"])
        for d in diff:
            lines.append(f"- **[{d.change_type.upper()}] {d.req_id}**: {d.summary} ({d.hour_delta_likely:+.1f}h) — {d.details}")

    lines.extend(["", "## 6. Exclusions, Assumptions & Open Questions"])
    for ex in sow.explicit_exclusions:
        lines.append(f"- **Exclusion:** {ex}")
    for cr in sow.client_responsibilities:
        lines.append(f"- **Client Responsibility:** {cr}")
    for q in sow.open_questions_and_risks:
        lines.append(f"- **Open Question / Risk:** {q}")

    lines.extend(
        [
            "",
            "## 7. Approval & Next Steps",
            "Estimate hours are subject to confirmation of open questions above. Work begins upon written sign-off.",
        ]
    )
    return "\n".join(lines)
