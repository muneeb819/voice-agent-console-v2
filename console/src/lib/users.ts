import crypto from "node:crypto";
import type { ConsoleConfig, UserRole } from "./config";
import { hashPassword, verifyPassword } from "./password";
import type { ModeId } from "./modes";
import type { SessionUser } from "./session";

export interface StoredUser {
  id: string;
  email: string;
  fullName: string;
  role: UserRole;
  active: boolean;
  allowedModes: ModeId[];
  passwordHash: string;
}

let dummyHashPromise: Promise<string> | null = null;
function dummyHash(): Promise<string> {
  if (!dummyHashPromise) dummyHashPromise = hashPassword("dummy-password-for-timing-only");
  return dummyHashPromise;
}

/**
 * TLS options for the Console database connection. `pg` does not honour the
 * libpq `sslmode` semantics in connection strings, so map them explicitly:
 *   - sslmode=verify-ca / verify-full  -> verify server identity (needs a CA
 *     bundle, see MMAVIE_DATABASE_SSL_CA; without one verification fails closed).
 *   - sslmode=require, or a Supabase/pooler host -> encrypt WITHOUT identity
 *     verification. Supabase pooler certificates chain to Supabase's private
 *     CA, so `rejectUnauthorized: true` fails every connection with
 *     SELF_SIGNED_CERT_IN_CHAIN (verified live against Vercel). For verified
 *     TLS to Supabase, download the project CA (Supabase dashboard ->
 *     Project Settings -> Database -> SSL configuration) and set
 *     MMAVIE_DATABASE_SSL_CA to its PEM contents.
 *   - anything else (local Postgres) -> no TLS.
 */
export function pgSslOptions(
  databaseUrl: string,
): { rejectUnauthorized: boolean; ca?: string } | false | undefined {
  if (/[?&]sslmode=disable/i.test(databaseUrl)) return false;
  const verifyMode = /[?&]sslmode=(verify-ca|verify-full)/i.test(databaseUrl);
  const needsSsl =
    verifyMode ||
    /[?&]sslmode=require/i.test(databaseUrl) ||
    /(^|@)[^/]*supabase\.(co|com)/i.test(databaseUrl) ||
    /(^|@)[^/]*pooler\.supabase\.com/i.test(databaseUrl);
  if (!needsSsl) return undefined;
  const ca = (process.env.MMAVIE_DATABASE_SSL_CA || "").trim();
  if (ca) return { ca, rejectUnauthorized: true };
  return { rejectUnauthorized: verifyMode };
}

/**
 * Connection string handed to `pg`, with `sslmode` (and the libpq-compat
 * flag) removed. pg >= 8.13 (pg-connection-string) maps
 * sslmode=require/prefer/verify-ca to an EMPTY ssl object that clobbers any
 * explicit `ssl` config — and an empty object means "verify against system
 * roots", which rejects Supabase's private-CA pooler certificates with
 * SELF_SIGNED_CERT_IN_CHAIN. Proven live on Vercel: an explicit
 * { rejectUnauthorized: false } was silently overridden by the string.
 * TLS policy therefore lives ONLY in pgSslOptions(); the string passed to
 * pg must not carry an sslmode for pg to misinterpret.
 */
export function pgConnectionString(databaseUrl: string): string {
  try {
    const u = new URL(databaseUrl);
    u.searchParams.delete("sslmode");
    u.searchParams.delete("uselibpqcompat");
    return u.toString();
  } catch {
    return databaseUrl;
  }
}

