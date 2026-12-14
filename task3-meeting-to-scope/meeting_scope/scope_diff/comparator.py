"""Scope Diff Comparator: compares a follow-up meeting strictly against the APPROVED baseline."""
from __future__ import annotations

import re

from ..models import FeasibleRequirement, ScopeDiffItem, TaskEstimate

_WORD_RE = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text.lower()) if len(w) > 2}


def _best_baseline_match(req: FeasibleRequirement, baseline_reqs: list[dict]) -> dict | None:
    r_tok = _tokens(req.description)
    best: dict | None = None
    best_score = 0.0
    for b in baseline_reqs:
        b_tok = _tokens(str(b.get("description", "")))
        if not r_tok or not b_tok:
            continue
        jaccard = len(r_tok & b_tok) / len(r_tok | b_tok)
        if jaccard > best_score:
            best_score = jaccard
            best = b
    # Also check specific domain keywords so "AI semantic search" matches "AI semantic..." and "mobile" matches "mobile"
    if best_score >= 0.25:
        return best
    for b in baseline_reqs:
        b_desc = str(b.get("description", "")).lower()
        r_desc = req.description.lower()
        if ("mobile" in r_desc and "mobile" in b_desc) or ("ai semantic" in r_desc and "ai semantic" in b_desc):
            return b
    return None


def _hours_for_req(req_id: str, estimates: list[dict] | list[TaskEstimate]) -> float:
    total = 0.0
    for e in estimates:
        eid = e["req_id"] if isinstance(e, dict) else e.req_id
        hrs = float(e["likely_hours"] if isinstance(e, dict) else e.likely_hours)
        if eid == req_id:
            total += hrs
    return round(total, 1)


def compare_against_baseline(
    *,
    baseline: dict,
    new_reqs: list[FeasibleRequirement],
    new_estimates: list[TaskEstimate],
    new_deadline: str | None = None,
) -> list[ScopeDiffItem]:
    """Compare follow-up requirements & timeline against the approved baseline version."""
    base_reqs: list[dict] = baseline.get("requirements", [])
    base_ests: list[dict] = baseline.get("estimates", [])
    matched_base_ids: set[str] = set()
    diffs: list[ScopeDiffItem] = []

    for r in new_reqs:
        match = _best_baseline_match(r, base_reqs)
        if r.action == "remove" or r.status == "removed":
            target_id = match["req_id"] if match else r.req_id
            if match:
                matched_base_ids.add(match["req_id"])
            saved_hrs = _hours_for_req(target_id, base_ests) if match else 0.0
            diffs.append(
                ScopeDiffItem(
                    change_type="removed",
                    req_id=target_id,
                    summary=f"Removed: {r.description}",
                    details="Client dropped this requirement in the follow-up meeting. Remove from deliverables & quote.",
                    hour_delta_likely=-saved_hrs,
                )
            )
        elif match is not None and r.action == "modify":
            matched_base_ids.add(match["req_id"])
            old_hrs = _hours_for_req(match["req_id"], base_ests)
            new_hrs = _hours_for_req(r.req_id, new_estimates)
            diffs.append(
                ScopeDiffItem(
                    change_type="modified",
                    req_id=r.req_id,
                    summary=f"Modified (was {match['req_id']}): {r.description}",
                    details=f"Replaced baseline '{match['description']}'. Re-estimated delta: {new_hrs - old_hrs:+.1f}h.",
                    hour_delta_likely=round(new_hrs - old_hrs, 1),
                )
            )
        elif match is None:
            # New request not present in approved baseline -> flag out_of_scope for extra quotation!
            extra_hrs = _hours_for_req(r.req_id, new_estimates)
            diffs.append(
                ScopeDiffItem(
                    change_type="out_of_scope",
                    req_id=r.req_id,
                    summary=f"Out-of-scope addition: {r.description}",
                    details="Not in approved baseline — flag for separate quotation / change-order approval.",
                    hour_delta_likely=extra_hrs,
                )
            )
        else:
            matched_base_ids.add(match["req_id"])

    # Check if timeline changed vs baseline
    old_deadline = baseline.get("target_deadline")
    if new_deadline and old_deadline and new_deadline.lower() != str(old_deadline).lower():
        diffs.append(
            ScopeDiffItem(
                change_type="modified",
                req_id="TIMELINE",
                summary=f"Target delivery date moved: {old_deadline} → {new_deadline}",
                details="Expedited delivery window introduces schedule risk unless out-of-scope items are deferred.",
                hour_delta_likely=0.0,
            )
        )

    return diffs
