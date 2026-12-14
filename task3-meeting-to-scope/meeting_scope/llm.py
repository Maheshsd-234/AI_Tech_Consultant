"""Async LLM client for Task 3 (Anthropic Claude, Google Gemini, Groq, and offline mock)."""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import ScopeSettings

PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5-20251001": (1.00, 5.00),
    "claude-sonnet-4-5-20250929": (3.00, 15.00),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash": (0.30, 1.20),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "openai/gpt-oss-20b": (0.075, 0.30),
    "openai/gpt-oss-120b": (0.15, 0.60),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "mock-model": (0.0, 0.0),
}
TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}


@dataclass
class LLMCallResult:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd: float


def estimate_cost_usd(model: str, in_tok: int, out_tok: int) -> float:
    ip, op = PRICING_USD_PER_1M.get(model, (0.5, 1.5))
    return round((in_tok * ip + out_tok * op) / 1_000_000, 8)


def extract_json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if m:
        cleaned = m.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    s, e = cleaned.find("{"), cleaned.rfind("}")
    if s != -1 and e > s:
        parsed = json.loads(cleaned[s : e + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"Expected JSON object from LLM, got: {raw[:200]!r}")


class ScopeLLMClient:
    def __init__(self, cfg: ScopeSettings, *, http_client: httpx.AsyncClient | None = None):
        self._cfg = cfg
        self._client = http_client

    async def complete(
        self,
        *,
        system: str,
        user: str,
        provider: str | None = None,
        model: str | None = None,
        tier: str = "smart",
        max_tokens: int = 1800,
        temperature: float = 0.1,
        json_mode: bool = True,
    ) -> LLMCallResult:
        chosen_provider = provider or self._cfg.resolve_provider()
        chosen_model = model or self._cfg.default_model(chosen_provider, tier=tier)
        if chosen_provider == "mock":
            return LLMCallResult("{}", "mock", chosen_model, 0, 0, 1, 0.0)

        t0 = time.perf_counter()
        if chosen_provider == "anthropic":
            text, itok, otok = await self._anthropic(system, user, chosen_model, max_tokens, temperature)
        elif chosen_provider == "gemini":
            text, itok, otok = await self._gemini(system, user, chosen_model, max_tokens, temperature, json_mode)
        elif chosen_provider == "groq":
            text, itok, otok = await self._groq(system, user, chosen_model, max_tokens, temperature, json_mode)
        else:
            raise ValueError(f"Unsupported provider: {chosen_provider}")
        return LLMCallResult(
            text=text,
            provider=chosen_provider,
            model=chosen_model,
            input_tokens=itok,
            output_tokens=otok,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            cost_usd=estimate_cost_usd(chosen_model, itok, otok),
        )

    async def _post(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        own = self._client is None
        client = self._client or httpx.AsyncClient()
        try:
            last_err = ""
            for attempt in range(3):
                try:
                    r = await client.post(url, headers=headers, json=body, timeout=45.0)
                    if r.status_code == 200:
                        return r.json()
                    last_err = f"HTTP {r.status_code}: {r.text[:250]}"
                    if r.status_code not in TRANSIENT_HTTP:
                        raise RuntimeError(last_err)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_err = f"{type(exc).__name__}: {exc}"
                if attempt < 2:
                    await asyncio.sleep(1.0 * (2**attempt))
            raise RuntimeError(f"LLM failed after retries: {last_err}")
        finally:
            if own:
                await client.aclose()

    async def _anthropic(self, system: str, user: str, model: str, max_tokens: int, temp: float) -> tuple[str, int, int]:
        if not self._cfg.anthropic_api_key:
            raise RuntimeError("ANTHROPIC_API_KEY not set")
        data = await self._post(
            "https://api.anthropic.com/v1/messages",
            {
                "x-api-key": self._cfg.anthropic_api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            {
                "model": model,
                "system": system,
                "max_tokens": max_tokens,
                "temperature": temp,
                "messages": [{"role": "user", "content": user}],
            },
        )
        txt = "\n".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
        u = data.get("usage", {})
        return txt, int(u.get("input_tokens", 0)), int(u.get("output_tokens", 0))

    async def _gemini(self, system: str, user: str, model: str, max_tokens: int, temp: float, json_mode: bool) -> tuple[str, int, int]:
        if not self._cfg.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY not set")
        gcfg: dict[str, Any] = {"maxOutputTokens": max_tokens, "temperature": temp}
        if json_mode:
            gcfg["responseMimeType"] = "application/json"
        data = await self._post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self._cfg.gemini_api_key}",
            {"content-type": "application/json"},
            {
                "system_instruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": gcfg,
            },
        )
        parts = data["candidates"][0]["content"]["parts"]
        txt = "\n".join(p.get("text", "") for p in parts if "text" in p).strip()
        u = data.get("usageMetadata", {})
        return txt, int(u.get("promptTokenCount", 0)), int(u.get("candidatesTokenCount", 0))

    async def _groq(self, system: str, user: str, model: str, max_tokens: int, temp: float, json_mode: bool) -> tuple[str, int, int]:
        if not self._cfg.groq_api_key:
            raise RuntimeError("GROQ_API_KEY not set")
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temp,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = await self._post(
            "https://api.groq.com/openai/v1/chat/completions",
            {"Authorization": f"Bearer {self._cfg.groq_api_key}", "content-type": "application/json"},
            body,
        )
        txt = data["choices"][0]["message"]["content"].strip()
        u = data.get("usage", {})
        return txt, int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0))
