import { NextRequest, NextResponse } from "next/server";
import { FeedbackStore } from "@/feedback/store";
import { openInboxDb } from "@/lib/db";
import { loadEmailsDataset } from "@/lib/email-repo";
import { getConfig } from "@/lib/env";

export async function GET(req: NextRequest) {
  const cfg = getConfig();
  const db = openInboxDb(cfg.dbPath);
  const store = new FeedbackStore(db);
  const emails = loadEmailsDataset();
  const split = req.nextUrl.searchParams.get("split");

  const filtered = split ? emails.filter((e) => e.split === split) : emails;
  const enriched = filtered.map((email) => ({
    ...email,
    latestInteraction: store.getLatestForEmail(email.id),
  }));

  return NextResponse.json({
    emails: enriched,
    total: emails.length,
    autonomy: store.listAutonomyStates(),
    activePromptVersion: store.getActivePromptVersion(),
    recentAuditLogs: store.listAuditLogs(25),
  });
}
