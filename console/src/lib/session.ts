import { SignJWT, jwtVerify } from "jose";
import type { UserRole } from "./config";
import type { ModeId } from "./modes";

export const SESSION_COOKIE = "mmavie_console_session";
const ISSUER = "mmavie-console";
const AUDIENCE = "mmavie-console-ui";

export interface SessionUser {
  sub: string;
  email: string;
  fullName: string;
  role: UserRole;
  mode: ModeId | null;
  allowedModes: ModeId[];
}

function keyFor(secret: string): Uint8Array {
  return new TextEncoder().encode(secret);
}

export async function signSession(
  user: SessionUser,
  secret: string,
  ttlSeconds: number = 7 * 24 * 60 * 60,
): Promise<string> {
  return new SignJWT({
    email: user.email,
    fullName: user.fullName,
    role: user.role,
    mode: user.mode,
    allowedModes: user.allowedModes,
  })
    .setProtectedHeader({ alg: "HS256", typ: "JWT" })
    .setSubject(user.sub)
    .setIssuer(ISSUER)
    .setAudience(AUDIENCE)
    .setIssuedAt()
    .setExpirationTime(`${ttlSeconds}s`)
    .sign(keyFor(secret));
}

export async function verifySession(token: string, secret: string): Promise<SessionUser | null> {
  if (!token || token.length > 4096) return null;
  try {
    const { payload } = await jwtVerify(token, keyFor(secret), {
      issuer: ISSUER,
      audience: AUDIENCE,
    });
    if (
      typeof payload.sub !== "string" ||
      typeof payload.email !== "string" ||
      typeof payload.fullName !== "string"
    ) {
      return null;
    }
    const mode = payload.mode === "v1" || payload.mode === "v2" ? payload.mode : null;
    const allowedModes: ModeId[] = Array.isArray(payload.allowedModes)
      ? payload.allowedModes.filter((m): m is ModeId => m === "v1" || m === "v2")
      : ["v1", "v2"];
    return {
      sub: payload.sub,
      email: payload.email,
      fullName: payload.fullName,
      role: (payload.role as UserRole) || "operator",
      mode,
      allowedModes,
    };
  } catch {
    return null;
  }
}

export function sessionCookieOptions(isProductionLike: boolean, maxAge?: number) {
  return {
    httpOnly: true,
    sameSite: "lax" as const,
    secure: isProductionLike,
    path: "/",
    ...(maxAge === undefined ? {} : { maxAge }),
  };
}
