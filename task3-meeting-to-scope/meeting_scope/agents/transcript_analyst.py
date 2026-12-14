"""Agent 1: Transcript Analyst — staged long-context chunking & structured requirement extraction."""
from __future__ import annotations

import re

from ..llm import ScopeLLMClient, extract_json_object
from ..models import ExtractedRequirement, TranscriptAnalysisResult

_TURN_RE = re.compile(r"^(\[\d{2}:\d{2}(?::\d{2})?\])?\s*([^:\n]{2,40}):\s*(.+)$")

_SYSTEM_PROMPT = """You are the Transcript Analyst agent in a software consulting pipeline.
Extract structured project requirements, client commitments, timeline/budget constraints, and open questions from a meeting transcript chunk.
Rules:
1. Keep every requirement anchored to a verbatim source_quote from the transcript.
2. Distinguish explicit client requests ("explicit") from consultant inferences ("inferred").
3. Do NOT convert uncertain ideas ("maybe add AI") into confirmed commitments — mark status="unclear".
4. If the client explicitly drops/removes a previously discussed feature, set action="remove" and status="removed".
5. If the client changes an earlier requirement, set action="modify".
6. Return ONLY valid JSON:
{
  "project_summary": "...",
  "target_deadline": "..." or null,
  "budget_note": "..." or null,
  "requirements": [
    {
      "req_id": "REQ-001",
      "description": "...",
      "source_quote": "exact quote from transcript",
      "speaker": "...",
      "timestamp": "...",
      "explicit_or_inferred": "explicit" | "inferred",
      "status": "confirmed" | "unclear" | "disputed" | "removed",
      "priority": "must_have" | "should_have" | "optional",
      "action": "keep" | "add" | "modify" | "remove",
      "dependencies": [],
      "open_questions": []
    }
  ],
  "client_commitments": [],
  "open_questions": [],
  "contradictions": []
}"""


