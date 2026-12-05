import { NextResponse } from "next/server";
import { currentSession } from "@/lib/auth-server";
import { serviceRequest } from "@/lib/backend";
import { getConfig } from "@/lib/config";

export const runtime = "nodejs";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "Not signed in" }, { status: 401 });
  const { id } = await params;
  if (!/^[A-Za-z0-9_-]{8,64}$/.test(id)) {
    return NextResponse.json({ detail: "Invalid session id" }, { status: 400 });
  }
  let body: unknown;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON" }, { status: 400 });
  }
  const result = await serviceRequest(
    getConfig().services.runtime,
    `/v1/sessions/${encodeURIComponent(id)}/turns`,
    { method: "POST", body, timeoutMs: 45_000 },
  );
  return NextResponse.json(result.data ?? { detail: result.error }, { status: result.status });
}
