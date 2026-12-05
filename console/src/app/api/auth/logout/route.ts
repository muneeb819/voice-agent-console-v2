import { NextResponse } from "next/server";
import { getConfig } from "@/lib/config";
import { SESSION_COOKIE, sessionCookieOptions } from "@/lib/session";

export const runtime = "nodejs";

export async function POST() {
  const config = getConfig();
  const res = NextResponse.json({ ok: true, next: "/login" });
  res.cookies.set(SESSION_COOKIE, "", sessionCookieOptions(config.isProductionLike, 0));
  return res;
}
