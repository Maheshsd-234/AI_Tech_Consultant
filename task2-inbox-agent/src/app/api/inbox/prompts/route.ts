import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { PROMPT_VERSIONS } from "@/drafting/prompts";
import { FeedbackStore } from "@/feedback/store";
import { openInboxDb } from "@/lib/db";
import { getConfig } from "@/lib/env";

export async function GET() {
  const cfg = getConfig();
  const store = new FeedbackStore(openInboxDb(cfg.dbPath));
  return NextResponse.json({
    activeVersion: store.getActivePromptVersion(),
    versions: Object.values(PROMPT_VERSIONS),
  });
}

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const parsed = z.object({ version: z.string().min(1) }).safeParse(body);
    if (!parsed.success) {
      return NextResponse.json({ error: parsed.error.message }, { status: 400 });
    }
    const cfg = getConfig();
    const store = new FeedbackStore(openInboxDb(cfg.dbPath));
    const activeVersion = store.setActivePromptVersion(parsed.data.version);
    return NextResponse.json({ activeVersion });
  } catch (err) {
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Invalid prompt version" },
      { status: 400 }
    );
  }
}
