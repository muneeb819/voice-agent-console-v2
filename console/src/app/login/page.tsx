import { DEFAULT_DEV_EMAIL, DEFAULT_DEV_PASSWORD, getConfig } from "@/lib/config";
import { LoginForm } from "./login-form";

export const dynamic = "force-dynamic";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ reason?: string }>;
}) {
  const { reason } = await searchParams;
  const config = getConfig();
  const showDevHint =
    !config.isProductionLike &&
    !config.databaseUrl &&
    config.envUsers.length === 0;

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
        <span className="badge">Dual-Mode Console</span>
      </header>

      <main className="auth-center">
        <div className="card login-card">
          <span className="badge badge-accent">Operator Sign In</span>
          <h1>Voice Agents Console</h1>
          <p className="sub">Sign in with your email and password, then choose your console workspace.</p>
          {reason === "auth" ? (
            <div className="alert alert-info">Please sign in to continue.</div>
          ) : null}
          <LoginForm />
          {showDevHint ? (
            <div className="alert alert-warn" style={{ marginTop: 18, marginBottom: 0 }}>
              <strong>Local dev login only</strong> (refused in staging/prod)
              <div className="mono" style={{ marginTop: 6, fontSize: 12 }}>
                Email: {DEFAULT_DEV_EMAIL}
                <br />
                Password: {DEFAULT_DEV_PASSWORD}
              </div>
            </div>
          ) : null}
        </div>
      </main>

      <footer className="auth-footer">
        Voice Agents Console (V1) &amp; Voice Agents Console - V2 · Self-hosted control plane
      </footer>
    </div>
  );
}
