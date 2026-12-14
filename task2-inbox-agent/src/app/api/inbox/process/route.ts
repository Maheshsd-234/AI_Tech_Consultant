import crypto from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { generateEmailDraft } from "@/drafting/drafter";
import { classifyEmail } from "@/email/classifier";
import { FeedbackStore } from "@/feedback/store";
import { KnowledgeBrainClient } from "@/knowledge-client/client";
import { openInboxDb } from "@/lib/db";
import { loadEmailsDataset } from "@/lib/email-repo";
import { getConfig } from "@/lib/env";
import { CustomerEmail } from "@/types";

const ProcessRequestSchema = z.object({
  emailId: z.string().optional(),
  customEmail: z
    .object({
      fromName: z.string().min(1),
      fromEmail: z.string().email(),
      subject: z.string().min(1),
      body: z.string().min(3),
      previousContext: z.string().optional(),
    })
    .optional(),
  promptVersion: z.string().optional(),
  idempotencyKey: z.string().optional(),
});

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const parsed = ProcessRequestSchema.safeParse(body);
    if (!parsed.success) {
      return NextResponse.json({ error: parsed.error.message }, { status: 400 });
    }

    const cfg = getConfig();
    const db = openInboxDb(cfg.dbPath);
    const store = new FeedbackStore(db);
    const kbClient = new KnowledgeBrainClient({ baseUrl: cfg.kbApiUrl });

    let email: CustomerEmail;
    if (parsed.data.emailId) {
      const found = loadEmailsDataset().find((e) => e.id === parsed.data.emailId);
      if (!found) {
        return NextResponse.json({ error: `Email ${parsed.data.emailId} not found` }, { status: 404 });
      }
      email = found;
    } else if (parsed.data.customEmail) {
      email = {
        id: `CUSTOM-${crypto.randomUUID().slice(0, 6).toUpperCase()}`,
        split: "dev",
        fromName: parsed.data.customEmail.fromName,
        fromEmail: parsed.data.customEmail.fromEmail,
        subject: parsed.data.customEmail.subject,
        body: parsed.data.customEmail.body,
        previousContext: parsed.data.customEmail.previousContext,
        receivedAt: new Date().toISOString(),
        expectedCategory: "how_to",
        expectedRisk: "low",
        requiresKnowledgeLookup: true,
        expectedNeedsHuman: false,
        groundTruthFacts: [],
      };
    } else {
      return NextResponse.json({ error: "Provide emailId or customEmail" }, { status: 400 });
    }

    const activePrompt = parsed.data.promptVersion ?? store.getActivePromptVersion();
    const clsOut = await classifyEmail(cfg, email);
    const draftOut = await generateEmailDraft({
      cfg,
      kbClient,
      email,
      classification: clsOut.result,
      promptVersion: activePrompt,
    });

    const idemKey =
      parsed.data.idempotencyKey ?? `${email.id}:${activePrompt}:${crypto.randomUUID().slice(0, 8)}`;

    const interaction = store.recordDraft({
      emailId: email.id,
      idempotencyKey: idemKey,
      predictedCategory: draftOut.draft.category,
      riskLevel: draftOut.draft.riskLevel,
      summary: draftOut.draft.summary,
      retrievedSources: draftOut.draft.evidence,
      knowledgeStatus: draftOut.knowledgeStatus,
      generatedDraft: draftOut.draft.suggestedReply,
      promptVersion: draftOut.promptVersion,
      model: draftOut.model,
      provider: draftOut.provider,
      latencyMs: clsOut.latencyMs + draftOut.draftLatencyMs,
      costUsd: Number((clsOut.costUsd + draftOut.costUsd).toFixed(8)),
      policyWarnings: draftOut.draft.policyWarnings,
    });

    // Check controlled autonomy eligibility for safe categories
    const autonomy = store.getAutonomyState(interaction.predictedCategory);
    let autoSent = false;
    if (
      autonomy.autonomyEnabled &&
      !autonomy.safetyLocked &&
      !draftOut.draft.requiresHumanApproval &&
      draftOut.knowledgeStatus === "answered" &&
      draftOut.draft.policyWarnings.length === 0
    ) {
      store.recordReview({
        interactionId: interaction.interactionId,
        action: "approve",
        finalReply: interaction.generatedDraft,
      });
      autoSent = true;
    }

    return NextResponse.json({
      email,
      classification: clsOut.result,
      draft: draftOut.draft,
      interaction: store.getLatestForEmail(email.id) ?? interaction,
      autonomy: store.getAutonomyState(interaction.predictedCategory),
      autoSent,
    });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Internal error" },
      { status: 500 }
    );
  }
}
