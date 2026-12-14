import { NextRequest, NextResponse } from "next/server";
import { getConfig } from "@/lib/env";

async function proxyTo(req: NextRequest, targetBase: string, pathSegments: string[]) {
  const targetUrl = `${targetBase}/${pathSegments.join("/")}${req.nextUrl.search}`;
  const headers: Record<string, string> = {};
  const ct = req.headers.get("content-type");
  if (ct) headers["content-type"] = ct;
  const rid = req.headers.get("x-request-id");
  if (rid) headers["x-request-id"] = rid;
  const apiKey = (process.env.INTERNAL_API_KEY ?? "").trim();
  if (apiKey) headers["X-API-Key"] = apiKey;

  try {
    const body = req.method === "GET" || req.method === "HEAD" ? undefined : await req.text();
    const upstream = await fetch(targetUrl, {
      method: req.method,
      headers,
      body,
      signal: AbortSignal.timeout(120_000),
    });
    const respCt = upstream.headers.get("content-type") ?? "application/json";
    const buf = await upstream.arrayBuffer();
    return new NextResponse(buf, {
      status: upstream.status,
      headers: { "content-type": respCt },
    });
  } catch (err) {
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Upstream service unreachable" },
      { status: 503 }
    );
  }
}

export async function GET(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  return proxyTo(req, getConfig().kbApiUrl, path);
}

export async function POST(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  return proxyTo(req, getConfig().kbApiUrl, path);
}
