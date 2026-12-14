"""Agent 4: Estimation Agent — produces Low / Likely / High engineering task breakdowns."""
from __future__ import annotations

from ..models import FeasibleRequirement, TaskEstimate


def estimate_tasks(reqs: list[FeasibleRequirement]) -> tuple[list[TaskEstimate], float, float, float]:
    """Break active requirements into tasks with realistic 3-point hour estimates and uncertainty."""
    tasks: list[TaskEstimate] = []
    for r in reqs:
        if r.status == "removed":
            continue

        if r.feasibility == "existing_configuration":
            tasks.append(
                TaskEstimate(
                    req_id=r.req_id,
                    task_name=f"Configure & verify native settings: {r.description[:60]}",
                    low_hours=1.5,
                    likely_hours=2.5,
                    high_hours=4.0,
                    reasoning="Achievable via existing admin settings confirmed in Knowledge Brain (no custom backend code).",
                    assumptions="Client supplies any required credentials (e.g. Google Maps / payment keys).",
                    dependencies=r.dependencies,
                )
            )
        elif r.feasibility == "existing_feature_with_limitation":
            tasks.extend(
                [
                    TaskEstimate(
                        req_id=r.req_id,
                        task_name=f"Configure baseline + design custom extension: {r.description[:52]}",
                        low_hours=3.0,
                        likely_hours=5.0,
                        high_hours=8.0,
                        reasoning="Uses built-in feature foundation plus targeted UI/backend extension.",
                        assumptions="Core data schema supports the extended fields.",
                        dependencies=r.dependencies,
                    ),
                    TaskEstimate(
                        req_id=r.req_id,
                        task_name=f"QA & cross-device testing: {r.description[:55]}",
                        low_hours=1.5,
                        likely_hours=2.5,
                        high_hours=4.0,
                        reasoning="Verify desktop/mobile layout and regression coverage.",
                        assumptions="Staging environment matches production theme.",
                    ),
                ]
            )
        elif r.feasibility == "potential_custom_development":
            is_unclear = r.status == "unclear"
            tasks.extend(
                [
                    TaskEstimate(
                        req_id=r.req_id,
                        task_name=f"Technical discovery & design: {r.description[:52]}",
                        low_hours=2.0,
                        likely_hours=3.5 if is_unclear else 2.5,
                        high_hours=6.0 if is_unclear else 4.0,
                        reasoning="Define API contracts, edge cases, and acceptance criteria.",
                        assumptions="Requires client sign-off before coding.",
                        dependencies=r.dependencies,
                    ),
                    TaskEstimate(
                        req_id=r.req_id,
                        task_name=f"Backend & integration build: {r.description[:52]}",
                        low_hours=6.0,
                        likely_hours=10.0,
                        high_hours=16.0,
                        reasoning="Custom endpoint, business logic, and error handling.",
                        assumptions="Third-party sandbox/API documentation is stable.",
                        dependencies=r.dependencies,
                    ),
                    TaskEstimate(
                        req_id=r.req_id,
                        task_name=f"Frontend UI & automated/UAT testing: {r.description[:46]}",
                        low_hours=4.0,
                        likely_hours=6.0,
                        high_hours=10.0,
                        reasoning="UI integration, automated tests, and staging UAT.",
                        assumptions="Follows existing design system.",
                    ),
                ]
            )
        else:  # needs_clarification
            tasks.append(
                TaskEstimate(
                    req_id=r.req_id,
                    task_name=f"Discovery spike (unconfirmed): {r.description[:52]}",
                    low_hours=1.0,
                    likely_hours=2.0,
                    high_hours=4.0,
                    reasoning="Insufficient KB evidence or unclear client spec — timeboxed investigation only.",
                    assumptions="Implementation hours will be quoted separately after discovery.",
                    dependencies=r.dependencies,
                )
            )

    low_total = round(sum(t.low_hours for t in tasks), 1)
    likely_total = round(sum(t.likely_hours for t in tasks), 1)
    high_total = round(sum(t.high_hours for t in tasks), 1)
    return tasks, low_total, likely_total, high_total
