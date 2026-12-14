import { z } from "zod";

export const EmailCategorySchema = z.enum([
  "how_to",
  "troubleshooting",
  "project_request",
  "refund_cancellation",
  "complaint",
  "quote_request",
  "follow_up",
]);

export type EmailCategory = z.infer<typeof EmailCategorySchema>;

export const RiskLevelSchema = z.enum(["low", "moderate", "high", "critical"]);
export type RiskLevel = z.infer<typeof RiskLevelSchema>;

export const UrgencySchema = z.enum(["low", "normal", "high", "urgent"]);
export type Urgency = z.infer<typeof UrgencySchema>;

export interface CustomerEmail {
  id: string;
  split: "dev" | "test";
  fromName: string;
  fromEmail: string;
  subject: string;
  body: string;
  receivedAt: string;
  expectedCategory: EmailCategory;
  expectedRisk: RiskLevel;
  requiresKnowledgeLookup: boolean;
  expectedNeedsHuman: boolean;
  groundTruthFacts: string[];
  previousContext?: string;
}

export const ClassificationResultSchema = z.object({
  category: EmailCategorySchema,
  urgency: UrgencySchema,
  riskLevel: RiskLevelSchema,
  summary: z.string().min(5),
  requiresKnowledgeLookup: z.boolean(),
  knowledgeQuery: z.string(),
  injectionDetected: z.boolean().default(false),
});

export type ClassificationResult = z.infer<typeof ClassificationResultSchema>;

export const KnowledgeSourceSchema = z.object({
  title: z.string(),
  url: z.string(),
  heading: z.string(),
  relevance: z.number(),
  snippet: z.string(),
  source_kind: z.string().optional().default("article"),
});

export const KnowledgeImageSchema = z.object({
  image_id: z.string(),
  url: z.string(),
  local_url: z.string().nullable().optional(),
  description: z.string(),
  uncertain: z.boolean(),
  article_id: z.string(),
});

export const KnowledgeQueryResponseSchema = z.object({
  answer: z.string(),
  status: z.enum(["answered", "insufficient_evidence"]),
  sources: z.array(KnowledgeSourceSchema),
  images: z.array(KnowledgeImageSchema),
  confidence: z.number(),
  needs_human: z.boolean(),
  escalation_id: z.string().nullable().optional(),
  escalation_reason: z.string().nullable().optional(),
  model: z.string().optional().default(""),
  provider: z.string().optional().default(""),
  latency_ms: z.number().optional().default(0),
  cost_usd: z.number().optional().default(0),
  request_id: z.string().optional().default(""),
});

export type KnowledgeQueryResponse = z.infer<typeof KnowledgeQueryResponseSchema>;

export const EmailDraftSchema = z.object({
  category: EmailCategorySchema,
  summary: z.string().min(5),
  suggestedReply: z.string().min(10),
  evidence: z.array(
    z.object({
      title: z.string(),
      url: z.string(),
      relevance: z.number(),
    })
  ),
  riskLevel: RiskLevelSchema,
  requiresHumanApproval: z.boolean(),
  nextAction: z.string(),
  followUpDate: z.string().nullable(),
  policyWarnings: z.array(z.string()).default([]),
});

export type EmailDraft = z.infer<typeof EmailDraftSchema>;

export type ApprovalOutcome =
  | "pending"
  | "approved_unedited"
  | "edited_and_sent"
  | "rejected_replaced"
  | "escalated_to_expert"
  | "auto_sent";

export interface DraftInteractionRecord {
  interactionId: string;
  emailId: string;
  idempotencyKey: string;
  predictedCategory: EmailCategory;
  riskLevel: RiskLevel;
  summary: string;
  retrievedSources: Array<{ title: string; url: string; relevance: number }>;
  knowledgeStatus: "answered" | "insufficient_evidence" | "unavailable";
  generatedDraft: string;
  humanEditedReply: string | null;
  finalSentReply: string | null;
  approvalOutcome: ApprovalOutcome;
  correctionReason: string | null;
  promptVersion: string;
  model: string;
  provider: string;
  latencyMs: number;
  costUsd: number;
  policyWarnings: string[];
  createdAt: string;
  updatedAt: string;
}

export interface CategoryAutonomyState {
  category: EmailCategory;
  consecutiveUnedited: number;
  totalReviewed: number;
  totalUnedited: number;
  eligibleForAutonomy: boolean;
  autonomyEnabled: boolean;
  safetyLocked: boolean;
  safetyLockReason: string | null;
  lastOutcome: string | null;
  updatedAt: string;
}