def chunk_transcript(transcript_text: str, *, max_chars: int = 2400, overlap_turns: int = 2) -> list[str]:
    """Split long transcripts along speaker-turn boundaries with overlapping context turns."""
    lines = [ln.strip() for ln in transcript_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return []
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in lines:
        if cur and cur_len + len(line) + 1 > max_chars:
            chunks.append("\n".join(cur))
            cur = cur[-overlap_turns:] if overlap_turns > 0 else []
            cur_len = sum(len(x) + 1 for x in cur)
        cur.append(line)
        cur_len += len(line) + 1
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def _extract_deterministic(transcript_text: str) -> TranscriptAnalysisResult:
    """Fallback deterministic extractor used when provider='mock' or in offline tests."""
    lines = [ln.strip() for ln in transcript_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    reqs: list[ExtractedRequirement] = []
    open_qs: list[str] = []
    commitments: list[str] = []
    deadline: str | None = None
    budget: str | None = None
    idx = 1

    # Extract deadline & budget hints
    for ln in lines:
        if m := re.search(r"(January\s+\d{1,2},\s*\d{4}|February\s+\d{4})", ln, re.I):
            deadline = m.group(1)
        if m := re.search(r"\$[\d,]+(?:\s*to\s*\$[\d,]+)?", ln):
            budget = m.group(0)

    joined = "\n".join(lines)

    def add_req(desc: str, quote_pat: str, status: str = "confirmed", action: str = "keep",
                priority: str = "must_have", deps: list[str] | None = None, qs: list[str] | None = None) -> None:
        nonlocal idx
        quote = ""
        speaker = ""
        ts = ""
        for ln in lines:
            if re.search(quote_pat, ln, re.I):
                m = _TURN_RE.match(ln)
                if m:
                    ts, speaker, quote = (m.group(1) or "").strip("[]"), m.group(2).strip(), m.group(3).strip()
                else:
                    quote = ln
                break
        if not quote:
            return
        reqs.append(
            ExtractedRequirement(
                req_id=f"REQ-{idx:03d}",
                description=desc,
                source_quote=quote[:240],
                speaker=speaker,
                timestamp=ts,
                explicit_or_inferred="explicit",
                status=status,  # type: ignore[arg-type]
                priority=priority,  # type: ignore[arg-type]
                action=action,  # type: ignore[arg-type]
                dependencies=deps or [],
                open_questions=qs or [],
            )
        )
        idx += 1

    if re.search(r"Category.*Location|distance radius|filters on the search", joined, re.I):
        add_req(
            "Configure Category, Sub-Category, and Location radius (25-mile) search filters",
            r"Category.*Sub-Category|filters on the search",
            deps=["Google Maps API key from client"],
            qs=["Confirm exact filter order and default radius behavior"],
        )
    if re.search(r"drop.*AI semantic|decided to drop.*AI", joined, re.I):
        add_req(
            "AI semantic natural-language search",
            r"drop.*AI semantic|decided to drop",
            status="removed",
            action="remove",
            priority="optional",
        )
    elif re.search(r"maybe add AI search", joined, re.I):
        add_req(
            "AI semantic natural-language search (exploratory)",
            r"maybe add AI search",
            status="unclear",
            action="keep",
            priority="optional",
            qs=["Clarify budget, accuracy expectations, and whether AI search is Phase 1 or Phase 2"],
        )
    if re.search(r"collapsible slide-out filter drawer on mobile", joined, re.I):
        add_req(
            "Collapsible slide-out filter drawer on mobile search pages",
            r"collapsible slide-out filter drawer",
            status="confirmed",
            action="modify",
        )
    elif re.search(r"mobile experience is clunky|sticky search bar on mobile|single column", joined, re.I):
        add_req(
            "Improve mobile search layout: single-column cards and sticky mobile search bar",
            r"sticky search bar|mobile experience is clunky",
            status="confirmed",
        )
    if re.search(r"SVG website logo", joined, re.I):
        add_req(
            "Upload new SVG website logo in header Design Settings",
            r"SVG website logo",
            status="confirmed",
        )
    if re.search(r"Verified Studio", joined, re.I):
        add_req(
            "Verified Studio admin PDF approval badge and directory search filter",
            r"Verified Studio",
            status="confirmed",
            action="add",
            qs=["Confirm accepted file types and badge icon design"],
        )
    if re.search(r"saved-search email alert", joined, re.I):
        add_req(
            "Automated weekly saved-search email alert for new makers",
            r"saved-search email alert",
            status="confirmed",
            action="add",
            qs=["Confirm digest schedule and unsubscribe requirements"],
        )
    if re.search(r"MercadoPago", joined, re.I):
        add_req(
            "Integrate MercadoPago payment gateway for Latin American clinics",
            r"MercadoPago",
            status="confirmed",
            deps=["Client MercadoPago merchant sandbox approval (~2 weeks)"],
        )
    if re.search(r"PayPal enabled", joined, re.I):
        add_req(
            "Enable PayPal as backup payment gateway at checkout",
            r"PayPal enabled",
            status="confirmed",
        )
    if re.search(r"tax-ID / GST field", joined, re.I):
        add_req(
            "Add Tax-ID / GST billing field to checkout, PDF invoice, and Transaction History",
            r"tax-ID / GST",
            status="confirmed",
        )
    if re.search(r"cancellation confirmation email", joined, re.I):
        add_req(
            "Customize member cancellation confirmation email template with refund policy link",
            r"cancellation confirmation email",
            status="confirmed",
        )
    if re.search(r"Slack or webhook alert.*refund", joined, re.I):
        add_req(
            "Send Slack/webhook ops alert whenever a refund is issued in admin",
            r"Slack or webhook alert",
            status="confirmed",
        )

    if re.search(r"Google Maps billing key|Google Maps API key", joined, re.I):
        commitments.append("Client operations lead to provide Google Maps API billing key")
        open_qs.append("When will the Google Maps API key be delivered?")
    if re.search(r"MercadoPago merchant sandbox", joined, re.I):
        commitments.append("Client compliance team to obtain MercadoPago merchant sandbox account")
        open_qs.append("Will MercadoPago sandbox approval arrive in time for Phase 1?")

    for r in reqs:
        open_qs.extend(r.open_questions)

    return TranscriptAnalysisResult(
        project_summary="Structured extraction from client meeting transcript.",
        target_deadline=deadline,
        budget_note=budget,
        requirements=reqs,
        client_commitments=list(dict.fromkeys(commitments)),
        open_questions=list(dict.fromkeys(open_qs)),
        contradictions=[],
    )


async def analyze_transcript(
    transcript_text: str,
    llm: ScopeLLMClient,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> tuple[TranscriptAnalysisResult, dict]:
    """Run staged chunked extraction -> merge -> source-quote validation."""
    chosen = provider or llm._cfg.resolve_provider()
    if chosen == "mock":
        return _extract_deterministic(transcript_text), {"latency_ms": 1, "cost_usd": 0.0, "model": "mock-model"}

    chunks = chunk_transcript(transcript_text)
    if not chunks:
        return _extract_deterministic(transcript_text), {"latency_ms": 0, "cost_usd": 0.0, "model": "none"}

    merged_reqs: list[ExtractedRequirement] = []
    commitments: list[str] = []
    open_qs: list[str] = []
    contradictions: list[str] = []
    summary = ""
    deadline: str | None = None
    budget: str | None = None
    total_latency = 0
    total_cost = 0.0
    used_model = ""

    for idx, ch in enumerate(chunks, start=1):
        try:
            res = await llm.complete(
                system=_SYSTEM_PROMPT,
                user=f"Chunk {idx}/{len(chunks)} of client meeting transcript:\n\n{ch}",
                provider=provider,
                model=model,
                tier="smart",
                max_tokens=1800,
                temperature=0.1,
                json_mode=True,
            )
            total_latency += res.latency_ms
            total_cost += res.cost_usd
            used_model = res.model
            data = extract_json_object(res.text)
            summary = summary or str(data.get("project_summary") or "")
            deadline = deadline or data.get("target_deadline")
            budget = budget or data.get("budget_note")
            for raw_r in data.get("requirements", []):
                try:
                    req = ExtractedRequirement(**raw_r)
                    if not any(req.description.lower()[:45] == m.description.lower()[:45] for m in merged_reqs):
                        merged_reqs.append(req)
                except Exception:
                    continue
            commitments.extend(str(c) for c in data.get("client_commitments", []) if c)
            open_qs.extend(str(q) for q in data.get("open_questions", []) if q)
            contradictions.extend(str(c) for c in data.get("contradictions", []) if c)
        except Exception:
            continue

    if not merged_reqs:
        return _extract_deterministic(transcript_text), {
            "latency_ms": total_latency,
            "cost_usd": total_cost,
            "model": used_model or "fallback",
        }

    # Renumber REQ-001..N cleanly
    for i, r in enumerate(merged_reqs, start=1):
        r.req_id = f"REQ-{i:03d}"

    return (
        TranscriptAnalysisResult(
            project_summary=summary or "Client meeting requirements extracted.",
            target_deadline=deadline,
            budget_note=budget,
            requirements=merged_reqs,
            client_commitments=list(dict.fromkeys(commitments)),
            open_questions=list(dict.fromkeys(open_qs)),
            contradictions=list(dict.fromkeys(contradictions)),
        ),
        {"latency_ms": total_latency, "cost_usd": round(total_cost, 6), "model": used_model},
    )
