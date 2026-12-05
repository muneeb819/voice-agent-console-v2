"use client";

import { useState } from "react";
import { SAMPLE_AGENT, SAMPLE_POLICY } from "@/lib/sample-specs";

interface SessionEvent {
  type: string;
  turn: number;
  rule?: string;
  action?: string;
  detail?: string;
  name?: string;
  executed?: boolean;
  result?: string;
  reason?: string;
  disposition?: string | null;
  time_to_first_token_ms?: number;
  text?: string;
}

interface TurnResponse {
  session_id: string;
  status: "active" | "ended";
  action: "continue" | "transfer" | "end_call";
  turn?: number;
  sentences: string[];
  disclosures?: Array<{ rule: string; text: string }>;
  blocked_sentences?: number;
  facts: Record<string, { value: string; quote: string; turn: number }>;
  disposition: string | null;
  cancelled?: boolean;
  events: SessionEvent[];
  detail?: unknown;
}

interface ChatLine {
  id: number;
  role: "bot" | "caller" | "disclosure" | "system";
  text: string;
}

const QUICK_TURNS = [
  { label: "Normal reply", text: "Hi Maya, yes I have a quick moment. How does this work?" },
  { label: "Transfer request (gate test)", text: "Can you transfer me to a live agent please?" },
  { label: "Age fact + consent", text: "I am 68 years old and yes, you can connect me with an agent." },
  { label: "Stop / DNC test", text: "Please stop calling me and remove me from your list." },
];

let lineSeq = 1;

