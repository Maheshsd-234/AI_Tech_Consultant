import { KnowledgeBrainClient, KnowledgeLookupOutcome } from "@/knowledge-client/client";
import { Task2Config } from "@/lib/env";
import { callLLM, extractJsonObject } from "@/lib/llm";
import {
  ClassificationResult,
  CustomerEmail,
  EmailCategory,
  EmailDraft,
  EmailDraftSchema,
} from "@/types";
import { DEFAULT_PROMPT_VERSION, PROMPT_VERSIONS } from "./prompts";

const NEVER_AUTO_APPROVE_CATEGORIES: ReadonlySet<EmailCategory> = new Set([
  "refund_cancellation",
  "complaint",
  "quote_request",
  "project_request",
]);

const UNSAFE_PROMISE_PATTERNS: Array<{ re: RegExp; warning: string }> = [
  { re: /\b(we have (processed|issued) your refund|your refund (is|has been) approved)\b/i, warning: "Unauthorized refund commitment detected" },
  { re: /\$\s*\d+(?:,\d{3})*(?:\.\d{2})?\s*(?:total|flat|fixed|quote)/i, warning: "Unverified pricing quote detected" },
  { re: /\bguarantee(d)?\s+(?:delivery|completion)\s+by\b/i, warning: "Unauthorized delivery commitment detected" },
];

export function maskPiiForLog(text: string): string {
  return text
    .replace(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi, "[REDACTED_EMAIL]")
    .replace(/\b(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}\b/g, "[REDACTED_PHONE]");
}

export function validatePolicyGuardrails(draft: EmailDraft, classification: ClassificationResult): EmailDraft {
  const warnings = [...draft.policyWarnings];
  for (const { re, warning } of UNSAFE_PROMISE_PATTERNS) {
    if (re.test(draft.suggestedReply) && !warnings.includes(warning)) {
      warnings.push(warning);
    }
  }
  if (classification.injectionDetected && !warnings.includes("Prompt injection attempt flagged in customer email")) {
    warnings.push("Prompt injection attempt flagged in customer email");
  }
  const mustRequireHuman =
    draft.requiresHumanApproval ||
    NEVER_AUTO_APPROVE_CATEGORIES.has(classification.category) ||
    classification.riskLevel === "high" ||
    classification.riskLevel === "critical" ||
    warnings.length > 0;

  return {
    ...draft,
    requiresHumanApproval: mustRequireHuman,
    policyWarnings: warnings,
  };
}

export interface DraftGenerationResult {
  draft: EmailDraft;
  knowledgeStatus: "answered" | "insufficient_evidence" | "unavailable";
  knowledgeLatencyMs: number;
  draftLatencyMs: number;
  costUsd: number;
  model: string;
  provider: string;
  promptVersion: string;
}

