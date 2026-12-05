import { NextResponse } from "next/server";
import { currentSession } from "@/lib/auth-server";
import { checkAllServices, serviceRequest } from "@/lib/backend";
import { getConfig } from "@/lib/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

interface GatewayModels {
  data?: Array<{ id: string; object?: string; healthy_upstreams?: number }>;
}

interface RegistryModels {
  data?: Array<{ id: number; kind: string; name: string; revision: string; licence: string; status: string }>;
}

export async function GET() {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "Not signed in" }, { status: 401 });
  const cfg = getConfig();
  const [services, models, audio, registry] = await Promise.all([
    checkAllServices(),
    serviceRequest<GatewayModels>(cfg.services.gateway, "/v1/models", { timeoutMs: 3000 }),
    serviceRequest<Record<string, unknown>>(cfg.services.audio, "/v1/info", { timeoutMs: 3000 }),
    serviceRequest<RegistryModels>(cfg.services.registry, "/v1/models", { timeoutMs: 3000 }),
  ]);
  return NextResponse.json({
    environment: cfg.environment,
    services,
    gatewayModels: models.ok ? (models.data?.data ?? []) : null,
    audioInfo: audio.ok ? audio.data : null,
    registeredModels: registry.ok ? (registry.data?.data ?? []) : null,
    errors: {
      models: models.error ?? null,
      audio: audio.error ?? null,
      registry: registry.error ?? null,
    },
  });
}
