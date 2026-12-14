"""Embedding providers: Google Gemini text-embedding-004 + zero-dependency local feature-hashed embedder."""
from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

import httpx

from ..config import ModelConfig

_TOKEN_RE = re.compile(r"[a-z0-9]+")
LOCAL_DIM = 1024
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from",
    "has", "have", "how", "i", "if", "in", "into", "is", "it", "its", "me", "my", "of",
    "on", "or", "our", "so", "that", "the", "their", "them", "there", "these", "they",
    "this", "to", "us", "was", "we", "what", "when", "where", "which", "who", "why",
    "will", "with", "would", "you", "your",
}


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return vec
    return [x / norm for x in vec]


def local_hash_embed(text: str, dim: int = LOCAL_DIM) -> list[float]:
    """Deterministic feature-hashed word + bigram vector (works offline with zero dependencies)."""
    vec = [0.0] * dim
    raw_tokens = _TOKEN_RE.findall(text.lower())
    tokens = [t for t in raw_tokens if t not in _STOPWORDS] or raw_tokens
    if not tokens:
        return vec
    for tok in tokens:
        idx = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little") % dim
        vec[idx] += 1.0
        if len(tok) >= 5:
            for i in range(len(tok) - 3):
                quad = tok[i : i + 4]
                qidx = int.from_bytes(hashlib.blake2b(quad.encode("utf-8"), digest_size=4).digest(), "little") % dim
                vec[qidx] += 0.25
    for i in range(len(tokens) - 1):
        bi = f"{tokens[i]}_{tokens[i + 1]}"
        bidx = int.from_bytes(hashlib.blake2b(bi.encode("utf-8"), digest_size=4).digest(), "little") % dim
        vec[bidx] += 0.75
    return _normalize(vec)


class Embedder(Protocol):
    model_name: str

    async def embed_texts(self, texts: list[str], *, task_type: str = "RETRIEVAL_DOCUMENT") -> list[list[float]]: ...


class MultiEmbedder:
    """Chooses Gemini embeddings when configured, otherwise falls back cleanly to local_tfidf."""

    def __init__(self, config: ModelConfig, *, http_client: httpx.AsyncClient | None = None):
        self._cfg = config
        self._provider = config.resolve_embedding_provider()
        self._external_client = http_client
        self.model_name = (
            f"gemini:{config.gemini_embedding_model}" if self._provider == "gemini" else "local_tfidf:384"
        )

    async def embed_texts(self, texts: list[str], *, task_type: str = "RETRIEVAL_DOCUMENT") -> list[list[float]]:
        if not texts:
            return []
        if self._provider != "gemini" or not self._cfg.gemini_api_key:
            return [local_hash_embed(t) for t in texts]

        own_client = self._external_client is None
        client = self._external_client or httpx.AsyncClient()
        try:
            out: list[list[float]] = []
            # Batch in groups of 50 to stay well under API payload limits
            for i in range(0, len(texts), 50):
                batch = texts[i : i + 50]
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{self._cfg.gemini_embedding_model}:batchEmbedContents?key={self._cfg.gemini_api_key}"
                )
                requests = [
                    {
                        "model": f"models/{self._cfg.gemini_embedding_model}",
                        "content": {"parts": [{"text": t[:8000]}]},
                        "taskType": task_type,
                    }
                    for t in batch
                ]
                resp = await client.post(url, json={"requests": requests}, timeout=30.0)
                if resp.status_code != 200:
                    # Graceful fallback to local hash embedding on transient failure
                    out.extend(local_hash_embed(t) for t in batch)
                    continue
                data = resp.json()
                embeddings = data.get("embeddings", [])
                if len(embeddings) != len(batch):
                    out.extend(local_hash_embed(t) for t in batch)
                else:
                    out.extend(_normalize([float(v) for v in e["values"]]) for e in embeddings)
            return out
        except httpx.HTTPError:
            return [local_hash_embed(t) for t in texts]
        finally:
            if own_client:
                await client.aclose()
