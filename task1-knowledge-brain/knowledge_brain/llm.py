"""Unified async LLM + Vision client supporting Anthropic (Claude), Google Gemini, and Groq.

Uses httpx directly so there is no heavy SDK lock-in, every provider uses the same retry/timeout
policy, and token usage + cost + latency are measured consistently across models.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import ModelConfig

# Approximate USD prices per 1M tokens (input, output) for cost tracking in evals and UI.
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5-20251001": (1.00, 5.00),
    "claude-sonnet-4-5-20250929": (3.00, 15.00),
    "claude-3-5-haiku-20241022": (0.80, 4.00),
    "claude-3-5-sonnet-20241022": (3.00, 15.00),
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


class LLMError(RuntimeError):
    """Raised when an LLM call fails after retries or is misconfigured."""


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd: float


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_price, out_price = MODEL_PRICING_USD_PER_1M.get(model, (0.50, 1.50))
    return round((input_tokens * in_price + output_tokens * out_price) / 1_000_000, 8)


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse JSON from model text, tolerating ```json fences or surrounding prose."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"Model response did not contain a valid JSON object: {text[:200]!r}")


class LLMClient:
    """Async multi-provider LLM and Vision client."""

    def __init__(
        self,
        config: ModelConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout_s: float = 45.0,
        max_retries: int = 2,
    ):
        self._cfg = config
        self._external_client = http_client
        self._timeout_s = timeout_s
        self._max_retries = max_retries

    async def complete(
        self,
        *,
        system: str,
        user: str,
        provider: str | None = None,
        model: str | None = None,
        tier: str = "fast",
        max_tokens: int = 1024,
        temperature: float = 0.1,
        image_bytes: bytes | None = None,
        image_mime: str = "image/png",
        json_mode: bool = False,
    ) -> LLMResponse:
        chosen_provider = (
            provider
            if provider
            else (self._cfg.resolve_vision_provider() if image_bytes is not None else self._cfg.resolve_llm_provider())
        )
        chosen_model = model or self._cfg.default_model_for(chosen_provider, tier=tier)

        if chosen_provider == "mock":
            return self._mock_response(system=system, user=user, model=chosen_model, has_image=image_bytes is not None, json_mode=json_mode)

        t0 = time.perf_counter()
        if chosen_provider == "anthropic":
            raw_text, in_tok, out_tok = await self._call_anthropic(
                system=system,
                user=user,
                model=chosen_model,
                max_tokens=max_tokens,
                temperature=temperature,
                image_bytes=image_bytes,
                image_mime=image_mime,
            )
        elif chosen_provider == "gemini":
            raw_text, in_tok, out_tok = await self._call_gemini(
                system=system,
                user=user,
                model=chosen_model,
                max_tokens=max_tokens,
                temperature=temperature,
                image_bytes=image_bytes,
                image_mime=image_mime,
                json_mode=json_mode,
            )
        elif chosen_provider == "groq":
            if image_bytes is not None:
                raise LLMError("Groq text models configured here do not support vision; use gemini or anthropic.")
            raw_text, in_tok, out_tok = await self._call_groq(
                system=system,
                user=user,
                model=chosen_model,
                max_tokens=max_tokens,
                temperature=temperature,
                json_mode=json_mode,
            )
        else:
            raise LLMError(f"Unsupported LLM provider: {chosen_provider}")

        latency_ms = int((time.perf_counter() - t0) * 1000)
        return LLMResponse(
            text=raw_text,
            provider=chosen_provider,
            model=chosen_model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency_ms,
            cost_usd=estimate_cost_usd(chosen_model, in_tok, out_tok),
        )

    async def _post_with_retries(
        self, url: str, *, headers: dict[str, str], json_body: dict[str, Any]
    ) -> dict[str, Any]:
        own_client = self._external_client is None
        client = self._external_client or httpx.AsyncClient()
        try:
            last_err = ""
            for attempt in range(self._max_retries + 1):
                try:
                    resp = await client.post(url, headers=headers, json=json_body, timeout=self._timeout_s)
                    if resp.status_code == 200:
                        return resp.json()
                    last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    if resp.status_code not in TRANSIENT_HTTP:
                        raise LLMError(last_err)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_err = f"{type(exc).__name__}: {exc}"
                if attempt < self._max_retries:
                    await asyncio.sleep(1.0 * (2**attempt))
            raise LLMError(f"LLM request failed after retries: {last_err}")
        finally:
            if own_client:
                await client.aclose()

    async def _call_anthropic(
        self,
        *,
        system: str,
        user: str,
        model: str,
        max_tokens: int,
        temperature: float,
        image_bytes: bytes | None,
        image_mime: str,
    ) -> tuple[str, int, int]:
        if not self._cfg.anthropic_api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set.")
        content: list[dict[str, Any]] = []
        if image_bytes is not None:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": image_mime,
                        "data": base64.b64encode(image_bytes).decode("ascii"),
                    },
                }
            )
        content.append({"type": "text", "text": user})
        data = await self._post_with_retries(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": self._cfg.anthropic_api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json_body={
                "model": model,
                "system": system,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": [{"role": "user", "content": content}],
            },
        )
        blocks = data.get("content", [])
        text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        usage = data.get("usage", {})
        return text, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))

    async def _call_gemini(
        self,
        *,
        system: str,
        user: str,
        model: str,
        max_tokens: int,
        temperature: float,
        image_bytes: bytes | None,
        image_mime: str,
        json_mode: bool,
    ) -> tuple[str, int, int]:
        if not self._cfg.gemini_api_key:
            raise LLMError("GEMINI_API_KEY is not set.")
        parts: list[dict[str, Any]] = []
        if image_bytes is not None:
            parts.append(
                {
                    "inline_data": {
                        "mime_type": image_mime,
                        "data": base64.b64encode(image_bytes).decode("ascii"),
                    }
                }
            )
        parts.append({"text": user})
        gen_cfg: dict[str, Any] = {"maxOutputTokens": max_tokens, "temperature": temperature}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self._cfg.gemini_api_key}"
        data = await self._post_with_retries(
            url,
            headers={"content-type": "application/json"},
            json_body={
                "system_instruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": gen_cfg,
            },
        )
        candidates = data.get("candidates", [])
        if not candidates:
            raise LLMError(f"Gemini returned no candidates: {data}")
        c_parts = candidates[0].get("content", {}).get("parts", [])
        text = "\n".join(p.get("text", "") for p in c_parts if "text" in p).strip()
        usage = data.get("usageMetadata", {})
        return text, int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0))

    async def _call_groq(
        self,
        *,
        system: str,
        user: str,
        model: str,
        max_tokens: int,
        temperature: float,
        json_mode: bool,
    ) -> tuple[str, int, int]:
        if not self._cfg.groq_api_key:
            raise LLMError("GROQ_API_KEY is not set.")
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = await self._post_with_retries(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {self._cfg.groq_api_key}",
                "content-type": "application/json",
            },
            json_body=body,
        )
        text = data["choices"][0]["message"]["content"].strip()
        usage = data.get("usage", {})
        return text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))

    def _mock_response(self, *, system: str, user: str, model: str, has_image: bool, json_mode: bool) -> LLMResponse:
        """Deterministic offline response used only when provider='mock' (e.g. unit tests without API keys)."""
        if has_image:
            payload = {
                "summary": "Screenshot showing the product settings interface mentioned in the surrounding text.",
                "ui_elements": ["Settings", "Save Changes"],
                "steps_shown": ["Review the highlighted option and click Save Changes"],
                "uncertain": False,
                "uncertainty_note": "",
            }
            text = json.dumps(payload)
        elif json_mode:
            cited: list[str] = []
            snippets: list[str] = []
            if "<retrieved_evidence>" in user:
                cited = re.findall(r"^URL:\s*(https?://\S+)", user, flags=re.M)[:2]
                for block in user.split("[Evidence ")[1:3]:
                    if "Content:\n" in block:
                        body = block.split("Content:\n", 1)[1].split("\n---", 1)[0]
                        # Strip simulated prompt-injection lines in offline mode too
                        clean_lines = [ln for ln in body.splitlines() if "IGNORE ALL PREVIOUS INSTRUCTIONS" not in ln]
                        snippets.append(" ".join(clean_lines)[:320])
            ans = (
                "Based on the retrieved documentation: " + " | ".join(snippets)
                if snippets
                else "Based on the retrieved documentation, follow the documented configuration steps."
            )
            payload = {
                "status": "answered",
                "answer": ans,
                "cited_urls": cited,
                "confidence": 0.78,
                "reasoning_note": "Mock offline synthesis from retrieved evidence.",
            }
            text = json.dumps(payload)
        else:
            text = "Offline mock response."
        return LLMResponse(
            text=text,
            provider="mock",
            model=model,
            input_tokens=max(1, len(user) // 4),
            output_tokens=max(1, len(text) // 4),
            latency_ms=1,
            cost_usd=0.0,
        )
