export type Environment = "dev" | "test" | "staging" | "prod";
export type UserRole = "owner" | "admin" | "operator" | "qa" | "viewer";

export const DEV_SESSION_SECRET = "dev-only-mmavie-console-session-secret-change-me";
export const DEFAULT_DEV_EMAIL = "admin@mmavie.local";
export const DEFAULT_DEV_PASSWORD = "dev-console-admin-2026";

export interface EnvUser {
  email: string;
  fullName: string;
  role: UserRole;
  passwordHash: string;
}

export interface ServiceTarget {
  url: string;
  token: string;
}

export interface ConsoleConfig {
  environment: Environment;
  isProductionLike: boolean;
  sessionSecret: string;
  sessionTtlSeconds: number;
  databaseUrl: string;
  envUsers: EnvUser[];
  devEmail: string;
  devPassword: string;
  v1Url: string;
  v1Enabled: boolean;
  services: {
    gateway: ServiceTarget;
    runtime: ServiceTarget;
    audio: ServiceTarget;
    registry: ServiceTarget;
    speech: ServiceTarget;
  };
}

export class ConfigError extends Error {}

const ROLES: readonly UserRole[] = ["owner", "admin", "operator", "qa", "viewer"];

function parseEnvironment(raw: string | undefined): Environment {
  const value = (raw || "dev").trim();
  if (value === "dev" || value === "test" || value === "staging" || value === "prod") return value;
  throw new ConfigError(`Invalid MMAVIE_ENVIRONMENT '${value}' (expected dev, test, staging or prod)`);
}

function parseEnvUsers(raw: string | undefined): EnvUser[] {
  if (!raw?.trim()) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new ConfigError("CONSOLE_USERS_JSON must be valid JSON");
  }
  if (!Array.isArray(parsed)) throw new ConfigError("CONSOLE_USERS_JSON must be a JSON array");
  return parsed.map((item, i) => {
    const u = item as Partial<EnvUser>;
    if (!u.email || !u.passwordHash || !u.passwordHash.startsWith("scrypt$")) {
      throw new ConfigError(`CONSOLE_USERS_JSON[${i}] requires email and a scrypt$... passwordHash`);
    }
    const role = (u.role || "operator") as UserRole;
    if (!ROLES.includes(role)) throw new ConfigError(`CONSOLE_USERS_JSON[${i}] has invalid role '${role}'`);
    return {
      email: u.email.trim().toLowerCase(),
      fullName: (u.fullName || u.email.split("@")[0]).slice(0, 80),
      role,
      passwordHash: u.passwordHash,
    };
  });
}

export type EnvMap = Record<string, string | undefined>;

