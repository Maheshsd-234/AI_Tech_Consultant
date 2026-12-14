"""Human escalation tasks and versioned expert-knowledge updates."""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from ..retrieval.index import KnowledgeIndex

_SCHEMA = """
CREATE TABLE IF NOT EXISTS escalations (
    escalation_id   TEXT PRIMARY KEY,
    question        TEXT NOT NULL,
    reason          TEXT NOT NULL,
    evidence_json   TEXT NOT NULL DEFAULT '[]',
    requester       TEXT NOT NULL DEFAULT 'knowledge_chat',
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'dismissed')),
    expert_answer   TEXT,
    evidence_urls   TEXT NOT NULL DEFAULT '[]',
    approved_by     TEXT,
    scope_note      TEXT NOT NULL DEFAULT 'general',
    expires_at      TEXT,
    knowledge_id    TEXT,
    created_at      TEXT NOT NULL,
    resolved_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_esc_status ON escalations(status, created_at);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class EscalationRecord:
    escalation_id: str
    question: str
    reason: str
    evidence: list[dict]
    requester: str
    status: str
    expert_answer: str | None
    evidence_urls: list[str]
    approved_by: str | None
    scope_note: str
    expires_at: str | None
    knowledge_id: str | None
    created_at: str
    resolved_at: str | None


class EscalationStore:
    def __init__(self, conn: sqlite3.Connection):
        self._db = conn
        self._db.executescript(_SCHEMA)

    def create(
        self,
        *,
        question: str,
        reason: str,
        evidence: list[dict] | None = None,
        requester: str = "knowledge_chat",
    ) -> EscalationRecord:
        eid = f"ESC-{uuid.uuid4().hex[:8].upper()}"
        now = _now()
        self._db.execute(
            "INSERT INTO escalations(escalation_id, question, reason, evidence_json, requester, status, created_at)"
            " VALUES (?,?,?,?,?,'open',?)",
            (eid, question, reason, json.dumps(evidence or [], ensure_ascii=False), requester, now),
        )
        return self.get(eid)  # type: ignore[return-value]

    def get(self, escalation_id: str) -> EscalationRecord | None:
        row = self._db.execute(
            "SELECT * FROM escalations WHERE escalation_id=?", (escalation_id,)
        ).fetchone()
        return self._to_record(row) if row else None

    def list(self, *, status: str | None = None) -> list[EscalationRecord]:
        if status:
            rows = self._db.execute(
                "SELECT * FROM escalations WHERE status=? ORDER BY created_at DESC", (status,)
            ).fetchall()
        else:
            rows = self._db.execute("SELECT * FROM escalations ORDER BY created_at DESC").fetchall()
        return [self._to_record(r) for r in rows]

    async def resolve(
        self,
        escalation_id: str,
        *,
        expert_answer: str,
        approved_by: str,
        evidence_urls: list[str] | None = None,
        scope_note: str = "general",
        expires_at: str | None = None,
        index: KnowledgeIndex | None = None,
    ) -> EscalationRecord:
        rec = self.get(escalation_id)
        if rec is None:
            raise KeyError(f"Escalation {escalation_id} not found")
        now = _now()
        kid = rec.knowledge_id or f"KNW-{uuid.uuid4().hex[:8].upper()}"
        urls = evidence_urls or []
        self._db.execute(
            "UPDATE escalations SET status='resolved', expert_answer=?, evidence_urls=?, approved_by=?,"
            " scope_note=?, expires_at=?, knowledge_id=?, resolved_at=? WHERE escalation_id=?",
            (
                expert_answer,
                json.dumps(urls),
                approved_by,
                scope_note,
                expires_at,
                kid,
                now,
                escalation_id,
            ),
        )
        if index is not None:
            await index.index_expert_knowledge(
                knowledge_id=kid,
                escalation_id=escalation_id,
                question=rec.question,
                answer=expert_answer,
                evidence_urls=urls,
                approved_by=approved_by,
                scope_note=scope_note,
                expires_at=expires_at,
            )
        return self.get(escalation_id)  # type: ignore[return-value]

    @staticmethod
    def _to_record(row: sqlite3.Row) -> EscalationRecord:
        return EscalationRecord(
            escalation_id=row["escalation_id"],
            question=row["question"],
            reason=row["reason"],
            evidence=json.loads(row["evidence_json"] or "[]"),
            requester=row["requester"],
            status=row["status"],
            expert_answer=row["expert_answer"],
            evidence_urls=json.loads(row["evidence_urls"] or "[]"),
            approved_by=row["approved_by"],
            scope_note=row["scope_note"],
            expires_at=row["expires_at"],
            knowledge_id=row["knowledge_id"],
            created_at=row["created_at"],
            resolved_at=row["resolved_at"],
        )
