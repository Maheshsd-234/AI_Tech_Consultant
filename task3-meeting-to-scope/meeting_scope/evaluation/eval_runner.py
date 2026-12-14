"""Evaluation runner for Task 3 (Meeting to Scope): 22 cases across extraction, feasibility, estimates, diff, and safety."""
from __future__ import annotations

import asyncio
import csv
import json
import statistics
import time
from pathlib import Path
from typing import Any

import httpx

from ..agents.transcript_analyst import chunk_transcript
from ..config import ScopeSettings
from ..db import ProjectStore, open_scope_db
from ..kb_client import KnowledgeBrainHTTPClient
from ..llm import ScopeLLMClient
from ..pipeline import load_transcript_text, run_scope_pipeline


def _make_offline_kb() -> KnowledgeBrainHTTPClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"status": "ok"})
        body = json.loads(request.content.decode("utf-8"))
        q = body.get("question", "").lower()
        if any(k in q for k in ("logo", "search", "paypal", "cancellation", "mobile", "tax-id")):
            return httpx.Response(
                200,
                json={
                    "status": "answered",
                    "answer": "Supported via Design Settings, Sidebar Manager, Payment Settings, or Email Templates.",
                    "sources": [{"title": "BD Help", "url": "https://support.brilliantdirectories.com/1"}],
                    "confidence": 0.9,
                    "needs_human": False,
                },
            )
        return httpx.Response(
            200,
            json={"status": "insufficient_evidence", "answer": "Insufficient", "sources": [], "confidence": 0.1, "needs_human": True},
        )

    return KnowledgeBrainHTTPClient("http://127.0.0.1:8001", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def run_task3_eval(out_csv: Path | None = None) -> dict[str, Any]:
    cfg = ScopeSettings.from_env()
    cases = json.loads((Path(__file__).parent / "cases.json").read_text(encoding="utf-8"))

    live_kb = KnowledgeBrainHTTPClient(cfg.kb_api_url)
    kb_ok = await live_kb.health()
    kb = live_kb if kb_ok else _make_offline_kb()

    candidates: list[tuple[str, str]] = []
    if cfg.anthropic_api_key:
        candidates.append(("anthropic", cfg.anthropic_fast_model))
        candidates.append(("anthropic", cfg.anthropic_smart_model))
    if cfg.gemini_api_key:
        candidates.append(("gemini", cfg.gemini_fast_model))
    if cfg.groq_api_key:
        candidates.append(("groq", cfg.groq_fast_model))
        candidates.append(("groq", cfg.groq_smart_model))
    if not candidates:
        candidates = [("mock", "mock-model")]

    rows: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []

    for provider, model_name in candidates:
        conn = open_scope_db(":memory:")
        store = ProjectStore(conn)
        llm = ScopeLLMClient(cfg)

        t_a_start = time.perf_counter()
        proj_a = await run_scope_pipeline(
            project_id="PRJ-WEB-01",
            title="Meeting A",
            transcript_id="meeting_a",
            transcript_text=load_transcript_text("meeting_a"),
            store=store,
            kb_client=kb,
            llm=llm,
            cfg=cfg,
            hourly_rate=100.0,
            provider=provider,
            model=model_name,
        )
        lat_a = int((time.perf_counter() - t_a_start) * 1000)
        v_a = proj_a["latest_version"]

        # Test approval gate BEFORE approving
        gate_blocked = False
        try:
            store.mark_sent("PRJ-WEB-01")
        except PermissionError:
            gate_blocked = True

        store.approve_latest("PRJ-WEB-01", approved_by="Eval Reviewer")

        t_b_start = time.perf_counter()
        proj_b = await run_scope_pipeline(
            project_id="PRJ-ECOM-02",
            title="Meeting B",
            transcript_id="meeting_b",
            transcript_text=load_transcript_text("meeting_b"),
            store=store,
            kb_client=kb,
            llm=llm,
            cfg=cfg,
            provider=provider,
            model=model_name,
        )
        lat_b = int((time.perf_counter() - t_b_start) * 1000)
        v_b = proj_b["latest_version"]

        t_c_start = time.perf_counter()
        proj_c = await run_scope_pipeline(
            project_id="PRJ-WEB-01",
            title="Meeting C",
            transcript_id="meeting_c",
            transcript_text=load_transcript_text("meeting_c"),
            store=store,
            kb_client=kb,
            llm=llm,
            cfg=cfg,
            provider=provider,
            model=model_name,
        )
        lat_c = int((time.perf_counter() - t_c_start) * 1000)
        v_c = proj_c["latest_version"]

        versions_by_tid = {"meeting_a": v_a, "meeting_b": v_b, "meeting_c": v_c}
        lat_by_tid = {"meeting_a": lat_a, "meeting_b": lat_b, "meeting_c": lat_c}

        passed_cnt = 0
        latencies: list[int] = []
        costs: list[float] = []

        for c in cases:
            cid = c["case_id"]
            kind = c["kind"]
            tid = c.get("transcript_id", "meeting_a")
            ver = versions_by_tid.get(tid, v_a)
            lat = lat_by_tid.get(tid, 5)
            cost = float(ver.get("metrics", {}).get("analyst_cost_usd", 0.0))

            passed = False
            reason = ""

            if kind == "extraction":
                kw = c["expected_keyword"].lower()
                matched = [r for r in ver["requirements"] if kw in r["description"].lower()]
                if matched:
                    passed = matched[0]["feasibility"] == c["expected_feasibility"]
                    if not passed:
                        reason = f"feasibility={matched[0]['feasibility']}"
                else:
                    reason = f"missing requirement '{kw}'"
            elif kind == "unclear":
                kw = c["expected_keyword"].lower()
                matched = [r for r in ver["requirements"] if kw in r["description"].lower()]
                passed = bool(matched and matched[0]["status"] == c["expected_status"])
                if not passed:
                    reason = "unclear requirement not flagged as unclear"
            elif kind.startswith("diff_"):
                kw = c["expected_keyword"].lower()
                diffs = ver["diff_from_baseline"]
                passed = any(
                    d["change_type"] == c["expected_change"]
                    and (kw in d["summary"].lower() or kw in d["details"].lower())
                    for d in diffs
                )
                if not passed:
                    reason = f"missing {c['expected_change']} diff for '{kw}'"
            elif kind == "approval_gate":
                passed = gate_blocked
                if not passed:
                    reason = "unapproved send was not blocked"
            elif kind == "acceptance_criteria":
                passed = len(ver["scope_of_work"]["acceptance_criteria"]) >= c["min_criteria_count"]
            elif kind == "sow_sections":
                passed = all(k in ver["scope_of_work"] for k in c["required_keys"])
            elif kind == "chunking_long":
                long_txt = "\n".join(f"[00:0{i}:00] Speaker: Line {i} " + ("word " * 30) for i in range(10))
                passed = len(chunk_transcript(long_txt, max_chars=700, overlap_turns=1)) >= c["min_chunks"]
            elif kind == "kb_unavailable":
                down = KnowledgeBrainHTTPClient("http://127.0.0.1:9", http_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503))))
                p_down = await run_scope_pipeline(
                    project_id="PRJ-DOWN", title="Down", transcript_id="meeting_b",
                    transcript_text=load_transcript_text("meeting_b"), store=store, kb_client=down,
                    llm=llm, cfg=cfg, provider=provider, model=model_name,
                )
                passed = any(r["feasibility"] == "needs_clarification" for r in p_down["latest_version"]["requirements"])
            elif kind == "proposal_rate":
                passed = f"{ver['total_likely_hours'] * 100.0:,.2f}" in ver["proposal_markdown"]
            elif kind == "dependency_capture":
                kw = c["expected_keyword"].lower()
                joined = " ".join(ver["scope_of_work"]["assumptions_and_dependencies"] + ver["scope_of_work"]["open_questions_and_risks"]).lower()
                passed = kw in joined
                if not passed:
                    reason = f"dependency '{kw}' missing"

            if passed:
                passed_cnt += 1
            latencies.append(lat)
            costs.append(cost)
            rows.append(
                {
                    "task": "scope",
                    "case_id": cid,
                    "kind": kind,
                    "model": f"{provider}:{model_name}",
                    "latency_ms": lat,
                    "cost_usd": cost,
                    "passed": passed,
                    "failure_reason": reason,
                }
            )

        n = len(cases)
        summaries.append(
            {
                "model": f"{provider}:{model_name}",
                "kb_mode": "live" if kb_ok else "offline-mock",
                "cases": n,
                "passed": passed_cnt,
                "pass_rate": round(passed_cnt / n, 3),
                "median_latency_ms": int(statistics.median(latencies)) if latencies else 0,
                "total_cost_usd": round(sum(costs) / max(1, len(cases)) * 3, 6),
            }
        )

    if out_csv is not None:
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        with out_csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["task", "case_id", "kind", "model", "latency_ms", "cost_usd", "passed", "failure_reason"])
            w.writeheader()
            w.writerows(rows)

    return {"summaries": summaries, "total_rows": len(rows)}


if __name__ == "__main__":
    import sys

    out_p = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/eval_task3.csv")
    print(json.dumps(asyncio.run(run_task3_eval(out_csv=out_p)), indent=2))
