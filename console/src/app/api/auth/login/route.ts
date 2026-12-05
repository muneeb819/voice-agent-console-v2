import { NextResponse } from "next/server";
import { clientIp } from "@/lib/auth-server";
import { getConfig } from "@/lib/config";
import { checkLoginAllowed, clearLoginFailures, recordLoginFailure } from "@/lib/rate-limit";
import { SESSION_COOKIE, sessionCookieOptions, signSession } from "@/lib/session";
import { authenticate, recordLogin } from "@/lib/users";

export const runtime = "nodejs";

export async function POST(req: Request) {
  const config = getConfig();
  let body: { email?: unknown; password?: unknown };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ ok: false, error: "Invalid request body" }, { status: 400 });
  }
  const email = typeof body.email === "string" ? body.email : "";
  const password = typeof body.password === "string" ? body.password : "";
  const rateKey = `${clientIp(req)}:${email.trim().toLowerCase().slice(0, 254)}`;

  if (!checkLoginAllowed(rateKey)) {
    return NextResponse.json(
      { ok: false, error: "Too many sign-in attempts. Try again in a few minutes." },
      { status: 429 },
    );
  }

  let user;
  try {
    user = await authenticate(config, email, password);
  } catch (err) {
    console.error("console auth backend error (failing closed):", (err as Error).message);
    return NextResponse.json(
      { ok: false, error: "Sign-in service is temporarily unavailable." },
      { status: 503 },
    );
  }
  if (!user) {
    recordLoginFailure(rateKey);
    return NextResponse.json(
      { ok: false, error: "Invalid email or password." },
      { status: 401 },
    );
  }

  clearLoginFailures(rateKey);
  await recordLogin(config, user.sub);
  // Always land on mode selection after login, even if a previous session had chosen a mode.
  const token = await signSession({ ...user, mode: null }, config.sessionSecret, config.sessionTtlSeconds);
  const res = NextResponse.json({ ok: true, next: "/select-mode", user });
  res.cookies.set(
    SESSION_COOKIE,
    token,
    sessionCookieOptions(config.isProductionLike, config.sessionTtlSeconds),
  );
  return res;
}
