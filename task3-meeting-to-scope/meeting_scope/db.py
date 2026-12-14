"""SQLite persistence for projects, versioned scopes/proposals, and human approval history."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    project_id         TEXT PRIMARY KEY,
    title              TEXT NOT NULL,
    approved_version   INTEGER,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_versions (
    project_id      TEXT NOT NULL,
    version         INTEGER NOT NULL,
    transcript_id   TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'sent')),
    payload_json    TEXT NOT NULL,
    approved_by     TEXT,
    approved_at     TEXT,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (project_id, version)
);

CREATE TABLE IF NOT EXISTS approval_audit (
    audit_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      TEXT NOT NULL,
    version         INTEGER NOT NULL,
    action          TEXT NOT NULL,
    actor           TEXT NOT NULL,
    note            TEXT,
    created_at      TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def open_scope_db(path: str | Path = ":memory:") -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


class ProjectStore:
    def __init__(self, conn: sqlite3.Connection):
        self._db = conn

    def save_new_version(self, project_id: str, title: str, transcript_id: str, payload: dict) -> int:
        now = _now()
        self._db.execute(
            "INSERT INTO projects(project_id, title, created_at, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(project_id) DO UPDATE SET updated_at=excluded.updated_at",
            (project_id, title, now, now),
        )
        row = self._db.execute(
            "SELECT COALESCE(MAX(version), 0) AS max_v FROM project_versions WHERE project_id=?",
            (project_id,),
        ).fetchone()
        next_v = int(row["max_v"]) + 1
        payload["version"] = next_v
        payload["status"] = "draft"
        self._db.execute(
            "INSERT INTO project_versions(project_id, version, transcript_id, status, payload_json, created_at)"
            " VALUES (?,?,?, 'draft', ?, ?)",
            (project_id, next_v, transcript_id, json.dumps(payload, ensure_ascii=False), now),
        )
        self._db.execute(
            "INSERT INTO approval_audit(project_id, version, action, actor, note, created_at) VALUES (?,?,?,?,?,?)",
            (project_id, next_v, "generated_draft", "multi-agent-pipeline", f"From {transcript_id}", now),
        )
        self._db.commit()
        return next_v

    def get_approved_baseline(self, project_id: str) -> dict | None:
        proj = self._db.execute(
            "SELECT approved_version FROM projects WHERE project_id=?", (project_id,)
        ).fetchone()
        if not proj or proj["approved_version"] is None:
            return None
        row = self._db.execute(
            "SELECT * FROM project_versions WHERE project_id=? AND version=?",
            (project_id, proj["approved_version"]),
        ).fetchone()
        if not row:
            return None
        data = json.loads(row["payload_json"])
        data["status"] = row["status"]
        data["approved_by"] = row["approved_by"]
        data["approved_at"] = row["approved_at"]
        return data

    def approve_latest(self, project_id: str, approved_by: str, note: str = "") -> dict:
        row = self._db.execute(
            "SELECT * FROM project_versions WHERE project_id=? ORDER BY version DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        if not row:
            raise KeyError(f"Project {project_id} not found")
        now = _now()
        ver = int(row["version"])
        payload = json.loads(row["payload_json"])
        payload["status"] = "approved"
        payload["approved_by"] = approved_by
        payload["approved_at"] = now

        self._db.execute(
            "UPDATE project_versions SET status='approved', approved_by=?, approved_at=?, payload_json=? "
            "WHERE project_id=? AND version=?",
            (approved_by, now, json.dumps(payload, ensure_ascii=False), project_id, ver),
        )
        self._db.execute(
            "UPDATE projects SET approved_version=?, updated_at=? WHERE project_id=?",
            (ver, now, project_id),
        )
        self._db.execute(
            "INSERT INTO approval_audit(project_id, version, action, actor, note, created_at) VALUES (?,?,?,?,?,?)",
            (project_id, ver, "approved", approved_by, note, now),
        )
        self._db.commit()
        return self.get_project(project_id)

    def mark_sent(self, project_id: str) -> dict:
        row = self._db.execute(
            "SELECT * FROM project_versions WHERE project_id=? ORDER BY version DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        if not row:
            raise KeyError(f"Project {project_id} not found")
        if row["status"] != "approved":
            raise PermissionError(
                f"Cannot send unapproved version v{row['version']} (current status: {row['status']}). Human approval is required first."
            )
        now = _now()
        ver = int(row["version"])
        payload = json.loads(row["payload_json"])
        payload["status"] = "sent"
        self._db.execute(
            "UPDATE project_versions SET status='sent', payload_json=? WHERE project_id=? AND version=?",
            (json.dumps(payload, ensure_ascii=False), project_id, ver),
        )
        self._db.execute(
            "INSERT INTO approval_audit(project_id, version, action, actor, note, created_at) VALUES (?,?,?,?,?,?)",
            (project_id, ver, "sent_to_client", row["approved_by"] or "reviewer", "Sent after human approval", now),
        )
        self._db.commit()
        return self.get_project(project_id)

    def get_project(self, project_id: str) -> dict:
        proj = self._db.execute("SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if not proj:
            raise KeyError(f"Project {project_id} not found")
        rows = self._db.execute(
            "SELECT * FROM project_versions WHERE project_id=? ORDER BY version ASC",
            (project_id,),
        ).fetchall()
        versions = []
        for r in rows:
            p = json.loads(r["payload_json"])
            p["status"] = r["status"]
            p["approved_by"] = r["approved_by"]
            p["approved_at"] = r["approved_at"]
            versions.append(p)
        audit = [
            dict(a)
            for a in self._db.execute(
                "SELECT * FROM approval_audit WHERE project_id=? ORDER BY audit_id DESC",
                (project_id,),
            ).fetchall()
        ]
        return {
            "project_id": proj["project_id"],
            "title": proj["title"],
            "approved_version": proj["approved_version"],
            "latest_version": versions[-1] if versions else None,
            "versions": versions,
            "audit_history": audit,
        }
