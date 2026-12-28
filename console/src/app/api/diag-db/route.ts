import { NextResponse } from "next/server";
import { getConfig } from "@/lib/config";
import { pgConnectionString, pgSslOptions } from "@/lib/users";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * TEMPORARY diagnostic (remove after the login DB issue is resolved):
 * probes the configured DATABASE_URL plus alternate Supabase pooler
 * endpoints from the serverless runtime and reports which one connects.
 * Returns no credentials and no row data (only an admin-count).
 */
async function probe(label: string, url: string) {
  const { default: pg } = await import("pg");
  const client = new pg.Client({
    connectionString: pgConnectionString(url),
    connectionTimeoutMillis: 6000,
    query_timeout: 6000,
    ssl: pgSslOptions(url),
  });
  try {
    const t0 = Date.now();
    await client.connect();
    const res = await client.query<{ n: number }>("SELECT count(*)::int AS n FROM console_users");
    return { label, ok: true, ms: Date.now() - t0, consoleUsers: res.rows[0].n };
  } catch (err) {
    const e = err as Error & { code?: string };
    return { label, ok: false, code: e.code ?? null, message: e.message.split("\n")[0].slice(0, 200) };
  } finally {
    await client.end().catch(() => undefined);
  }
}

function swapped(base: URL, hostname: string, port: string): string {
  const u = new URL(base.toString());
  u.hostname = hostname;
  u.port = port;
  return u.toString();
}

export async function GET() {
  const cfg = getConfig();
  if (!cfg.databaseUrl) {
    return NextResponse.json({ environment: cfg.environment, hasDatabaseUrl: false });
  }
  const base = new URL(cfg.databaseUrl);
  const variants: Array<[string, string]> = [
    ["configured", cfg.databaseUrl],
    ["aws-1 transaction 6543", swapped(base, "aws-1-ap-south-1.pooler.supabase.com", "6543")],
    ["aws-0 session 5432", swapped(base, "aws-0-ap-south-1.pooler.supabase.com", "5432")],
    ["aws-1 session 5432", swapped(base, "aws-1-ap-south-1.pooler.supabase.com", "5432")],
  ];
  const results = [];
  for (const [label, url] of variants) {
    results.push(await probe(label, url));
  }
  return NextResponse.json({
    environment: cfg.environment,
    hasDatabaseUrl: true,
    configuredHost: base.hostname,
    configuredPort: base.port,
    results,
  });
}
