import assert from "node:assert/strict";
import test from "node:test";
import {
  ConfigError,
  DEFAULT_DEV_EMAIL,
  DEFAULT_DEV_PASSWORD,
  DEV_SESSION_SECRET,
  loadConfig,
} from "../src/lib/config";
import { getModes, resolveModeTarget } from "../src/lib/modes";
import { hashPassword, verifyPassword } from "../src/lib/password";
import { checkLoginAllowed, clearLoginFailures, recordLoginFailure } from "../src/lib/rate-limit";
import { signSession, verifySession } from "../src/lib/session";
import { authenticate, pgConnectionString, pgSslOptions } from "../src/lib/users";
import { clientIp } from "../src/lib/auth-server";

test("config: dev defaults allow local bootstrap login", () => {
  const cfg = loadConfig({ MMAVIE_ENVIRONMENT: "dev" });
  assert.equal(cfg.environment, "dev");
  assert.equal(cfg.isProductionLike, false);
  assert.equal(cfg.devEmail, DEFAULT_DEV_EMAIL);
  assert.equal(cfg.services.runtime.url, "http://127.0.0.1:8081");
});

test("config: staging/prod fail closed without a real session secret", () => {
  assert.throws(() => loadConfig({ MMAVIE_ENVIRONMENT: "prod" }), ConfigError);
  assert.throws(
    () =>
      loadConfig({
        MMAVIE_ENVIRONMENT: "staging",
        CONSOLE_SESSION_SECRET: DEV_SESSION_SECRET,
        CONSOLE_USERS_JSON: "[]",
      }),
    ConfigError,
  );
});

test("config: prod rejects dev tokens and dev password bootstrap", () => {
  assert.throws(
    () =>
      loadConfig({
        MMAVIE_ENVIRONMENT: "prod",
        CONSOLE_SESSION_SECRET: "x".repeat(48),
        MMAVIE_DATABASE_URL: "postgresql://localhost/mmavie",
        MMAVIE_GATEWAY_TOKEN: "g".repeat(40),
        MMAVIE_AUDIO_TOKEN: "a".repeat(40),
        MMAVIE_REGISTRY_TOKEN: "r".repeat(40),
        MMAVIE_RUNTIME_TOKEN: "dev-console-to-runtime",
      }),
    /non-dev secret/,
  );
});

test("password: scrypt format matches V1 user-store and verifies constant-time", async () => {
  const hash = await hashPassword("a-long-enough-passphrase");
  assert.match(hash, /^scrypt\$[0-9a-f]{32}\$[0-9a-f]{128}$/);
  assert.equal(await verifyPassword("a-long-enough-passphrase", hash), true);
  assert.equal(await verifyPassword("wrong-passphrase-1234", hash), false);
  assert.equal(await verifyPassword("a-long-enough-passphrase", "not-a-hash"), false);
  await assert.rejects(() => hashPassword("short"), /15-200/);
});

test("session: login starts with mode=null; selecting V2 signs mode=v2; tampering fails", async () => {
  const secret = "test-secret-that-is-long-enough-for-hs256!";
  const user = { sub: "u1", email: "op@mmavie.local", fullName: "Op", role: "operator" as const, mode: null, allowedModes: ["v1", "v2"] as ("v1" | "v2")[] };
  const loginToken = await signSession(user, secret);
  const decoded = await verifySession(loginToken, secret);
  assert.equal(decoded?.mode, null);
  assert.equal(decoded?.email, "op@mmavie.local");

  const v2Token = await signSession({ ...user, mode: "v2" }, secret);
  assert.equal((await verifySession(v2Token, secret))?.mode, "v2");
  assert.equal(await verifySession(`${v2Token}x`, secret), null);
  assert.equal(await verifySession(v2Token, "different-secret-long-enough-for-hs256!!"), null);
});

test("modes: V1 is option 1 (pending until details supplied), V2 is option 2 (active)", () => {
  const modes = getModes({});
  assert.equal(modes.length, 2);
  assert.deepEqual(
    modes.map((m) => [m.order, m.title, m.status]),
    [
      [1, "Voice Agents Console", "pending"],
      [2, "Voice Agents Console - V2", "available"],
    ],
  );
  assert.equal(resolveModeTarget("v2", {}).ok, true);
  assert.equal(resolveModeTarget("v1", {}).ok, false);
  assert.equal(resolveModeTarget("v3", {}).ok, false);

  const withV1 = resolveModeTarget("v1", { v1Url: "https://v1.example.com", v1Enabled: true });
  assert.deepEqual(withV1, {
    ok: true,
    mode: "v1",
    href: "https://v1.example.com",
    external: true,
  });
});

test("auth: dev bootstrap authenticates in dev, rejects wrong password, never runs in prod", async () => {
  const dev = loadConfig({ MMAVIE_ENVIRONMENT: "dev" });
  const user = await authenticate(dev, "  ADMIN@MMAVIE.LOCAL ", DEFAULT_DEV_PASSWORD);
  assert.equal(user?.email, DEFAULT_DEV_EMAIL);
  assert.equal(user?.mode, null);
  assert.equal(await authenticate(dev, DEFAULT_DEV_EMAIL, "wrong-password"), null);
  assert.equal(await authenticate(dev, "nobody@mmavie.local", DEFAULT_DEV_PASSWORD), null);

  const prodCfg = loadConfig({
    MMAVIE_ENVIRONMENT: "prod",
    CONSOLE_SESSION_SECRET: "s".repeat(48),
    MMAVIE_GATEWAY_TOKEN: "g".repeat(40),
    MMAVIE_RUNTIME_TOKEN: "t".repeat(40),
    MMAVIE_AUDIO_TOKEN: "a".repeat(40),
    MMAVIE_REGISTRY_TOKEN: "r".repeat(40),
    CONSOLE_USERS_JSON: JSON.stringify([
      {
        email: "real@mmavie.io",
        fullName: "Real User",
        role: "admin",
        passwordHash: await hashPassword("production-passphrase-1"),
      },
    ]),
  });
  assert.equal(await authenticate(prodCfg, DEFAULT_DEV_EMAIL, DEFAULT_DEV_PASSWORD), null);
  assert.equal((await authenticate(prodCfg, "real@mmavie.io", "production-passphrase-1"))?.role, "admin");
});

