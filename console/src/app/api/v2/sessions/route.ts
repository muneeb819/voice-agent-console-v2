import { NextResponse } from "next/server";
import { currentSession } from "@/lib/auth-server";
import { serviceRequest } from "@/lib/backend";
import { getConfig } from "@/lib/config";

export const runtime = "nodejs";

export async function POST(req: Request) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "Not signed in" }, { status: 401 });
  let body: unknown;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON" }, { status: 400 });
  }
  const result = await serviceRequest(getConfig().services.runtime, "/v1/sessions", {
    method: "POST",
    body,
    timeoutMs: 15_000,
  });
  return NextResponse.json(result.data ?? { detail: result.error }, { status: result.status });
}
