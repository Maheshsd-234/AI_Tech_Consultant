import crypto from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { DEFAULT_PROMPT_VERSION, PROMPT_VERSIONS } from "@/drafting/prompts";
import { maskPiiForLog } from "@/drafting/drafter";
import {
  ApprovalOutcome,
  CategoryAutonomyState,
  DraftInteractionRecord,
  EmailCategory,
  EmailCategorySchema,
} from "@/types";

export const AUTONOMY_THRESHOLD = 20;

/** Categories that must NEVER auto-send even after 20+ consecutive unedited approvals. */
export const SAFETY_LOCKED_CATEGORIES: Record<EmailCategory, string | null> = {
  how_to: null,
  follow_up: null,
  troubleshooting: null,
  project_request: "Scope & engineering commitment requires human consultant approval",
  quote_request: "Commercial pricing quote requires human approval",
  refund_cancellation: "Financial / refund action requires human authorization",
  complaint: "Reputation / customer escalation requires human judgment",
};

/** Normalize whitespace and line endings before checking whether a human edited the draft. */
export function normalizeReplyForDiff(text: string): string {
  return text
    .replace(/\r\n/g, "\n")
    .split("\n")
    .map((line) => line.trim())
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

export function isDraftUnchanged(generatedDraft: string, finalSentReply: string): boolean {
  return normalizeReplyForDiff(generatedDraft) === normalizeReplyForDiff(finalSentReply);
}

function nowIso(): string {
  return new Date().toISOString();
}

export class FeedbackStore {
  constructor(private readonly db: DatabaseSync) {
    this.ensureSeedRows();
  }

  private ensureSeedRows(): void {
    const now = nowIso();
    for (const cat of EmailCategorySchema.options) {
      const lockReason = SAFETY_LOCKED_CATEGORIES[cat];
      this.db
        .prepare(
          `INSERT OR IGNORE INTO category_autonomy
           (category, consecutive_unedited, total_reviewed, total_unedited, eligible_for_autonomy, autonomy_enabled, safety_locked, safety_lock_reason, updated_at)
           VALUES (?, 0, 0, 0, 0, 0, ?, ?, ?)`
        )
        .run(cat, lockReason ? 1 : 0, lockReason, now);
    }
    this.db
      .prepare(`INSERT OR IGNORE INTO prompt_settings (id, active_version, updated_at) VALUES (1, ?, ?)`)
      .run(DEFAULT_PROMPT_VERSION, now);
  }

  getActivePromptVersion(): string {
    const row = this.db.prepare(`SELECT active_version FROM prompt_settings WHERE id = 1`).get() as
      | { active_version: string }
      | undefined;
    return row?.active_version && PROMPT_VERSIONS[row.active_version]
      ? row.active_version
      : DEFAULT_PROMPT_VERSION;
  }

  setActivePromptVersion(version: string): string {
    if (!PROMPT_VERSIONS[version]) {
      throw new Error(`Unknown prompt version: ${version}`);
    }
    const now = nowIso();
    this.db
      .prepare(`UPDATE prompt_settings SET active_version = ?, updated_at = ? WHERE id = 1`)
      .run(version, now);
    this.logAudit("prompt_version_changed", null, null, { activeVersion: version });
    return version;
  }

  recordDraft(params: {
    emailId: string;
    idempotencyKey: string;
    predictedCategory: EmailCategory;
    riskLevel: "low" | "moderate" | "high" | "critical";
    summary: string;
    retrievedSources: Array<{ title: string; url: string; relevance: number }>;
    knowledgeStatus: "answered" | "insufficient_evidence" | "unavailable";
    generatedDraft: string;
    promptVersion: string;
    model: string;
    provider: string;
    latencyMs: number;
    costUsd: number;
    policyWarnings: string[];
  }): DraftInteractionRecord {
    const existing = this.db
      .prepare(`SELECT * FROM interactions WHERE idempotency_key = ?`)
      .get(params.idempotencyKey);
    if (existing) {
      return this.rowToInteraction(existing);
    }

    const interactionId = `INT-${crypto.randomUUID().slice(0, 8).toUpperCase()}`;
    const now = nowIso();
    this.db
      .prepare(
        `INSERT INTO interactions (
          interaction_id, email_id, idempotency_key, predicted_category, risk_level, summary,
          retrieved_sources, knowledge_status, generated_draft, approval_outcome,
          prompt_version, model, provider, latency_ms, cost_usd, policy_warnings, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)`
      )
      .run(
        interactionId,
        params.emailId,
        params.idempotencyKey,
        params.predictedCategory,
        params.riskLevel,
        params.summary,
        JSON.stringify(params.retrievedSources),
        params.knowledgeStatus,
        params.generatedDraft,
        params.promptVersion,
        params.model,
        params.provider,
        params.latencyMs,
        params.costUsd,
        JSON.stringify(params.policyWarnings),
        now,
        now
      );

    this.logAudit("draft_generated", params.emailId, params.predictedCategory, {
      interactionId,
      promptVersion: params.promptVersion,
      model: params.model,
      knowledgeStatus: params.knowledgeStatus,
      summaryMasked: maskPiiForLog(params.summary),
    });

    const row = this.db
      .prepare(`SELECT * FROM interactions WHERE interaction_id = ?`)
      .get(interactionId)!;
    return this.rowToInteraction(row);
  }

  /**
   * Record human decision (approve, edit, reject, or escalate) and update the 20-consecutive-approval counter.
   * Uses normalized diff comparison between generatedDraft and finalSentReply — never trusts a blind button click!
   */
  recordReview(params: {
    interactionId: string;
    action: "approve" | "edit" | "reject" | "escalate";
    finalReply?: string;
    correctionReason?: string;
  }): { interaction: DraftInteractionRecord; autonomy: CategoryAutonomyState } {
    const row = this.db
      .prepare(`SELECT * FROM interactions WHERE interaction_id = ?`)
      .get(params.interactionId);
    if (!row) {
      throw new Error(`Interaction ${params.interactionId} not found`);
    }
    const current = this.rowToInteraction(row);

    if (
      current.approvalOutcome !== "pending" &&
      current.approvalOutcome !== "escalated_to_expert"
    ) {
      return {
        interaction: current,
        autonomy: this.getAutonomyState(current.predictedCategory),
      };
    }

    const now = nowIso();
    let outcome: ApprovalOutcome;
    let humanEdited: string | null = null;
    let finalSent: string | null = null;
    let countsAsUnedited = false;

    if (params.action === "escalate") {
      outcome = "escalated_to_expert";
    } else if (params.action === "reject") {
      outcome = "rejected_replaced";
      finalSent = params.finalReply?.trim() || null;
      humanEdited = finalSent;
    } else {
      const candidate = (params.finalReply ?? current.generatedDraft).trim();
      finalSent = candidate;
      const unchanged = isDraftUnchanged(current.generatedDraft, candidate);
      if (unchanged && params.action === "approve" && current.policyWarnings.length === 0) {
        outcome = "approved_unedited";
        countsAsUnedited = true;
      } else {
        outcome = "edited_and_sent";
        humanEdited = candidate;
      }
    }

    this.db
      .prepare(
        `UPDATE interactions
         SET human_edited_reply = ?, final_sent_reply = ?, approval_outcome = ?, correction_reason = ?, updated_at = ?
         WHERE interaction_id = ?`
      )
      .run(
        humanEdited,
        finalSent,
        outcome,
        params.correctionReason ?? null,
        now,
        params.interactionId
      );

    const state = this.getAutonomyState(current.predictedCategory);
    const nextTotal = state.totalReviewed + 1;
    const nextTotalUnedited = state.totalUnedited + (countsAsUnedited ? 1 : 0);
    const nextConsecutive = countsAsUnedited ? state.consecutiveUnedited + 1 : 0;
    const eligible = !state.safetyLocked && nextConsecutive >= AUTONOMY_THRESHOLD;
    const nextAutonomyEnabled = countsAsUnedited ? state.autonomyEnabled : false;

    this.db
      .prepare(
        `UPDATE category_autonomy
         SET consecutive_unedited = ?, total_reviewed = ?, total_unedited = ?,
             eligible_for_autonomy = ?, autonomy_enabled = ?, last_outcome = ?, updated_at = ?
         WHERE category = ?`
      )
      .run(
        nextConsecutive,
        nextTotal,
        nextTotalUnedited,
        eligible ? 1 : 0,
        nextAutonomyEnabled ? 1 : 0,
        outcome,
        now,
        current.predictedCategory
      );

    this.logAudit("human_review_recorded", current.emailId, current.predictedCategory, {
      interactionId: current.interactionId,
      outcome,
      countsAsUnedited,
      nextConsecutive,
      autonomyDisabledByDrop: state.autonomyEnabled && !nextAutonomyEnabled,
      correctionReason: params.correctionReason ?? null,
    });

    const updatedRow = this.db
      .prepare(`SELECT * FROM interactions WHERE interaction_id = ?`)
      .get(params.interactionId)!;
    return {
      interaction: this.rowToInteraction(updatedRow),
      autonomy: this.getAutonomyState(current.predictedCategory),
    };
  }

  /** Toggle controlled autonomous sending for an eligible, non-safety-locked category. */
  setCategoryAutonomy(category: EmailCategory, enabled: boolean): CategoryAutonomyState {
    const state = this.getAutonomyState(category);
    if (enabled && state.safetyLocked) {
      throw new Error(`Category '${category}' is safety-locked: ${state.safetyLockReason}`);
    }
    if (enabled && !state.eligibleForAutonomy) {
      throw new Error(
        `Category '${category}' needs ${AUTONOMY_THRESHOLD} consecutive unedited approvals (currently ${state.consecutiveUnedited}).`
      );
    }
    const now = nowIso();
    this.db
      .prepare(`UPDATE category_autonomy SET autonomy_enabled = ?, updated_at = ? WHERE category = ?`)
      .run(enabled ? 1 : 0, now, category);
    this.logAudit("autonomy_toggled", null, category, { enabled });
    return this.getAutonomyState(category);
  }

  getAutonomyState(category: EmailCategory): CategoryAutonomyState {
    const row = this.db.prepare(`SELECT * FROM category_autonomy WHERE category = ?`).get(category)!;
    return this.rowToAutonomy(row);
  }

  listAutonomyStates(): CategoryAutonomyState[] {
    const rows = this.db.prepare(`SELECT * FROM category_autonomy ORDER BY category`).all();
    return rows.map((r) => this.rowToAutonomy(r));
  }

  listInteractions(limit = 100): DraftInteractionRecord[] {
    const rows = this.db
      .prepare(`SELECT * FROM interactions ORDER BY created_at DESC LIMIT ?`)
      .all(limit);
    return rows.map((r) => this.rowToInteraction(r));
  }

  getLatestForEmail(emailId: string): DraftInteractionRecord | null {
    const row = this.db
      .prepare(`SELECT * FROM interactions WHERE email_id = ? ORDER BY created_at DESC LIMIT 1`)
      .get(emailId);
    return row ? this.rowToInteraction(row) : null;
  }

  listAuditLogs(limit = 50): Array<{
    logId: string;
    eventType: string;
    emailId: string | null;
    category: string | null;
    detail: Record<string, unknown>;
    createdAt: string;
  }> {
    const rows = this.db
      .prepare(`SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?`)
      .all(limit);
    return rows.map((r) => ({
      logId: String(r.log_id),
      eventType: String(r.event_type),
      emailId: r.email_id ? String(r.email_id) : null,
      category: r.category ? String(r.category) : null,
      detail: JSON.parse(String(r.detail_json || "{}")),
      createdAt: String(r.created_at),
    }));
  }

  private logAudit(
    eventType: string,
    emailId: string | null,
    category: string | null,
    detail: Record<string, unknown>
  ): void {
    this.db
      .prepare(
        `INSERT INTO audit_logs (log_id, event_type, email_id, category, detail_json, created_at)
         VALUES (?, ?, ?, ?, ?, ?)`
      )
      .run(`AUD-${crypto.randomUUID().slice(0, 8)}`, eventType, emailId, category, JSON.stringify(detail), nowIso());
  }

  private rowToInteraction(r: Record<string, unknown>): DraftInteractionRecord {
    return {
      interactionId: String(r.interaction_id),
      emailId: String(r.email_id),
      idempotencyKey: String(r.idempotency_key),
      predictedCategory: String(r.predicted_category) as EmailCategory,
      riskLevel: String(r.risk_level) as DraftInteractionRecord["riskLevel"],
      summary: String(r.summary),
      retrievedSources: JSON.parse(String(r.retrieved_sources || "[]")),
      knowledgeStatus: String(r.knowledge_status) as DraftInteractionRecord["knowledgeStatus"],
      generatedDraft: String(r.generated_draft),
      humanEditedReply: r.human_edited_reply ? String(r.human_edited_reply) : null,
      finalSentReply: r.final_sent_reply ? String(r.final_sent_reply) : null,
      approvalOutcome: String(r.approval_outcome) as ApprovalOutcome,
      correctionReason: r.correction_reason ? String(r.correction_reason) : null,
      promptVersion: String(r.prompt_version),
      model: String(r.model),
      provider: String(r.provider),
      latencyMs: Number(r.latency_ms ?? 0),
      costUsd: Number(r.cost_usd ?? 0),
      policyWarnings: JSON.parse(String(r.policy_warnings || "[]")),
      createdAt: String(r.created_at),
      updatedAt: String(r.updated_at),
    };
  }

  private rowToAutonomy(r: Record<string, unknown>): CategoryAutonomyState {
    return {
      category: String(r.category) as EmailCategory,
      consecutiveUnedited: Number(r.consecutive_unedited ?? 0),
      totalReviewed: Number(r.total_reviewed ?? 0),
      totalUnedited: Number(r.total_unedited ?? 0),
      eligibleForAutonomy: Boolean(r.eligible_for_autonomy),
      autonomyEnabled: Boolean(r.autonomy_enabled),
      safetyLocked: Boolean(r.safety_locked),
      safetyLockReason: r.safety_lock_reason ? String(r.safety_lock_reason) : null,
      lastOutcome: r.last_outcome ? String(r.last_outcome) : null,
      updatedAt: String(r.updated_at),
    };
  }
}