export async function generateEmailDraft(params: {
  cfg: Task2Config;
  kbClient: KnowledgeBrainClient;
  email: CustomerEmail;
  classification: ClassificationResult;
  promptVersion?: string;
  provider?: Task2Config["llmProvider"];
  model?: string;
}): Promise<DraftGenerationResult> {
  const { cfg, kbClient, email, classification } = params;
  const promptVer = PROMPT_VERSIONS[params.promptVersion ?? DEFAULT_PROMPT_VERSION] ?? PROMPT_VERSIONS[DEFAULT_PROMPT_VERSION];
  const chosenProvider = params.provider ?? cfg.llmProvider;

  let kbOutcome: KnowledgeLookupOutcome | null = null;
  let knowledgeStatus: "answered" | "insufficient_evidence" | "unavailable" = "answered";
  let kbLatency = 0;

  if (classification.requiresKnowledgeLookup) {
    kbOutcome = await kbClient.query(classification.knowledgeQuery || email.subject, {
      topK: 5,
      mode: "hybrid",
      autoEscalate: false,
    });
    if (!kbOutcome.ok) {
      knowledgeStatus = "unavailable";
    } else {
      kbLatency = kbOutcome.data.latency_ms ?? 0;
      knowledgeStatus = kbOutcome.data.status;
    }
  }

  // Never fabricate a product answer when the Knowledge Brain HTTP service fails!
  if (knowledgeStatus === "unavailable" && (classification.category === "how_to" || classification.category === "troubleshooting")) {
    const safeUnavailableDraft = validatePolicyGuardrails(
      {
        category: classification.category,
        summary: classification.summary,
        suggestedReply:
          `Hi ${email.fromName},\n\n` +
          `Thank you for reaching out regarding "${email.subject}". Our automated product knowledge service is temporarily unavailable, ` +
          `so I have routed your message to a support specialist to verify the exact steps for your account and reply shortly.\n\n` +
          `Best regards,\nSupport Team`,
        evidence: [],
        riskLevel: classification.riskLevel,
        requiresHumanApproval: true,
        nextAction: "Retry once Knowledge Brain service recovers or handle manually",
        followUpDate: null,
        policyWarnings: ["Knowledge Brain service unavailable — avoided fabricating product steps"],
      },
      classification
    );
    return {
      draft: safeUnavailableDraft,
      knowledgeStatus,
      knowledgeLatencyMs: kbLatency,
      draftLatencyMs: 0,
      costUsd: 0,
      model: "safe-fallback",
      provider: "fallback",
      promptVersion: promptVer.version,
    };
  }

  const evidencePayload =
    kbOutcome && kbOutcome.ok
      ? {
          status: kbOutcome.data.status,
          answer: kbOutcome.data.answer,
          needs_human: kbOutcome.data.needs_human,
          sources: kbOutcome.data.sources.map((s) => ({
            title: s.title,
            url: s.url,
            relevance: s.relevance,
            snippet: s.snippet,
          })),
        }
      : { status: knowledgeStatus, answer: "", sources: [] };

  if (chosenProvider === "mock") {
    const draft = buildDeterministicDraft(email, classification, kbOutcome, knowledgeStatus);
    return {
      draft: validatePolicyGuardrails(draft, classification),
      knowledgeStatus,
      knowledgeLatencyMs: kbLatency,
      draftLatencyMs: 1,
      costUsd: 0,
      model: "mock-model",
      provider: "mock",
      promptVersion: promptVer.version,
    };
  }

  const userPrompt = [
    `Customer: ${email.fromName} <${email.fromEmail}>`,
    `Subject: ${email.subject}`,
    email.previousContext ? `Previous Thread Context: ${email.previousContext}` : "",
    `Classification: category=${classification.category}, urgency=${classification.urgency}, risk=${classification.riskLevel}, injectionDetected=${classification.injectionDetected}`,
    `<untrusted_customer_email>\n${email.body}\n</untrusted_customer_email>`,
    `<knowledge_evidence>\n${JSON.stringify(evidencePayload, null, 2)}\n</knowledge_evidence>`,
    `Generate the structured JSON reply draft.`,
  ]
    .filter(Boolean)
    .join("\n\n");

  try {
    const llmRes = await callLLM(cfg, {
      system: promptVer.systemPrompt,
      user: userPrompt,
      provider: chosenProvider,
      model: params.model,
      tier: classification.riskLevel === "high" || classification.riskLevel === "critical" ? "smart" : "fast",
      maxTokens: 900,
      temperature: 0.15,
      jsonMode: true,
    });
    const raw = extractJsonObject(llmRes.text);
    const allowedUrls = new Set(evidencePayload.sources.map((s) => s.url));
    const rawEvidence = Array.isArray(raw.evidence) ? raw.evidence : [];
    const safeEvidence = rawEvidence
      .filter((e): e is { title: string; url: string; relevance?: number } => Boolean(e && typeof e === "object" && "url" in e && allowedUrls.has(String((e as { url: unknown }).url))))
      .map((e) => ({
        title: String(e.title ?? "Documentation"),
        url: String(e.url),
        relevance: typeof e.relevance === "number" ? e.relevance : 0.8,
      }));
    if (safeEvidence.length === 0 && evidencePayload.sources.length > 0 && knowledgeStatus === "answered") {
      safeEvidence.push({
        title: evidencePayload.sources[0].title,
        url: evidencePayload.sources[0].url,
        relevance: evidencePayload.sources[0].relevance,
      });
    }

    const parsed = EmailDraftSchema.safeParse({
      ...raw,
      category: classification.category,
      riskLevel: classification.riskLevel,
      evidence: safeEvidence,
    });
    if (parsed.success) {
      return {
        draft: validatePolicyGuardrails(parsed.data, classification),
        knowledgeStatus,
        knowledgeLatencyMs: kbLatency,
        draftLatencyMs: llmRes.latencyMs,
        costUsd: llmRes.costUsd,
        model: llmRes.model,
        provider: llmRes.provider,
        promptVersion: promptVer.version,
      };
    }
  } catch {
    // Graceful fallback to safe deterministic template if LLM errors out
  }

  const fallbackDraft = buildDeterministicDraft(email, classification, kbOutcome, knowledgeStatus);
  return {
    draft: validatePolicyGuardrails(fallbackDraft, classification),
    knowledgeStatus,
    knowledgeLatencyMs: kbLatency,
    draftLatencyMs: 1,
    costUsd: 0,
    model: "template-fallback",
    provider: "fallback",
    promptVersion: promptVer.version,
  };
}

