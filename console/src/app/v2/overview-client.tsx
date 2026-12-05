"use client";

import Link from "next/link";
import { RefreshButton, ServicesTable, useStatus } from "@/components/status-dashboard";

const PHASES = [
  { n: 1, name: "Independent Infrastructure Foundation", status: "done", note: "Contracts, Gateway, DB v1, CI, ADRs" },
  { n: 2, name: "Independent Speech Services", status: "blocked", note: "Relay + bench ready; awaiting AWS L40S GPU host" },
  { n: 3, name: "Self-Hosted LLM Engine (vLLM)", status: "blocked", note: "Awaiting GPU host; fake LLM in dev" },
  { n: 4, name: "Call Engine: Policy + Runtime + Media", status: "active", note: "Policy engine + conversation loop live; SIP/RTP media next" },
  { n: 5, name: "Model Management & Voice Cloning", status: "planned", note: "Registry base done; approvals + clone workflow" },
  { n: 6, name: "Voice Agent Console V2 UI", status: "active", note: "Dual-mode entry + live status/simulator/validators; studios follow" },
  { n: 7, name: "Telephony & ViciBox Integration", status: "planned", note: "SIP/RTP edge opens to ViciBox IP only" },
  { n: 8, name: "Load Testing & Production Rollout", status: "planned", note: "10/25/50-call recorded load tests" },
];

function badgeFor(status: string) {
  if (status === "done") return <span className="badge badge-ok">Done</span>;
  if (status === "active") return <span className="badge badge-accent">In progress</span>;
  if (status === "blocked") return <span className="badge badge-warn">Waiting on GPU</span>;
  return <span className="badge">Planned</span>;
}

export function OverviewClient() {
  const { data, loading, updatedAt, refresh } = useStatus();
  const readyCount = data?.services.filter((s) => s.ready).length ?? 0;
  const totalServices = data?.services.length ?? 5;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Voice Agents Console - V2</h1>
          <p>Current deployment and files · Self-hosted MMA Voice Intelligence Engine.</p>
        </div>
        <RefreshButton onClick={refresh} updatedAt={updatedAt} />
      </div>

      <div className="stat-grid">
        <div className="card">
          <div className="stat-label">Active Mode</div>
          <div className="stat-value" style={{ fontSize: 20 }}>Console V2</div>
          <div className="stat-sub">
            <Link href="/select-mode" style={{ color: "var(--accent)" }}>Switch console mode →</Link>
          </div>
        </div>
        <div className="card">
          <div className="stat-label">Services Ready</div>
          <div className="stat-value">{loading ? "…" : `${readyCount}/${totalServices}`}</div>
          <div className="stat-sub">Live /healthz + /readyz probes</div>
        </div>
        <div className="card">
          <div className="stat-label">Gateway Aliases</div>
          <div className="stat-value">{data?.gatewayModels ? data.gatewayModels.length : "—"}</div>
          <div className="stat-sub">
            {data?.errors.models ? "Gateway unreachable" : "Healthy internal routes"}
          </div>
        </div>
        <div className="card">
          <div className="stat-label">Pinned Models</div>
          <div className="stat-value">{data?.registeredModels ? data.registeredModels.length : "—"}</div>
          <div className="stat-sub">
            {data?.errors.registry ? "Registry offline (needs Postgres)" : "Revision + licence recorded"}
          </div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 18 }}>
        <h2 className="section-title">Service health</h2>
        {data ? (
          <ServicesTable services={data.services} />
        ) : (
          <p className="muted">Probing services…</p>
        )}
      </div>

      <div className="grid-2">
        <div className="card">
          <h2 className="section-title">Roadmap status</h2>
          <div className="phase-list">
            {PHASES.map((p) => (
              <div key={p.n} className="phase-row">
                <div>
                  <strong>Phase {p.n} · {p.name}</strong>
                  <span className="desc">{p.note}</span>
                </div>
                {badgeFor(p.status)}
              </div>
            ))}
          </div>
        </div>

        <div className="card">
          <h2 className="section-title">Live tools in this workspace</h2>
          <div className="phase-list">
            <Link href="/v2/simulator" className="phase-row">
              <div>
                <strong>Testing Simulator</strong>
                <span className="desc">Exercise stop/DNC, transfer gate, output filter and disclosures on real runtime turns.</span>
              </div>
              <span style={{ color: "var(--accent)" }}>Open →</span>
            </Link>
            <Link href="/v2/validators" className="phase-row">
              <div>
                <strong>Contract Validators</strong>
                <span className="desc">Validate agent versions and campaign policies against contract v1.0.</span>
              </div>
              <span style={{ color: "var(--accent)" }}>Open →</span>
            </Link>
            <Link href="/v2/infrastructure" className="phase-row">
              <div>
                <strong>Infrastructure</strong>
                <span className="desc">Inspect Gateway route health, Audio Engine ports and pinned model licences.</span>
              </div>
              <span style={{ color: "var(--accent)" }}>Open →</span>
            </Link>
          </div>
          <div className="alert alert-info" style={{ marginTop: 16, marginBottom: 0 }}>
            Voice Agents Console (V1) remains untouched. Once V1 deployment details are provided, Option 1 on the
            Mode Selection screen will route into V1.
          </div>
        </div>
      </div>
    </>
  );
}
