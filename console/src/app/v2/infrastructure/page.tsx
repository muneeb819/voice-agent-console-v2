"use client";

import { RefreshButton, ServicesTable, useStatus } from "@/components/status-dashboard";

export default function InfrastructurePage() {
  const { data, loading, updatedAt, refresh } = useStatus();

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Infrastructure Monitoring</h1>
          <p>Read-only live probes against the internal V2 services (refreshes every 15s).</p>
        </div>
        <RefreshButton onClick={refresh} updatedAt={updatedAt} />
      </div>

      <div className="card" style={{ marginBottom: 18 }}>
        <h2 className="section-title">Service liveness &amp; readiness</h2>
        {loading && !data ? <p className="muted">Loading…</p> : null}
        {data ? <ServicesTable services={data.services} /> : null}
      </div>

      <div className="grid-2" style={{ marginBottom: 18 }}>
        <div className="card">
          <h2 className="section-title">Gateway model routes</h2>
          {data?.gatewayModels ? (
            <table className="table">
              <thead>
                <tr>
                  <th>Alias</th>
                  <th>Healthy upstreams</th>
                </tr>
              </thead>
              <tbody>
                {data.gatewayModels.map((m) => (
                  <tr key={m.id}>
                    <td className="mono">{m.id}</td>
                    <td>
                      <span className={`badge ${m.healthy_upstreams ? "badge-ok" : "badge-danger"}`}>
                        {m.healthy_upstreams ?? 0} healthy
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="muted">Gateway unreachable — start the local stack to see routes.</p>
          )}
        </div>

        <div className="card">
          <h2 className="section-title">Audio Engine edge</h2>
          {data?.audioInfo ? (
            <dl className="kv">
              <dt>Media path</dt>
              <dd>
                <span className={`badge ${data.audioInfo.media_enabled ? "badge-ok" : "badge-warn"}`}>
                  {data.audioInfo.media_enabled ? "Enabled" : "Shell (Phase 4 media pending)"}
                </span>
              </dd>
              <dt>SIP UDP</dt>
              <dd className="mono">{data.audioInfo.sip_udp}</dd>
              <dt>AudioSocket TCP</dt>
              <dd className="mono">{data.audioInfo.audiosocket_tcp}</dd>
              <dt>RTP UDP range</dt>
              <dd className="mono">{data.audioInfo.rtp_udp?.join(" – ")}</dd>
              <dt>Max calls / host</dt>
              <dd className="mono">{data.audioInfo.max_calls}</dd>
            </dl>
          ) : (
            <p className="muted">Audio Engine unreachable.</p>
          )}
        </div>
      </div>

      <div className="card">
        <h2 className="section-title">Model Registry (pinned revisions &amp; licences)</h2>
        {data?.registeredModels && data.registeredModels.length > 0 ? (
          <table className="table">
            <thead>
              <tr>
                <th>Kind</th>
                <th>Name</th>
                <th>Revision</th>
                <th>Licence</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {data.registeredModels.map((m) => (
                <tr key={m.id}>
                  <td className="mono">{m.kind}</td>
                  <td>{m.name}</td>
                  <td className="mono">{m.revision.slice(0, 16)}</td>
                  <td>{m.licence}</td>
                  <td><span className="badge">{m.status}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="muted">
            {data?.errors.registry
              ? "Model Registry is offline or has no database connection. Start PostgreSQL + migrations to register models."
              : "No models registered yet — run scripts/register_models.py on the GPU host."}
          </p>
        )}
      </div>
    </>
  );
}
