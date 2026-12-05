import { redirect } from "next/navigation";
import { currentSession } from "@/lib/auth-server";
import { getConfig } from "@/lib/config";
import { getModes } from "@/lib/modes";
import { SignOutButton } from "@/components/sign-out-button";
import { ModeSelector } from "./mode-selector";

export const dynamic = "force-dynamic";

export default async function SelectModePage() {
  const session = await currentSession();
  if (!session) redirect("/login");
  const modes = getModes(getConfig());

  return (
    <div className="auth-page">
      <header className="auth-topbar">
        <div className="brand">
          <div className="brand-mark">MMA</div>
          <div className="brand-text">
            <strong>MMA Digital Labs</strong>
            <span>Voice Intelligence Platform</span>
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <div className="user-chip">
            <strong>{session.email}</strong>
            <span>{session.role}</span>
          </div>
          <SignOutButton />
        </div>
      </header>

      <main className="auth-center">
        <div className="mode-wrap">
          <div className="mode-header">
            <span className="badge badge-accent">Step 2 · Mode Selection</span>
            <h1>Select your console</h1>
            <p>
              Signed in as <strong>{session.fullName}</strong>. Choose which Voice Agents Console you want to open.
            </p>
          </div>
          <ModeSelector modes={modes} allowedModes={session.allowedModes} />
        </div>
      </main>

      <footer className="auth-footer">
        You can switch between modes anytime from the console header.
      </footer>
    </div>
  );
}