test("rate-limit: blocks after repeated failures and resets on success", () => {
  const key = "127.0.0.1:test@example.com";
  for (let i = 0; i < 10; i += 1) {
    assert.equal(checkLoginAllowed(key), true);
    recordLoginFailure(key);
  }
  assert.equal(checkLoginAllowed(key), false);
  clearLoginFailures(key);
  assert.equal(checkLoginAllowed(key), true);
});

test("config: session TTL defaults to 12h and is capped at 7 days", () => {
  assert.equal(loadConfig({ MMAVIE_ENVIRONMENT: "dev" }).sessionTtlSeconds, 12 * 60 * 60);
  assert.equal(
    loadConfig({ MMAVIE_ENVIRONMENT: "dev", CONSOLE_SESSION_TTL_SECONDS: "3600" }).sessionTtlSeconds,
    3600,
  );
  assert.equal(
    loadConfig({ MMAVIE_ENVIRONMENT: "dev", CONSOLE_SESSION_TTL_SECONDS: "99999999" }).sessionTtlSeconds,
    7 * 24 * 60 * 60,
  );
});

test("pgSslOptions: Supabase chains to a private CA, so require = encrypt-without-verify", () => {
  // Regression (live Vercel failure): rejectUnauthorized:true against a Supabase
  // pooler fails with SELF_SIGNED_CERT_IN_CHAIN. sslmode=require (and bare
  // Supabase hosts) must encrypt without identity verification; only explicit
  // verify-ca/verify-full (or a configured CA bundle) turns verification on.
  const savedCa = process.env.MMAVIE_DATABASE_SSL_CA;
  delete process.env.MMAVIE_DATABASE_SSL_CA;
  try {
    assert.deepEqual(pgSslOptions("postgresql://u:p@db.abc.supabase.co:5432/postgres"), { rejectUnauthorized: false });
    assert.deepEqual(pgSslOptions("postgresql://u:p@aws-0.pooler.supabase.com:6543/postgres?sslmode=require"), { rejectUnauthorized: false });
    assert.deepEqual(pgSslOptions("postgresql://u:p@db.internal:5432/db?sslmode=require"), { rejectUnauthorized: false });
    assert.deepEqual(pgSslOptions("postgresql://u:p@db.internal:5432/db?sslmode=verify-full"), { rejectUnauthorized: true });
    assert.equal(pgSslOptions("postgresql://u:p@127.0.0.1:5432/mmavie"), undefined);
    assert.equal(pgSslOptions("postgresql://u:p@db.internal:5432/db?sslmode=disable"), false);
    process.env.MMAVIE_DATABASE_SSL_CA = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----";
    assert.deepEqual(pgSslOptions("postgresql://u:p@aws-0.pooler.supabase.com:6543/postgres?sslmode=require"), {
      ca: "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----",
      rejectUnauthorized: true,
    });
  } finally {
    if (savedCa === undefined) delete process.env.MMAVIE_DATABASE_SSL_CA;
    else process.env.MMAVIE_DATABASE_SSL_CA = savedCa;
  }
});

test("pgConnectionString: sslmode stripped so pg cannot clobber explicit ssl config", () => {
  // Regression (live Vercel failure): pg-connection-string maps sslmode=require to
  // an empty ssl object that overrides our explicit ssl options, forcing
  // verification against system roots -> SELF_SIGNED_CERT_IN_CHAIN on Supabase.
  assert.equal(
    pgConnectionString("postgresql://u:p@aws-0.pooler.supabase.com:6543/postgres?sslmode=require"),
    "postgresql://u:p@aws-0.pooler.supabase.com:6543/postgres",
  );
  const kept = new URL(
    pgConnectionString("postgresql://u:p@db.internal:5432/db?sslmode=verify-full&connect_timeout=5"),
  );
  assert.equal(kept.searchParams.get("sslmode"), null);
  assert.equal(kept.searchParams.get("connect_timeout"), "5");
  assert.equal(
    pgConnectionString("postgresql://u:p@127.0.0.1:5432/mmavie"),
    "postgresql://u:p@127.0.0.1:5432/mmavie",
  );
  assert.equal(pgConnectionString("not a url"), "not a url");
});

test("clientIp: forwarding headers ignored unless CONSOLE_TRUST_PROXY=true", () => {
  const req = new Request("http://localhost/login", {
    headers: { "x-forwarded-for": "1.2.3.4, 10.0.0.1" },
  });
  delete process.env.CONSOLE_TRUST_PROXY;
  assert.equal(clientIp(req), "direct");
  process.env.CONSOLE_TRUST_PROXY = "true";
  try {
    assert.equal(clientIp(req), "1.2.3.4");
  } finally {
    delete process.env.CONSOLE_TRUST_PROXY;
  }
});
