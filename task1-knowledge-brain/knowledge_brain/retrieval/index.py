"""SQLite-backed hybrid retrieval index (FTS5 keyword + dense vector similarity + RRF + reranking).

Stores article chunks AND reviewed human-expert knowledge records in the same transactional
SQLite database, so deactivating or updating an article immediately updates search results.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from ..ingestion.models import ParsedArticle
from .chunker import Chunk, ChunkConfig, chunk_article
from .embeddings import MultiEmbedder, cosine_similarity

SearchMode = Literal["hybrid", "semantic", "keyword"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id      TEXT PRIMARY KEY,
    article_id    TEXT NOT NULL,
    ordinal       INTEGER NOT NULL,
    title         TEXT NOT NULL,
    url           TEXT NOT NULL,
    heading_path  TEXT NOT NULL DEFAULT '[]',
    text          TEXT NOT NULL,
    embed_text    TEXT NOT NULL,
    image_ids     TEXT NOT NULL DEFAULT '[]',
    embedding     TEXT NOT NULL DEFAULT '[]',
    embed_model   TEXT NOT NULL DEFAULT '',
    active        INTEGER NOT NULL DEFAULT 1,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_article ON chunks(article_id, active);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    title,
    heading,
    text,
    tokenize='porter unicode61'
);

CREATE TABLE IF NOT EXISTS expert_knowledge (
    knowledge_id  TEXT PRIMARY KEY,
    escalation_id TEXT,
    question      TEXT NOT NULL,
    answer        TEXT NOT NULL,
    evidence_urls TEXT NOT NULL DEFAULT '[]',
    approved_by   TEXT NOT NULL,
    scope_note    TEXT NOT NULL DEFAULT 'general',
    expires_at    TEXT,
    embedding     TEXT NOT NULL DEFAULT '[]',
    embed_model   TEXT NOT NULL DEFAULT '',
    version       INTEGER NOT NULL DEFAULT 1,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL
);
"""

_QUERY_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from",
    "has", "have", "how", "i", "if", "in", "into", "is", "it", "its", "me", "my", "of",
    "on", "or", "our", "she", "so", "that", "the", "their", "them", "there", "these",
    "they", "this", "to", "us", "was", "we", "what", "when", "where", "which", "who",
    "why", "will", "with", "would", "you", "your",
}


@dataclass
class SearchHit:
    chunk_id: str
    article_id: str
    title: str
    url: str
    heading_path: list[str]
    text: str
    image_ids: list[str]
    score: float
    keyword_rank: int | None = None
    semantic_rank: int | None = None
    source_kind: Literal["article", "expert"] = "article"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _content_tokens(raw: str) -> list[str]:
    return [t for t in _QUERY_TOKEN_RE.findall(raw.lower()) if len(t) > 1 and t not in _STOPWORDS]


def _fts_query(raw: str) -> str:
    tokens = _content_tokens(raw)
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(tokens))


def _lexical_overlap_bonus(query: str, title: str, heading_path: list[str], text: str) -> float:
    q_tokens = set(_content_tokens(query))
    if not q_tokens:
        return 0.0
    title_tokens = set(_content_tokens(title + " " + " ".join(heading_path)))
    body_tokens = set(_content_tokens(text))
    title_overlap = len(q_tokens & title_tokens) / len(q_tokens)
    body_overlap = len(q_tokens & body_tokens) / len(q_tokens)
    return 0.35 * title_overlap + 0.15 * body_overlap


