import { cookies } from "next/headers";
import { getConfig } from "./config";
import { SESSION_COOKIE, verifySession, type SessionUser } from "./session";

export async function currentSession(): Promise<SessionUser | null> {
  const store = await cookies();
  const token = store.get(SESSION_COOKIE)?.value;
  if (!token) return null;
  return verifySession(token, getConfig().sessionSecret);
}

/**
 * Client IP for rate limiting. Forwarding headers are only honoured when
 * CONSOLE_TRUST_PROXY=true (set it on Vercel, where the platform sets
 * x-forwarded-for — never on a directly exposed server, where any client
 * could spoof the header and rotate identities to bypass login throttling).
 */
export function clientIp(req: Request): string {
  if (process.env.CONSOLE_TRUST_PROXY !== "true") return "direct";
  const fwd = req.headers.get("x-forwarded-for");
  if (fwd) return fwd.split(",")[0].trim().slice(0, 64);
  return (req.headers.get("x-real-ip") || "unknown").slice(0, 64);
}
