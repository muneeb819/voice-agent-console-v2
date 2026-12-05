import { NextResponse } from "next/server";
import { currentSession } from "@/lib/auth-server";

export const runtime = "nodejs";

export async function GET() {
  const user = await currentSession();
  return NextResponse.json({ authenticated: Boolean(user), user });
}