export function SimulatorClient() {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [status, setStatus] = useState<"idle" | "active" | "ended">("idle");
  const [action, setAction] = useState<string>("—");
  const [lines, setLines] = useState<ChatLine[]>([]);
  const [events, setEvents] = useState<SessionEvent[]>([]);
  const [facts, setFacts] = useState<TurnResponse["facts"]>({});
  const [disposition, setDisposition] = useState<string | null>(null);
  const [blockedCount, setBlockedCount] = useState(0);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [startedAt, setStartedAt] = useState<number>(0);

  function addLines(next: Omit<ChatLine, "id">[]) {
    setLines((prev) => [...prev, ...next.map((l) => ({ ...l, id: lineSeq++ }))]);
  }

  function applyResponse(data: TurnResponse) {
    const disclosureTexts = new Set((data.disclosures || []).map((d) => d.text));
    const nextLines: Omit<ChatLine, "id">[] = [];
    for (const d of data.disclosures || []) {
      nextLines.push({ role: "disclosure", text: d.text });
    }
    for (const s of data.sentences || []) {
      if (!disclosureTexts.has(s)) nextLines.push({ role: "bot", text: s });
    }
    if (data.cancelled) nextLines.push({ role: "system", text: "Turn output cancelled by barge-in before playback." });
    if (data.blocked_sentences) {
      nextLines.push({
        role: "system",
        text: `Output filter blocked ${data.blocked_sentences} sentence(s) before TTS.`,
      });
    }
    if (data.action === "transfer") nextLines.push({ role: "system", text: "Action: TRANSFER to live agent authorized." });
    if (data.status === "ended") {
      nextLines.push({
        role: "system",
        text: `Call ended${data.disposition ? ` · Disposition: ${data.disposition}` : ""}`,
      });
    }
    addLines(nextLines);
    setStatus(data.status);
    setAction(data.action);
    setFacts(data.facts || {});
    setDisposition(data.disposition ?? null);
    if (data.blocked_sentences) setBlockedCount((c) => c + data.blocked_sentences!);
    setEvents((prev) => [...prev, ...(data.events || [])]);
  }

  async function startCall() {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/v2/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          agent: SAMPLE_AGENT,
          policy: SAMPLE_POLICY,
          transport: "browser",
          lead_timezone: "America/New_York",
          enforce_calling_window: false,
        }),
      });
      const data = (await res.json()) as TurnResponse;
      if (!res.ok) {
        setError(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data));
        return;
      }
      setSessionId(data.session_id);
      setLines([{ id: lineSeq++, role: "system", text: `Session ${data.session_id} started · browser transport` }]);
      setEvents([]);
      setFacts({});
      setDisposition(null);
      setBlockedCount(0);
      setStartedAt(Date.now());
      applyResponse(data);
    } catch {
      setError("Could not reach Agent Runtime. Start the Python stack (gateway, llm-fake, agent-runtime).");
    } finally {
      setBusy(false);
    }
  }

  async function sendTurn(raw?: string) {
    const text = (raw ?? input).trim();
    if (!text || !sessionId || busy || status !== "active") return;
    setBusy(true);
    setError(null);
    setInput("");
    addLines([{ role: "caller", text }]);
    try {
      const res = await fetch(`/api/v2/sessions/${sessionId}/turns`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          stt_model: SAMPLE_AGENT.models.stt.alias,
          end_of_speech_to_final_ms: 0,
          elapsed_s: Math.round((Date.now() - startedAt) / 1000),
        }),
      });
      const data = (await res.json()) as TurnResponse;
      if (!res.ok) {
        setError(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data));
        return;
      }
      applyResponse(data);
    } catch {
      setError("Turn request failed.");
    } finally {
      setBusy(false);
    }
  }

  async function bargeIn() {
    if (!sessionId || status !== "active") return;
    const res = await fetch(`/api/v2/sessions/${sessionId}/barge-in`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ speech_to_silence_ms: 0 }),
    });
    if (res.ok) {
      addLines([{ role: "system", text: "Barge-in signalled — pending bot audio generation invalidated." }]);
      const data = (await res.json()) as { event?: SessionEvent };
      if (data.event) setEvents((prev) => [...prev, data.event!]);
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Testing Simulator</h1>
          <p>Real turns through Agent Runtime → PolicyEngine → Gateway → LLM. No mock policy responses.</p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          {status === "active" ? (
            <button type="button" className="btn btn-ghost btn-sm" onClick={bargeIn}>
              Barge-in
            </button>
          ) : null}
          <button type="button" className="btn btn-primary btn-sm" onClick={startCall} disabled={busy}>
            {status === "idle" ? "Start test call" : "Restart test call"}
          </button>
        </div>
      </div>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      <div className="stat-grid">
        <div className="card">
          <div className="stat-label">Session</div>
          <div className="stat-value" style={{ fontSize: 16 }}>{sessionId || "Not started"}</div>
          <div className="stat-sub">Agent {SAMPLE_AGENT.agent_id} v{SAMPLE_AGENT.version} · {SAMPLE_POLICY.campaign_id} v{SAMPLE_POLICY.version}</div>
        </div>
        <div className="card">
          <div className="stat-label">Call status</div>
          <div className="stat-value" style={{ fontSize: 20, textTransform: "capitalize" }}>{status}</div>
          <div className="stat-sub">Last action: {action}</div>
        </div>
        <div className="card">
          <div className="stat-label">Disposition</div>
          <div className="stat-value" style={{ fontSize: 22 }}>{disposition || "—"}</div>
          <div className="stat-sub">{blockedCount} blocked sentence(s)</div>
        </div>
        <div className="card">
          <div className="stat-label">Verified caller facts</div>
          <div className="stat-value">{Object.keys(facts).length}</div>
          <div className="stat-sub">Required for transfer: age_band + transfer_consent</div>
        </div>
      </div>

      <div className="sim-grid">
        <div className="card">
          <h2 className="section-title">Conversation</h2>
          <div className="transcript">
            {lines.length === 0 ? (
              <p className="muted" style={{ margin: "auto", textAlign: "center" }}>
                Click <strong>Start test call</strong> to create a runtime session and play opening disclosures.
              </p>
            ) : (
              lines.map((l) => (
                <div key={l.id} className={`msg msg-${l.role}`}>
                  <span className="msg-label">
                    {l.role === "bot" ? "Agent (TTS queue)" : l.role === "caller" ? "Caller (STT final)" : l.role === "disclosure" ? "Verbatim disclosure" : "Runtime"}
                  </span>
                  {l.text}
                </div>
              ))
            )}
          </div>
          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              sendTurn();
            }}
          >
            <input
              className="input"
              placeholder={status === "active" ? "Type what the caller says…" : "Start a test call first"}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={status !== "active" || busy}
            />
            <button type="submit" className="btn btn-primary" disabled={status !== "active" || busy || !input.trim()}>
              {busy ? "…" : "Send"}
            </button>
          </form>
          <div className="quick-row">
            {QUICK_TURNS.map((q) => (
              <button
                key={q.label}
                type="button"
                className="btn btn-ghost btn-sm"
                disabled={status !== "active" || busy}
                onClick={() => sendTurn(q.text)}
              >
                {q.label}
              </button>
            ))}
          </div>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          <div className="card">
            <h2 className="section-title">Caller facts (quote-verified)</h2>
            {Object.keys(facts).length === 0 ? (
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>No caller-stated facts verified yet.</p>
            ) : (
              <dl className="kv">
                {Object.entries(facts).map(([k, v]) => (
                  <div key={k} style={{ display: "contents" }}>
                    <dt className="mono">{k}</dt>
                    <dd>
                      <strong>{v.value}</strong>
                      <div className="faint" style={{ fontSize: 11.5 }}>&ldquo;{v.quote}&rdquo; (turn {v.turn})</div>
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </div>

          <div className="card">
            <h2 className="section-title">Session events &amp; policy decisions</h2>
            <div className="event-list">
              {events.length === 0 ? (
                <p className="muted" style={{ margin: 0, fontSize: 13 }}>Events appear here as turns execute.</p>
              ) : (
                [...events].reverse().map((ev, i) => (
                  <div key={`${ev.type}-${ev.turn}-${i}`} className="event-item">
                    <div className="event-top">
                      <span className="mono" style={{ fontWeight: 700 }}>
                        t{ev.turn} · {ev.rule || ev.name || ev.type}
                      </span>
                      <span
                        className={`badge ${
                          ev.action === "block" || ev.action === "end_call"
                            ? "badge-danger"
                            : ev.action === "play_disclosure" || ev.action === "set_disposition"
                              ? "badge-warn"
                              : "badge-accent"
                        }`}
                      >
                        {ev.action || ev.type}
                      </span>
                    </div>
                    <div className="event-detail">
                      {ev.detail ||
                        ev.result ||
                        ev.text ||
                        ev.reason ||
                        (ev.time_to_first_token_ms !== undefined
                          ? `TTFT ${ev.time_to_first_token_ms.toFixed(1)} ms`
                          : "")}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
