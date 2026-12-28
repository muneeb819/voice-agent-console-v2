import { NextResponse } from "next/server";
import { currentSession } from "@/lib/auth-server";
import { getConfig } from "@/lib/config";
import { resolveModeTarget } from "@/lib/modes";
import { SESSION_COOKIE, sessionCookieOptions, signSession } from "@/lib/session";

export const runtime = "nodejs";

export async function POST(req: Request) {
  const session = await currentSession();
  if (!session) {
    return NextResponse.json({ ok: false, error: "Not signed in" }, { status: 401 });
  }
  let body: { mode?: unknown };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ ok: false, error: "Invalid request body" }, { status: 400 });
  }
  const mode = typeof body.mode === "string" ? body.mode : "";
  const config = getConfig();
  const target = resolveModeTarget(mode, config);
  if (!target.ok) {
    return NextResponse.json({ ok: false, error: target.reason }, { status: 409 });
  }
  if (!session.allowedModes.includes(target.mode)) {
    return NextResponse.json(
      { ok: false, error: "Your account does not have access to this console mode." },
      { status: 403 },
    );
  }
  const token = await signSession(
    { ...session, mode: target.mode },
    config.sessionSecret,
    config.sessionTtlSeconds,
  );
  const res = NextResponse.json({
    ok: true,
    mode: target.mode,
    href: target.href,
    external: target.external,
  });
  res.cookies.set(
    SESSION_COOKIE,
    token,
    sessionCookieOptions(config.isProductionLike, config.sessionTtlSeconds),
  );
  return res;
}
