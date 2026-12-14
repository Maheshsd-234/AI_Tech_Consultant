import { NextRequest, NextResponse } from "next/server";
import {
  createSessionToken,
  SESSION_COOKIE_NAME,
  verifyPassword,
  verifySessionToken,
} from "@/lib/auth";
import { loadDotenv } from "@/lib/env";

export async function GET(req: NextRequest) {
  loadDotenv();
  const appPassword = (process.env.APP_PASSWORD ?? "").trim();
  if (!appPassword) {
    return NextResponse.json({ authRequired: false, authenticated: true });
  }
  const secret = (process.env.SESSION_SECRET ?? appPassword).trim();
  const token = req.cookies.get(SESSION_COOKIE_NAME)?.value;
  const authenticated = await verifySessionToken(token, secret);
  return NextResponse.json({ authRequired: true, authenticated });
}

export async function POST(req: NextRequest) {
  loadDotenv();
  const appPassword = (process.env.APP_PASSWORD ?? "").trim();
  if (!appPassword) {
    return NextResponse.json({ ok: true, authRequired: false });
  }
  const body = (await req.json().catch(() => ({}))) as { password?: string };
  if (!verifyPassword(String(body.password ?? ""), appPassword)) {
    return NextResponse.json({ error: "Invalid access password" }, { status: 401 });
  }
  const secret = (process.env.SESSION_SECRET ?? appPassword).trim();
  const token = await createSessionToken(secret);
  const resp = NextResponse.json({ ok: true });
  resp.cookies.set(SESSION_COOKIE_NAME, token, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: 7 * 24 * 60 * 60,
  });
  return resp;
}

export async function DELETE() {
  const resp = NextResponse.json({ ok: true });
  resp.cookies.delete(SESSION_COOKIE_NAME);
  return resp;
}
