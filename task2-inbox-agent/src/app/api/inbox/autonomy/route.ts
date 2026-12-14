import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { FeedbackStore } from "@/feedback/store";
import { openInboxDb } from "@/lib/db";
import { getConfig } from "@/lib/env";
import { EmailCategorySchema } from "@/types";

const ToggleSchema = z.object({
  category: EmailCategorySchema,
  enabled: z.boolean(),
});

export async function GET() {
  const cfg = getConfig();
  const store = new FeedbackStore(openInboxDb(cfg.dbPath));
  return NextResponse.json({
    autonomy: store.listAutonomyStates(),
    interactions: store.listInteractions(50),
    auditLogs: store.listAuditLogs(40),
  });
}

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const parsed = ToggleSchema.safeParse(body);
    if (!parsed.success) {
      return NextResponse.json({ error: parsed.error.message }, { status: 400 });
    }
    const cfg = getConfig();
    const store = new FeedbackStore(openInboxDb(cfg.dbPath));
    const updated = store.setCategoryAutonomy(parsed.data.category, parsed.data.enabled);
    return NextResponse.json({ updated, autonomy: store.listAutonomyStates() });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Cannot toggle autonomy" },
      { status: 400 }
    );
  }
}
