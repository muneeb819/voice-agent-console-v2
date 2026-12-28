import { NextResponse } from "next/server";
import { currentSession } from "@/lib/auth-server";
import { getConfig } from "@/lib/config";
import { getModes } from "@/lib/modes";

export const runtime = "nodejs";

export async function GET() {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "Not signed in" }, { status: 401 });
  return NextResponse.json({ modes: getModes(getConfig()), currentMode: session.mode });
}
