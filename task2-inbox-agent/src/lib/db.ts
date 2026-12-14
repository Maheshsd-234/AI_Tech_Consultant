import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import type { DatabaseSync as DatabaseSyncType } from "node:sqlite";

const require = createRequire(import.meta.url);
const { DatabaseSync } = require("node:sqlite") as {
  DatabaseSync: new (location: string) => DatabaseSyncType;
};

const SCHEMA = `
CREATE TABLE IF NOT EXISTS interactions (
  interaction_id     TEXT PRIMARY KEY,
  email_id           TEXT NOT NULL,
  idempotency_key    TEXT NOT NULL UNIQUE,
  predicted_category TEXT NOT NULL,
  risk_level         TEXT NOT NULL,
  summary            TEXT NOT NULL,
  retrieved_sources  TEXT NOT NULL DEFAULT '[]',
  knowledge_status   TEXT NOT NULL,
  generated_draft    TEXT NOT NULL,
  human_edited_reply TEXT,
  final_sent_reply   TEXT,
  approval_outcome   TEXT NOT NULL DEFAULT 'pending',
  correction_reason  TEXT,
  prompt_version     TEXT NOT NULL,
  model              TEXT NOT NULL,
  provider           TEXT NOT NULL,
  latency_ms         INTEGER NOT NULL DEFAULT 0,
  cost_usd           REAL NOT NULL DEFAULT 0,
  policy_warnings    TEXT NOT NULL DEFAULT '[]',
  created_at         TEXT NOT NULL,
  updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_interactions_email ON interactions(email_id, created_at);
CREATE INDEX IF NOT EXISTS idx_interactions_cat ON interactions(predicted_category, approval_outcome);

CREATE TABLE IF NOT EXISTS category_autonomy (
  category             TEXT PRIMARY KEY,
  consecutive_unedited INTEGER NOT NULL DEFAULT 0,
  total_reviewed       INTEGER NOT NULL DEFAULT 0,
  total_unedited       INTEGER NOT NULL DEFAULT 0,
  eligible_for_autonomy INTEGER NOT NULL DEFAULT 0,
  autonomy_enabled     INTEGER NOT NULL DEFAULT 0,
  safety_locked        INTEGER NOT NULL DEFAULT 0,
  safety_lock_reason   TEXT,
  last_outcome         TEXT,
  updated_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
  log_id      TEXT PRIMARY KEY,
  event_type  TEXT NOT NULL,
  email_id    TEXT,
  category    TEXT,
  detail_json TEXT NOT NULL,
  created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompt_settings (
  id             INTEGER PRIMARY KEY CHECK (id = 1),
  active_version TEXT NOT NULL,
  updated_at     TEXT NOT NULL
);
`;

let cachedDb: DatabaseSyncType | null = null;
let cachedPath: string | null = null;

export function openInboxDb(dbPath: string = "data/inbox_agent.sqlite3"): DatabaseSyncType {
  if (dbPath !== ":memory:" && cachedDb && cachedPath === dbPath) {
    return cachedDb;
  }
  if (dbPath !== ":memory:") {
    fs.mkdirSync(path.dirname(path.resolve(dbPath)), { recursive: true });
  }
  const db = new DatabaseSync(dbPath);
  db.exec("PRAGMA journal_mode = WAL;");
  db.exec(SCHEMA);
  if (dbPath !== ":memory:") {
    cachedDb = db;
    cachedPath = dbPath;
  }
  return db;
}
