import { getConfig, type ServiceTarget } from "./config";

export interface ServiceHealth {
  id: "gateway" | "runtime" | "audio" | "registry" | "speech";
  name: string;
  phase: string;
  live: boolean;
  ready: boolean;
  statusCode: number | null;
  latencyMs: number;
  detail: string;
}

const SERVICE_META: Record<
  ServiceHealth["id"],
  { name: string; phase: string; target: () => ServiceTarget }
> = {
  gateway: { name: "MMA AI Gateway", phase: "Phase 1 + 2 relay", target: () => getConfig().services.gateway },
  runtime: { name: "MMA Agent Runtime", phase: "Phase 4 · Policy + conversation loop", target: () => getConfig().services.runtime },
  audio: { name: "MMA Real-Time Audio Engine", phase: "Phase 4 · Media shell", target: () => getConfig().services.audio },
  registry: { name: "MMA Model Management", phase: "Phase 1 + 5 registry", target: () => getConfig().services.registry },
  speech: { name: "MMA Speech Engine", phase: "Phase 2 · Fake backend in dev", target: () => getConfig().services.speech },
};

async function probe(url: string, timeoutMs = 2000): Promise<{ ok: boolean; code: number | null; ms: number; detail: string }> {
  const start = performance.now();
  try {
    const res = await fetch(url, { signal: AbortSignal.timeout(timeoutMs), cache: "no-store" });
    const ms = Math.round((performance.now() - start) * 10) / 10;
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as Record<string, unknown>;
      if (typeof body.status === "string") detail = body.status;
      if (body.checks && typeof body.checks === "object") {
        const failed = Object.entries(body.checks as Record<string, { ok?: boolean; detail?: string }>)
          .filter(([, v]) => v && v.ok === false)
          .map(([k, v]) => `${k}: ${v.detail || "not ready"}`);
        if (failed.length) detail = failed.join("; ");
      }
    } catch {
      // Non-JSON health body; status code is enough.
    }
    return { ok: res.ok, code: res.status, ms, detail };
  } catch {
    return {
      ok: false,
      code: null,
      ms: Math.round((performance.now() - start) * 10) / 10,
      detail: "unreachable",
    };
  }
}

export async function checkService(id: ServiceHealth["id"]): Promise<ServiceHealth> {
  const meta = SERVICE_META[id];
  const base = meta.target().url;
  const [live, ready] = await Promise.all([probe(`${base}/healthz`), probe(`${base}/readyz`)]);
  return {
    id,
    name: meta.name,
    phase: meta.phase,
    live: live.ok,
    ready: ready.ok,
    statusCode: ready.code ?? live.code,
    latencyMs: Math.max(live.ms, ready.ms),
    detail: live.ok ? ready.detail : live.detail,
  };
}

export async function checkAllServices(): Promise<ServiceHealth[]> {
  return Promise.all(
    (Object.keys(SERVICE_META) as ServiceHealth["id"][]).map((id) => checkService(id)),
  );
}

export interface ApiResult<T = unknown> {
  ok: boolean;
  status: number;
  data: T | null;
  error?: string;
}

export async function serviceRequest<T = unknown>(
  target: ServiceTarget,
  path: string,
  init: { method?: string; body?: unknown; timeoutMs?: number } = {},
): Promise<ApiResult<T>> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (target.token) headers.Authorization = `Bearer ${target.token}`;
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  try {
    const res = await fetch(`${target.url}${path}`, {
      method: init.method || "GET",
      headers,
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      signal: AbortSignal.timeout(init.timeoutMs ?? 30_000),
      cache: "no-store",
    });
    const text = await res.text();
    let data: unknown = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = { raw: text.slice(0, 500) };
    }
    if (!res.ok) {
      const detail =
        data && typeof data === "object" && "detail" in data
          ? JSON.stringify((data as { detail: unknown }).detail)
          : `HTTP ${res.status}`;
      return { ok: false, status: res.status, data: data as T, error: detail };
    }
    return { ok: true, status: res.status, data: data as T };
  } catch (err) {
    const message = err instanceof Error && err.name === "TimeoutError" ? "upstream timeout" : "service unreachable";
    return { ok: false, status: 502, data: null, error: message };
  }
}