async function lookupPostgres(
  config: ConsoleConfig,
  email: string,
): Promise<StoredUser | null | undefined> {
  if (!config.databaseUrl) return undefined;
  const { default: pg } = await import("pg");
  const client = new pg.Client({
    connectionString: pgConnectionString(config.databaseUrl),
    connectionTimeoutMillis: 5000,
    query_timeout: 5000,
    ssl: pgSslOptions(config.databaseUrl),
  });
  try {
    await client.connect();
    const res = await client.query<{
      id: string;
      email: string;
      full_name: string;
      role: UserRole;
      active: boolean;
      allowed_modes: string[];
      password_hash: string;
    }>(
      `SELECT id, email, full_name, role, active, allowed_modes, password_hash
       FROM console_users
       WHERE lower(email) = $1
       LIMIT 1`,
      [email],
    );
    const row = res.rows[0];
    if (!row) return null;
    return {
      id: row.id,
      email: row.email.toLowerCase(),
      fullName: row.full_name,
      role: row.role,
      active: row.active,
      allowedModes: (row.allowed_modes || []).filter((m): m is ModeId => m === "v1" || m === "v2"),
      passwordHash: row.password_hash,
    };
  } finally {
    await client.end().catch(() => undefined);
  }
}

function fromEnv(config: ConsoleConfig): StoredUser[] {
  const users: StoredUser[] = config.envUsers.map((u) => ({
    id: `env:${crypto.createHash("sha256").update(u.email).digest("hex").slice(0, 24)}`,
    email: u.email,
    fullName: u.fullName,
    role: u.role,
    active: true,
    allowedModes: ["v1", "v2"],
    passwordHash: u.passwordHash,
  }));
  if (!config.isProductionLike && config.devEmail && config.devPassword) {
    users.push({
      id: "dev-bootstrap-admin",
      email: config.devEmail,
      fullName: "Dev Administrator",
      role: "owner",
      active: true,
      allowedModes: ["v1", "v2"],
      passwordHash: `plain-dev$${config.devPassword}`,
    });
  }
  return users;
}

export async function findUser(config: ConsoleConfig, rawEmail: string): Promise<StoredUser | null> {
  const email = rawEmail.trim().toLowerCase();
  if (config.databaseUrl) {
    // Connection/SQL errors propagate so staging/prod fails closed instead of falling back.
    const dbUser = await lookupPostgres(config, email);
    if (dbUser) return dbUser;
    if (config.isProductionLike) return null;
  }
  return fromEnv(config).find((u) => u.email === email) ?? null;
}

export async function authenticate(
  config: ConsoleConfig,
  rawEmail: string,
  password: string,
): Promise<SessionUser | null> {
  const email = rawEmail.trim().toLowerCase();
  if (!email || email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    // Still burn one scrypt round so malformed emails don't short-circuit timing.
    await verifyPassword(password || "x", await dummyHash());
    return null;
  }
  const user = await findUser(config, email);
  if (!user) {
    await verifyPassword(password, await dummyHash());
    return null;
  }
  let ok = false;
  if (user.passwordHash.startsWith("plain-dev$") && !config.isProductionLike) {
    const expected = Buffer.from(user.passwordHash.slice("plain-dev$".length));
    const actual = Buffer.from(password);
    ok = expected.length === actual.length && crypto.timingSafeEqual(expected, actual);
  } else {
    ok = await verifyPassword(password, user.passwordHash);
  }
  if (!ok || !user.active) return null;
  return {
    sub: user.id,
    email: user.email,
    fullName: user.fullName,
    role: user.role,
    mode: null,
    allowedModes: user.allowedModes.length ? user.allowedModes : ["v2"],
  };
}

export async function recordLogin(config: ConsoleConfig, userId: string): Promise<void> {
  if (!config.databaseUrl || userId.startsWith("dev-") || userId.startsWith("env:")) return;
  const { default: pg } = await import("pg");
  const client = new pg.Client({
    connectionString: pgConnectionString(config.databaseUrl),
    connectionTimeoutMillis: 5000,
    query_timeout: 5000,
    ssl: pgSslOptions(config.databaseUrl),
  });
  try {
    await client.connect();
    await client.query("UPDATE console_users SET last_login_at = now() WHERE id = $1", [userId]);
    await client.query(
      "INSERT INTO audit_log (actor, action, target, detail) VALUES ($1, 'console.login', $1, '{}'::jsonb)",
      [userId],
    );
  } catch {
    // Login already succeeded; an audit timestamp failure must not strand the operator.
  } finally {
    await client.end().catch(() => undefined);
  }
}
