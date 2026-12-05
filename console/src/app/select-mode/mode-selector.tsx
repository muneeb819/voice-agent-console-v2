"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import type { ConsoleMode, ModeId } from "@/lib/modes";

export function ModeSelector({
  modes,
  allowedModes,
}: {
  modes: ConsoleMode[];
  allowedModes: ModeId[];
}) {
  const router = useRouter();
  const [busyMode, setBusyMode] = useState<ModeId | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function choose(mode: ConsoleMode) {
    if (busyMode) return;
    if (!allowedModes.includes(mode.id)) {
      setNotice("Your account does not have access to this console mode.");
      return;
    }
    if (mode.status !== "available") {
      setNotice(
        "Voice Agents Console (V1) will be connected here once you share the V1 deployment details. Open Voice Agents Console - V2 to use the current deployment.",
      );
      return;
    }
    setBusyMode(mode.id);
    setNotice(null);
    try {
      const res = await fetch("/api/auth/mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: mode.id }),
      });
      const data = (await res.json()) as {
        ok?: boolean;
        href?: string;
        external?: boolean;
        error?: string;
      };
      if (!res.ok || !data.ok || !data.href) {
        setNotice(data.error || "This mode is not available yet.");
        setBusyMode(null);
        return;
      }
      if (data.external) {
        window.location.assign(data.href);
        return;
      }
      router.push(data.href);
      router.refresh();
    } catch {
      setNotice("Could not reach the console server.");
      setBusyMode(null);
    }
  }

  return (
    <div>
      {notice ? <div className="alert alert-warn">{notice}</div> : null}
      <div className="mode-grid">
        {modes.map((mode) => {
          const permitted = allowedModes.includes(mode.id);
          const available = mode.status === "available" && permitted;
          const badge = !permitted ? "No access" : mode.badge;
          return (
            <section
              key={mode.id}
              className={`card mode-card ${available ? "mode-available" : "mode-pending"}`}
              aria-label={mode.title}
            >
              <div className="mode-card-top">
                <span className="mode-order">Option {mode.order}</span>
                <span className={`badge ${available ? "badge-ok" : "badge-warn"}`}>
                  <span className="dot" />
                  {badge}
                </span>
              </div>
              <h2>{mode.title}</h2>
              <p className="mode-tagline">{mode.tagline}</p>
              <p className="mode-desc">{mode.description}</p>
              <ul className="mode-highlights">
                {mode.highlights.map((h) => (
                  <li key={h}>{h}</li>
                ))}
              </ul>
              <button
                type="button"
                className={`btn btn-block ${available ? "btn-primary" : "btn-ghost"}`}
                onClick={() => choose(mode)}
                disabled={busyMode !== null}
                aria-disabled={!available}
              >
                {busyMode === mode.id
                  ? "Opening…"
                  : !permitted
                    ? "Not enabled for your account"
                    : available
                      ? `Open ${mode.title} →`
                      : "Pending V1 connection details"}
              </button>
            </section>
          );
        })}
      </div>
    </div>
  );
}