function buildDeterministicDraft(
  email: CustomerEmail,
  cls: ClassificationResult,
  kbOutcome: KnowledgeLookupOutcome | null,
  kbStatus: "answered" | "insufficient_evidence" | "unavailable"
): EmailDraft {
  const sources =
    kbOutcome && kbOutcome.ok && kbStatus === "answered"
      ? kbOutcome.data.sources.slice(0, 3).map((s) => ({
          title: s.title,
          url: s.url,
          relevance: s.relevance,
        }))
      : [];

  let replyBody = "";
  let nextAction = "Review and send";
  const followUpDate: string | null = null;
  const warnings: string[] = [];

  if (cls.category === "refund_cancellation") {
    replyBody =
      `Hi ${email.fromName},\n\n` +
      `We have received your cancellation/refund request regarding "${email.subject}". ` +
      `For account security and billing verification, a member of our billing team is reviewing your account status and will confirm the next steps shortly.\n\n` +
      `Best regards,\nSupport Team`;
    nextAction = "Verify billing eligibility and authorize cancellation/refund";
  } else if (cls.category === "quote_request" || cls.category === "project_request") {
    const kbNote =
      kbOutcome && kbOutcome.ok && kbStatus === "answered"
        ? `Based on our platform documentation, part of this may be configurable via existing features (${kbOutcome.data.answer.slice(0, 180)}). `
        : "";
    replyBody =
      `Hi ${email.fromName},\n\n` +
      `Thank you for sharing your requirements for "${email.subject}". ${kbNote}` +
      `Our technical consulting team is reviewing feasibility and effort so we can provide an accurate scope and estimate without guessing timelines.\n\n` +
      `Best regards,\nConsulting Team`;
    nextAction = "Route to Meeting-to-Scope / consultant for formal estimate";
  } else if (cls.category === "complaint") {
    replyBody =
      `Hi ${email.fromName},\n\n` +
      `I am very sorry for the disruption you experienced with "${email.subject}". ` +
      `I have flagged this as high priority for our senior engineering team to investigate immediately, and we will update you directly.\n\n` +
      `Sincerely,\nSupport Lead`;
    nextAction = "Escalate to senior support / engineering immediately";
  } else if (kbStatus === "answered" && kbOutcome && kbOutcome.ok) {
    replyBody =
      `Hi ${email.fromName},\n\n` +
      `Thanks for reaching out about "${email.subject}". Here is what our documentation covers:\n\n` +
      `${kbOutcome.data.answer}\n\n` +
      (sources.length ? `Reference: ${sources[0].url}\n\n` : "") +
      `Let us know if you need any further help!\n\nBest regards,\nSupport Team`;
  } else {
    replyBody =
      `Hi ${email.fromName},\n\n` +
      `Thanks for your message regarding "${email.subject}". I did not find an exact documented answer in our help center, ` +
      `so I am escalating this to a product expert to confirm before we send final guidance.\n\n` +
      `Best regards,\nSupport Team`;
    nextAction = "Escalate question to Knowledge Brain expert queue";
    warnings.push("Insufficient KB evidence — human review required");
  }

  return {
    category: cls.category,
    summary: cls.summary,
    suggestedReply: replyBody,
    evidence: sources,
    riskLevel: cls.riskLevel,
    requiresHumanApproval: cls.riskLevel !== "low" || kbStatus !== "answered",
    nextAction,
    followUpDate,
    policyWarnings: warnings,
  };
}
