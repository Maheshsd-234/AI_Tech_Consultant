"""Agent 3: Scope Agent — generates the 10-section structured Scope of Work."""
from __future__ import annotations

from ..models import FeasibleRequirement, ScopeOfWork, TranscriptAnalysisResult


def build_scope_of_work(
    analysis: TranscriptAnalysisResult,
    reqs: list[FeasibleRequirement],
) -> ScopeOfWork:
    active = [r for r in reqs if r.status != "removed"]
    unclear = [r for r in active if r.status == "unclear" or r.feasibility == "needs_clarification"]
    removed = [r for r in reqs if r.status == "removed"]

    deliverables = [
        {
            "req_id": r.req_id,
            "deliverable": r.description,
            "approach": r.feasibility.replace("_", " "),
            "status": r.status,
            "source_quote": r.source_quote,
        }
        for r in active
    ]

    exclusions = [
        "Hosting infrastructure migration or third-party SaaS licensing fees",
        "Ongoing post-launch feature development outside the agreed deliverables",
    ]
    for r in removed:
        exclusions.append(f"Excluded per client follow-up: {r.description}")
    for r in unclear:
        exclusions.append(f"Not committed (requires clarification/separate quote): {r.description}")

    assumptions = [
        "Built-in product settings are preferred over custom code wherever Task 1 feasibility confirmed existing configuration.",
        "Client provides timely staging review and required third-party API credentials.",
    ]
    for r in active:
        for dep in r.dependencies:
            assumptions.append(f"{r.req_id} dependency: {dep}")

    acceptance = [
        {
            "req_id": r.req_id,
            "criterion": r.acceptance_criteria,
            "verified_by": "Client UAT + Consultant QA",
        }
        for r in active
    ]

    questions = list(analysis.open_questions)
    for r in unclear:
        questions.append(f"Clarify {r.req_id} ({r.description}) before finalizing timeline.")

    return ScopeOfWork(
        project_objective=analysis.project_summary,
        current_problem="Client reported manual friction, missing configuration, or custom workflow gaps identified in meeting transcripts.",
        agreed_requirements=[f"{r.req_id}: {r.description} [{r.status}]" for r in active],
        proposed_solution=(
            "Deliver confirmed items using native platform configuration first, restricting custom engineering "
            "to requirements verified as custom development or limited features."
        ),
        deliverables=deliverables,
        explicit_exclusions=list(dict.fromkeys(exclusions)),
        assumptions_and_dependencies=list(dict.fromkeys(assumptions)),
        acceptance_criteria=acceptance,
        client_responsibilities=analysis.client_commitments or ["Provide staging feedback and required API keys"],
        open_questions_and_risks=list(dict.fromkeys(questions)),
    )
