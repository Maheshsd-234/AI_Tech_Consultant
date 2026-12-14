"""Structured Pydantic schemas passed between Task 3's 5 specialized agents."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FeasibilityKind = Literal[
    "existing_configuration",
    "existing_feature_with_limitation",
    "potential_custom_development",
    "needs_clarification",
]


class ExtractedRequirement(BaseModel):
    req_id: str
    description: str
    source_quote: str
    speaker: str = ""
    timestamp: str = ""
    explicit_or_inferred: Literal["explicit", "inferred"] = "explicit"
    status: Literal["confirmed", "unclear", "disputed", "removed"] = "confirmed"
    priority: Literal["must_have", "should_have", "optional"] = "must_have"
    action: Literal["keep", "add", "modify", "remove"] = "keep"
    dependencies: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class TranscriptAnalysisResult(BaseModel):
    project_summary: str
    target_deadline: str | None = None
    budget_note: str | None = None
    requirements: list[ExtractedRequirement]
    client_commitments: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)


class FeasibleRequirement(ExtractedRequirement):
    feasibility: FeasibilityKind = "needs_clarification"
    feasibility_notes: str = ""
    kb_sources: list[dict] = Field(default_factory=list)
    acceptance_criteria: str = ""


class TaskEstimate(BaseModel):
    req_id: str
    task_name: str
    low_hours: float
    likely_hours: float
    high_hours: float
    reasoning: str
    assumptions: str
    dependencies: list[str] = Field(default_factory=list)


class ScopeOfWork(BaseModel):
    project_objective: str
    current_problem: str
    agreed_requirements: list[str]
    proposed_solution: str
    deliverables: list[dict]
    explicit_exclusions: list[str]
    assumptions_and_dependencies: list[str]
    acceptance_criteria: list[dict]
    client_responsibilities: list[str]
    open_questions_and_risks: list[str]


class ScopeDiffItem(BaseModel):
    change_type: Literal["added", "modified", "removed", "out_of_scope"]
    req_id: str
    summary: str
    details: str
    hour_delta_likely: float = 0.0
