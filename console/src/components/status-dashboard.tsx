"use client";

import { useCallback, useEffect, useState } from "react";
import type { ServiceHealth } from "@/lib/backend";

export interface StatusPayload {
  environment: string;
  services: ServiceHealth[];
  gatewayModels: Array<{ id: string; healthy_upstreams?: number }> | null;
  audioInfo: {
    sip_udp?: number;
    audiosocket_tcp?: number;
    rtp_udp?: [number, number];
    max_calls?: number;
    media_enabled?: boolean;
  } | null;
  registeredModels: Array<{
    id: number;
    kind: string;
    name: string;
    revision: string;
    licence: string;
    status: string;
  }> | null;
  errors: { models: string | null; audio: string | null; registry: string | null };
}

export function useStatus() {
  const [data, setData] = useState<StatusPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await fetch("/api/v2/status", { cache: "no-store" });
      if (res.ok) {
        setData(await res.json());
        setUpdatedAt(new Date());
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 15_000);
    return () => clearInterval(timer);
  }, [refresh]);

  return { data, loading, updatedAt, refresh };
}

export function RefreshButton({
  onClick,
  updatedAt,
}: {
  onClick: () => void;
  updatedAt: Date | null;
}) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
      {updatedAt ? (
        <span className="faint" style={{ fontSize: 12 }}>
          Updated {updatedAt.toLocaleTimeString()}
        </span>
      ) : null}
      <button type="button" className="btn btn-sm" onClick={onClick}>
        Refresh
      </button>
    </div>
  );
}

export function ServicesTable({ services }: { services: ServiceHealth[] }) {
  return (
    <table className="table">
      <thead>
        <tr>
          <th>Service</th>
          <th>Scope</th>
          <th>Liveness</th>
          <th>Readiness</th>
          <th>Latency</th>
          <th>Detail</th>
        </tr>
      </thead>
      <tbody>
        {services.map((s) => (
          <tr key={s.id}>
            <td>
              <strong>{s.name}</strong>
            </td>
            <td className="muted">{s.phase}</td>
            <td>
              <span className={`badge ${s.live ? "badge-ok" : "badge-danger"}`}>
                <span className="dot" />
                {s.live ? "Live" : "Down"}
              </span>
            </td>
            <td>
              <span className={`badge ${s.ready ? "badge-ok" : s.live ? "badge-warn" : "badge-danger"}`}>
                {s.ready ? "Ready" : "Not ready"}
              </span>
            </td>
            <td className="mono muted">{s.latencyMs.toFixed(1)} ms</td>
            <td className="muted">{s.detail}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
