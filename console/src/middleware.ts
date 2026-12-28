import { NextResponse, type NextRequest } from "next/server";
import { loadConfig } from "./lib/config";
import { SESSION_COOKIE, verifySession } from "./lib/session";

export async function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl;
  const config = loadConfig(process.env);
  const token = req.cookies.get(SESSION_COOKIE)?.value;
  const session = token ? await verifySession(token, config.sessionSecret) : null;

  const isProtected = pathname.startsWith("/v2") || pathname.startsWith("/select-mode");
  if (isProtected && !session) {
    const login = new URL("/login", req.url);
    login.searchParams.set("reason", "auth");
    return NextResponse.redirect(login);
  }
  if (pathname === "/login" && session) {
    return NextResponse.redirect(new URL("/select-mode", req.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/login", "/select-mode", "/v2/:path*"],
};
