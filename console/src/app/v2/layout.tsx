import Link from "next/link";
import { redirect } from "next/navigation";
import { currentSession } from "@/lib/auth-server";
import { getConfig } from "@/lib/config";
import { SignOutButton } from "@/components/sign-out-button";
import { SidebarNav } from "./sidebar-nav";

export const dynamic = "force-dynamic";

export default async function V2Layout({ children }: { children: React.ReactNode }) {
  const session = await currentSession();
  if (!session) redirect("/login");
  if (!session.allowedModes.includes("v2")) redirect("/select-mode");
  const config = getConfig();

  return (
    <div className="shell">
      <aside className="sidebar">
        <Link href="/v2" className="brand" style={{ padding: "2px 6px" }}>
          <div className="brand-mark">MMA</div>
          <div className="brand-text">
            <strong>Voice Agents Console</strong>
            <span>V2 · MMA-VIE Engine</span>
          </div>
        </Link>
        <SidebarNav />
      </aside>
      <div className="main-col">
        <header className="topbar">
          <div className="topbar-left">
            <span className="badge badge-accent">Voice Agents Console - V2</span>
            <span className={`badge ${config.isProductionLike ? "badge-ok" : "badge-warn"}`}>
              {config.environment}
            </span>
          </div>
          <div className="topbar-actions">
            <Link href="/select-mode" className="btn btn-ghost btn-sm">
              ⇄ Switch mode
            </Link>
            <div className="user-chip">
              <strong>{session.email}</strong>
              <span>{session.role}</span>
            </div>
            <SignOutButton />
          </div>
        </header>
        <main className="content">{children}</main>
      </div>
    </div>
  );
}
