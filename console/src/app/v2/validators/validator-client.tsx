"use client";

import { useState } from "react";

type Kind = "agent-version" | "campaign-policy";

interface ValidationIssue {
  loc?: Array<string | number>;
  msg?: string;
  type?: string;
}

export function ValidatorClient({
  initialAgent,
  initialPolicy,
}: {
  initialAgent: string;
  initialPolicy: string;
}) {
  const [kind, setKind] = useState<Kind>("agent-version");
  const [texts, setTexts] = useState<Record<Kind, string>>({
    "agent-version": initialAgent,
    "campaign-policy": initialPolicy,
  });
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ status: number; body: unknown } | null>(null);

  async function validate() {
    setBusy(true);
    setResult(null);
    let parsed: unknown;
    try {
      parsed = JSON.parse(texts[kind]);
    } catch (err) {
      setResult({ status: 0, body: { detail: `Invalid JSON: ${(err as Error).message}` } });
      setBusy(false);
      return;
    }
    try {
      const res = await fetch(`/api/v2/validate/${kind}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(parsed),
      });
      const body = await res.json();
      setResult({ status: res.status, body });
    } catch {
      setResult({ status: 502, body: { detail: "Agent Runtime unreachable" } });
    } finally {
      setBusy(false);
    }
  }

  const body = result?.body as
    | { valid?: boolean; hard_rules?: Record<string, number>; detail?: string | ValidationIssue[] }
    | undefined;
  const issues = Array.isArray(body?.detail) ? body.detail : [];

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Contract Validators</h1>
          <p>Validated by the Agent Runtime using the same contracts that execute calls.</p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button
            type="button"
            className={`btn btn-sm ${kind === "agent-version" ? "btn-primary" : "btn-ghost"}`}
            onClick={() => { setKind("agent-version"); setResult(null); }}
          >
            Agent Version
          </button>
          <button
            type="button"
            className={`btn btn-sm ${kind === "campaign-policy" ? "btn-primary" : "btn-ghost"}`}
            onClick={() => { setKind("campaign-policy"); setResult(null); }}
          >
            Campaign Policy
          </button>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <h2 className="section-title" style={{ margin: 0 }}>
              {kind === "agent-version" ? "AgentVersion JSON" : "CampaignPolicy JSON"}
            </h2>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => {
                try {
                  setTexts({ ...texts, [kind]: JSON.stringify(JSON.parse(texts[kind]), null, 2) });
                } catch {
                  // leave as-is when invalid JSON
                }
              }}
            >
              Format
            </button>
          </div>
          <textarea
            className="textarea"
            spellCheck={false}
            value={texts[kind]}
            onChange={(e) => setTexts({ ...texts, [kind]: e.target.value })}
          />
          <div style={{ marginTop: 12 }}>
            <button type="button" className="btn btn-primary" onClick={validate} disabled={busy}>
              {busy ? "Validating…" : "Validate against Agent Runtime"}
            </button>
          </div>
        </div>

        <div className="card">
          <h2 className="section-title">Runtime verdict</h2>
          {!result ? (
            <p className="muted">Edit the JSON and run validation to see the runtime&apos;s contract check.</p>
          ) : result.status === 200 && body?.valid ? (
            <div>
              <div className="alert alert-info" style={{ borderColor: "rgba(52,211,153,0.35)", background: "var(--ok-bg)", color: "var(--ok)" }}>
                <strong>Valid contract v1.0</strong> — accepted by Agent Runtime.
              </div>
              {body.hard_rules ? (
                <dl className="kv">
                  {Object.entries(body.hard_rules).map(([k, v]) => (
                    <div key={k} style={{ display: "contents" }}>
                      <dt>{k.replace(/_/g, " ")}</dt>
                      <dd className="mono">{v}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}
              <pre className="mono" style={{ fontSize: 12, color: "var(--muted)", whiteSpace: "pre-wrap" }}>
                {JSON.stringify(result.body, null, 2)}
              </pre>
            </div>
          ) : (
            <div>
              <div className="alert alert-danger">
                <strong>Rejected</strong> (HTTP {result.status || "client"})
              </div>
              {issues.length > 0 ? (
                <div className="event-list">
                  {issues.map((issue, i) => (
                    <div key={i} className="event-item">
                      <div className="mono" style={{ color: "var(--danger)", marginBottom: 3 }}>
                        {(issue.loc || []).join(" → ")}
                      </div>
                      <div className="event-detail">{issue.msg}</div>
                    </div>
                  ))}
                </div>
              ) : (
                <pre className="mono" style={{ fontSize: 12, color: "var(--muted)", whiteSpace: "pre-wrap" }}>
                  {JSON.stringify(result.body, null, 2)}
                </pre>
              )}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
