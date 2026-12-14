"""Typed HTTP client for Task 1 (Knowledge Brain API)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import httpx


@dataclass
class KBQueryResult:
    ok: bool
    status: str  # answered | insufficient_evidence | unavailable
    answer: str = ""
    sources: list[dict] = field(default_factory=list)
    confidence: float = 0.0
    needs_human: bool = False
    error: str | None = None


class KnowledgeBrainHTTPClient:
    """Calls Task 1 exclusively over its HTTP API (never duplicates retrieval internals)."""

    def __init__(self, base_url: str, *, http_client: httpx.AsyncClient | None = None, timeout_s: float = 15.0):
        self._base_url = base_url.rstrip("/")
        self._external_client = http_client
        self._timeout_s = timeout_s

    async def health(self) -> bool:
        own = self._external_client is None
        client = self._external_client or httpx.AsyncClient()
        try:
            r = await client.get(f"{self._base_url}/health", timeout=3.0)
            return r.status_code == 200
        except httpx.HTTPError:
            return False
        finally:
            if own:
                await client.aclose()

    async def query(self, question: str, *, top_k: int = 5) -> KBQueryResult:
        own = self._external_client is None
        client = self._external_client or httpx.AsyncClient()
        api_key = os.getenv("INTERNAL_API_KEY", "").strip()
        headers = {"X-API-Key": api_key} if api_key else {}
        try:
            r = await client.post(
                f"{self._base_url}/query",
                headers=headers,
                json={
                    "question": question,
                    "top_k": top_k,
                    "mode": "hybrid",
                    "auto_escalate": False,
                    "requester": "task3-meeting-to-scope",
                },
                timeout=self._timeout_s,
            )
            if r.status_code != 200:
                return KBQueryResult(ok=False, status="unavailable", error=f"HTTP {r.status_code}")
            data = r.json()
            return KBQueryResult(
                ok=True,
                status=data.get("status", "insufficient_evidence"),
                answer=data.get("answer", ""),
                sources=data.get("sources", []),
                confidence=float(data.get("confidence", 0.0)),
                needs_human=bool(data.get("needs_human", False)),
            )
        except httpx.HTTPError as exc:
            return KBQueryResult(ok=False, status="unavailable", error=f"{type(exc).__name__}: {exc}")
        finally:
            if own:
                await client.aclose()
