import { NextResponse } from "next/server";
import { currentSession } from "@/lib/auth-server";
import { serviceRequest } from "@/lib/backend";
import { getConfig } from "@/lib/config";

export const runtime = "nodejs";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ kind: string }> },
) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "Not signed in" }, { status: 401 });
  const { kind } = await params;
  if (kind !== "agent-version" && kind !== "campaign-policy") {
    return NextResponse.json({ detail: "Unknown contract kind" }, { status: 404 });
  }
  let body: unknown;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON" }, { status: 400 });
  }
  const result = await serviceRequest(getConfig().services.runtime, `/v1/validate/${kind}`, {
    method: "POST",
    body,
  });
  return NextResponse.json(result.data ?? { detail: result.error }, { status: result.status });
}
