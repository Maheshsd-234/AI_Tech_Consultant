import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { FeedbackStore } from "@/feedback/store";
import { KnowledgeBrainClient } from "@/knowledge-client/client";
import { openInboxDb } from "@/lib/db";
import { getConfig } from "@/lib/env";

const ReviewSchema = z.object({
  interactionId: z.string().min(1),
  action: z.enum(["approve", "edit", "reject", "escalate"]),
  finalReply: z.string().optional(),
  correctionReason: z.string().optional(),
  questionForExpert: z.string().optional(),
});

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const parsed = ReviewSchema.safeParse(body);
    if (!parsed.success) {
      return NextResponse.json({ error: parsed.error.message }, { status: 400 });
    }
    const cfg = getConfig();
    const db = openInboxDb(cfg.dbPath);
    const store = new FeedbackStore(db);

    const out = store.recordReview(parsed.data);

    let escalationId: string | undefined;
    if (parsed.data.action === "escalate") {
      const kbClient = new KnowledgeBrainClient({ baseUrl: cfg.kbApiUrl });
      const esc = await kbClient.createEscalation({
        question: parsed.data.questionForExpert || out.interaction.summary,
        reason: parsed.data.correctionReason || "Escalated by human reviewer in Inbox Agent",
        evidence: out.interaction.retrievedSources,
      });
      if (esc.ok) escalationId = esc.escalationId;
    }

    return NextResponse.json({
      ...out,
      escalationId,
      allAutonomy: store.listAutonomyStates(),
      recentAuditLogs: store.listAuditLogs(25),
    });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Review error" },
      { status: 400 }
    );
  }
}