class KnowledgeIndex:
    def __init__(self, conn: sqlite3.Connection, embedder: MultiEmbedder, cfg: ChunkConfig = ChunkConfig()):
        self._db = conn
        self._embedder = embedder
        self._cfg = cfg
        self._db.executescript(_SCHEMA)

    async def index_article(
        self,
        article: ParsedArticle,
        descriptions: dict[str, str] | None = None,
    ) -> list[Chunk]:
        """Chunk an article (with screenshot descriptions), embed, and replace previous chunks atomically."""
        chunks = chunk_article(article, descriptions=descriptions, cfg=self._cfg)
        embed_texts = [c.embedding_text() for c in chunks]
        vectors = await self._embedder.embed_texts(embed_texts, task_type="RETRIEVAL_DOCUMENT")
        now = _now()

        self._db.execute("BEGIN")
        try:
            self._delete_article_chunks_in_tx(article.article_id)
            for chunk, etext, vec in zip(chunks, embed_texts, vectors):
                self._db.execute(
                    "INSERT INTO chunks(chunk_id, article_id, ordinal, title, url, heading_path, text, "
                    "embed_text, image_ids, embedding, embed_model, active, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)",
                    (
                        chunk.chunk_id,
                        chunk.article_id,
                        chunk.ordinal,
                        chunk.title,
                        chunk.url,
                        json.dumps(chunk.heading_path, ensure_ascii=False),
                        chunk.text,
                        etext,
                        json.dumps(chunk.image_ids),
                        json.dumps(vec),
                        self._embedder.model_name,
                        now,
                    ),
                )
                self._db.execute(
                    "INSERT INTO chunks_fts(chunk_id, title, heading, text) VALUES (?,?,?,?)",
                    (chunk.chunk_id, chunk.title, " > ".join(chunk.heading_path), chunk.text),
                )
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return chunks

    def deactivate_article(self, article_id: str) -> None:
        """Remove an article's chunks from active search (used on 404/410 or sitemap removal)."""
        self._db.execute("BEGIN")
        try:
            self._delete_article_chunks_in_tx(article_id)
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise

    def _delete_article_chunks_in_tx(self, article_id: str) -> None:
        old_ids = [
            r["chunk_id"]
            for r in self._db.execute("SELECT chunk_id FROM chunks WHERE article_id=?", (article_id,))
        ]
        for cid in old_ids:
            self._db.execute("DELETE FROM chunks_fts WHERE chunk_id=?", (cid,))
        self._db.execute("DELETE FROM chunks WHERE article_id=?", (article_id,))

    async def index_expert_knowledge(
        self,
        *,
        knowledge_id: str,
        escalation_id: str | None,
        question: str,
        answer: str,
        evidence_urls: list[str],
        approved_by: str,
        scope_note: str = "general",
        expires_at: str | None = None,
        version: int = 1,
    ) -> None:
        """Store and embed a reviewed human-expert answer so future queries can retrieve it."""
        combined = f"Expert Q&A: {question}\nAnswer: {answer}"
        vec = (await self._embedder.embed_texts([combined], task_type="RETRIEVAL_DOCUMENT"))[0]
        self._db.execute(
            "INSERT INTO expert_knowledge(knowledge_id, escalation_id, question, answer, evidence_urls, "
            "approved_by, scope_note, expires_at, embedding, embed_model, version, active, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)"
            " ON CONFLICT(knowledge_id) DO UPDATE SET answer=excluded.answer, evidence_urls=excluded.evidence_urls,"
            " approved_by=excluded.approved_by, scope_note=excluded.scope_note, expires_at=excluded.expires_at,"
            " embedding=excluded.embedding, embed_model=excluded.embed_model, version=excluded.version, active=1",
            (
                knowledge_id,
                escalation_id,
                question,
                answer,
                json.dumps(evidence_urls),
                approved_by,
                scope_note,
                expires_at,
                json.dumps(vec),
                self._embedder.model_name,
                version,
                _now(),
            ),
        )

    def count_chunks(self) -> int:
        return self._db.execute("SELECT COUNT(*) AS n FROM chunks WHERE active=1").fetchone()["n"]

    def count_expert_records(self) -> int:
        return self._db.execute("SELECT COUNT(*) AS n FROM expert_knowledge WHERE active=1").fetchone()["n"]

    async def search(
        self,
        query: str,
        *,
        mode: SearchMode = "hybrid",
        top_k: int = 6,
        rerank: bool = True,
    ) -> list[SearchHit]:
        """Search chunks + active expert records via keyword, semantic, or hybrid RRF + rerank."""
        candidate_k = max(top_k * 4, 20)
        kw_ranks: dict[str, int] = {}
        sem_ranks: dict[str, int] = {}
        sem_sims: dict[str, float] = {}
        rows_by_id: dict[str, sqlite3.Row] = {}

        if mode in ("keyword", "hybrid"):
            fq = _fts_query(query)
            if fq:
                fts_rows = self._db.execute(
                    "SELECT c.* FROM chunks_fts f JOIN chunks c ON f.chunk_id = c.chunk_id "
                    "WHERE chunks_fts MATCH ? AND c.active=1 ORDER BY bm25(chunks_fts) LIMIT ?",
                    (fq, candidate_k),
                ).fetchall()
                for rank, r in enumerate(fts_rows, start=1):
                    kw_ranks[r["chunk_id"]] = rank
                    rows_by_id[r["chunk_id"]] = r

        q_vec: list[float] | None = None
        if mode in ("semantic", "hybrid"):
            q_vec = (await self._embedder.embed_texts([query], task_type="RETRIEVAL_QUERY"))[0]
            all_rows = self._db.execute("SELECT * FROM chunks WHERE active=1").fetchall()
            scored: list[tuple[float, sqlite3.Row]] = []
            for r in all_rows:
                vec = json.loads(r["embedding"] or "[]")
                if len(vec) != len(q_vec):
                    continue
                sim = cosine_similarity(q_vec, vec)
                scored.append((sim, r))
            scored.sort(key=lambda pair: pair[0], reverse=True)
            for rank, (sim, r) in enumerate(scored[:candidate_k], start=1):
                if sim < 0.20:
                    continue
                sem_ranks[r["chunk_id"]] = rank
                sem_sims[r["chunk_id"]] = sim
                rows_by_id[r["chunk_id"]] = r

        hits: list[SearchHit] = []
        k_rrf = 60.0
        q_content_len = len(set(_content_tokens(query)))
        for cid, r in rows_by_id.items():
            heading_path = json.loads(r["heading_path"] or "[]")
            bonus = _lexical_overlap_bonus(query, r["title"], heading_path, r["text"]) if rerank else 0.0
            # Guard against 1-word accidental FTS5 matches on multi-word out-of-scope queries
            q_toks = set(_content_tokens(query))
            doc_toks = set(_content_tokens(r["title"] + " " + " ".join(heading_path) + " " + r["text"]))
            overlap_count = len(q_toks & doc_toks)
            if cid in kw_ranks and q_content_len >= 3 and overlap_count < 2 and cid not in sem_ranks:
                continue

            rrf = 0.0
            if cid in kw_ranks:
                rrf += 1.0 / (k_rrf + kw_ranks[cid])
            if cid in sem_ranks:
                sim_weight = min(1.0, max(0.0, sem_sims[cid] / 0.5))
                rrf += sim_weight / (k_rrf + sem_ranks[cid])
            sim_component = max(0.0, sem_sims.get(cid, 0.0))
            if mode == "hybrid":
                base_score = (rrf * 30.0) * 0.55 + sim_component * 0.45
            elif mode == "semantic":
                base_score = sim_component
            else:
                base_score = 1.0 / kw_ranks[cid]
            hits.append(
                SearchHit(
                    chunk_id=cid,
                    article_id=r["article_id"],
                    title=r["title"],
                    url=r["url"],
                    heading_path=heading_path,
                    text=r["text"],
                    image_ids=json.loads(r["image_ids"] or "[]"),
                    score=round(min(0.99, base_score + bonus), 4),
                    keyword_rank=kw_ranks.get(cid),
                    semantic_rank=sem_ranks.get(cid),
                    source_kind="article",
                )
            )

        now_iso = _now()
        expert_rows = self._db.execute(
            "SELECT * FROM expert_knowledge WHERE active=1 AND (expires_at IS NULL OR expires_at > ?)",
            (now_iso,),
        ).fetchall()
        if expert_rows and q_vec is None:
            q_vec = (await self._embedder.embed_texts([query], task_type="RETRIEVAL_QUERY"))[0]
        for er in expert_rows:
            vec = json.loads(er["embedding"] or "[]")
            sim = cosine_similarity(q_vec, vec) if (q_vec and len(vec) == len(q_vec)) else 0.0
            bonus = _lexical_overlap_bonus(query, er["question"], [], er["answer"])
            total = sim * 0.6 + bonus
            if total >= 0.25:
                urls = json.loads(er["evidence_urls"] or "[]")
                hits.append(
                    SearchHit(
                        chunk_id=f"expert:{er['knowledge_id']}",
                        article_id=er["knowledge_id"],
                        title=f"Expert Answer (v{er['version']}): {er['question'][:80]}",
                        url=urls[0] if urls else f"expert://{er['knowledge_id']}",
                        heading_path=[f"Approved by {er['approved_by']}"],
                        text=f"Question: {er['question']}\nApproved Expert Answer: {er['answer']}",
                        image_ids=[],
                        score=round(min(0.99, total + 0.15), 4),
                        source_kind="expert",
                    )
                )

        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]