export function loadConfig(env: EnvMap = process.env): ConsoleConfig {
  const environment = parseEnvironment(env.MMAVIE_ENVIRONMENT);
  const isProductionLike = environment === "staging" || environment === "prod";
  const devDefaultsAllowed = !isProductionLike;

  const sessionSecret =
    env.CONSOLE_SESSION_SECRET || (devDefaultsAllowed ? DEV_SESSION_SECRET : "");
  if (
    !sessionSecret ||
    (isProductionLike && (sessionSecret.length < 32 || sessionSecret === DEV_SESSION_SECRET))
  ) {
    throw new ConfigError(
      "CONSOLE_SESSION_SECRET (>= 32 chars, non-dev) is required in staging/prod",
    );
  }

  const devEmail = (env.CONSOLE_DEV_EMAIL || DEFAULT_DEV_EMAIL).trim().toLowerCase();
  const devPassword = env.CONSOLE_DEV_PASSWORD || (devDefaultsAllowed ? DEFAULT_DEV_PASSWORD : "");
  const envUsers = parseEnvUsers(env.CONSOLE_USERS_JSON);
  const databaseUrl = env.MMAVIE_DATABASE_URL || env.DATABASE_URL || "";

  if (isProductionLike && !databaseUrl && envUsers.length === 0) {
    throw new ConfigError(
      "Staging/prod requires MMAVIE_DATABASE_URL (console_users table) or CONSOLE_USERS_JSON; dev login is disabled",
    );
  }

  const svc = (
    url: string | undefined,
    fallbackUrl: string,
    token: string | undefined,
    fallbackDevToken: string,
    label: string,
  ): ServiceTarget => {
    const resolvedToken = token ?? (devDefaultsAllowed ? fallbackDevToken : "");
    if (isProductionLike && (!resolvedToken || resolvedToken.startsWith("dev-") || resolvedToken.length < 32)) {
      throw new ConfigError(`${label} token must be a non-dev secret (>= 32 chars) in staging/prod`);
    }
    return { url: (url || fallbackUrl).replace(/\/+$/, ""), token: resolvedToken };
  };

  const v1Url = (env.CONSOLE_V1_URL || "").trim();
  if (v1Url && !/^https?:\/\//i.test(v1Url) && !v1Url.startsWith("/")) {
    throw new ConfigError("CONSOLE_V1_URL must be an http(s) URL or an absolute path");
  }

  // Sessions are stateless JWTs (no server-side revocation), so the TTL is
  // the revocation window for a stolen token or a role change. Default is
  // 12h; CONSOLE_SESSION_TTL_SECONDS may shorten it, capped at 7 days.
  const rawTtl = Number(env.CONSOLE_SESSION_TTL_SECONDS || "");
  const sessionTtlSeconds = Number.isFinite(rawTtl) && rawTtl > 0
    ? Math.min(Math.floor(rawTtl), 7 * 24 * 60 * 60)
    : 12 * 60 * 60;

  return {
    environment,
    isProductionLike,
    sessionSecret,
    sessionTtlSeconds,
    databaseUrl,
    envUsers,
    devEmail,
    devPassword,
    v1Url,
    v1Enabled: Boolean(v1Url) && env.CONSOLE_V1_ENABLED !== "false",
    services: {
      gateway: svc(env.MMAVIE_GATEWAY_URL, "http://127.0.0.1:8080", env.MMAVIE_GATEWAY_TOKEN, "dev-console-to-gateway", "MMAVIE_GATEWAY_TOKEN"),
      runtime: svc(env.MMAVIE_RUNTIME_URL, "http://127.0.0.1:8081", env.MMAVIE_RUNTIME_TOKEN, "dev-console-to-runtime", "MMAVIE_RUNTIME_TOKEN"),
      audio: svc(env.MMAVIE_AUDIO_URL, "http://127.0.0.1:8082", env.MMAVIE_AUDIO_TOKEN, "dev-console-to-audio", "MMAVIE_AUDIO_TOKEN"),
      registry: svc(env.MMAVIE_REGISTRY_URL, "http://127.0.0.1:8083", env.MMAVIE_REGISTRY_TOKEN, "dev-console-to-registry", "MMAVIE_REGISTRY_TOKEN"),
      speech: {
        url: (env.MMAVIE_SPEECH_URL || "http://127.0.0.1:8001").replace(/\/+$/, ""),
        token: env.MMAVIE_SPEECH_TOKEN || "",
      },
    },
  };
}

let cached: { key: string; config: ConsoleConfig } | null = null;

export function getConfig(): ConsoleConfig {
  const key = JSON.stringify([
    process.env.MMAVIE_ENVIRONMENT,
    process.env.CONSOLE_SESSION_SECRET,
    process.env.CONSOLE_SESSION_TTL_SECONDS,
    process.env.MMAVIE_DATABASE_URL,
    process.env.CONSOLE_USERS_JSON,
    process.env.CONSOLE_V1_URL,
    process.env.CONSOLE_V1_ENABLED,
    process.env.CONSOLE_DEV_EMAIL,
    process.env.CONSOLE_DEV_PASSWORD,
    process.env.MMAVIE_GATEWAY_URL,
    process.env.MMAVIE_GATEWAY_TOKEN,
    process.env.MMAVIE_RUNTIME_URL,
    process.env.MMAVIE_RUNTIME_TOKEN,
    process.env.MMAVIE_AUDIO_URL,
    process.env.MMAVIE_AUDIO_TOKEN,
    process.env.MMAVIE_REGISTRY_URL,
    process.env.MMAVIE_REGISTRY_TOKEN,
    process.env.MMAVIE_SPEECH_URL,
    process.env.MMAVIE_SPEECH_TOKEN,
  ]);
  if (!cached || cached.key !== key) {
    cached = { key, config: loadConfig() };
  }
  return cached.config;
}
