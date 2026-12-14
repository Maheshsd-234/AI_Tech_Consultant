import { NextResponse } from "next/server";
import { getConfig } from "@/lib/env";

export async function GET() {
  const cfg = getConfig();
  return NextResponse.json({
    kbApiUrl: cfg.kbApiUrl,
    scopeApiUrl: cfg.scopeApiUrl,
    llmProvider: cfg.llmProvider,
    fastModel: cfg.fastModel,
    smartModel: cfg.smartModel,
  });
}
