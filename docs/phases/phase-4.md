# Phase 4 progress report — Policy engine (part 1) & conversation loop (part 2)

- **Updated:** 2026-12-05
- **Part 1 PR:** [#3](https://github.com/muneeb819/voice-agent-console-v2/pull/3) — `PolicyEngine` (merged 2026-11-22)
- **Part 2 branch:** `arena/053a0a7e-voice-agent-console-v2` — `ConversationEngine`, Postgres recorder, dual-mode Console entry

## 1. Completed work

| Deliverable | Status |
| --- | --- |
| `PolicyEngine`: calling window (lead TZ, fail closed), stop/DNC, builtin + campaign output rules, quote-verified facts, transfer gate, disposition allowlist, wrap-up + fixed closing, verbatim disclosures | Done (part 1) |
| `ConversationEngine` (`mmavie_runtime.conversation`): per-session lock, generation-based barge-in cancellation, streamed Gateway LLM calls with TTFT, SSE tool-call reassembly, multi-round tool execution, sentence-level output filtering before TTS | Done (part 2) |
| Early repeat-block guard + safe recovery question when the model loops on a policy-blocked tool (no dead air) | Done (part 2) |
| Session API: `POST /v1/sessions`, `GET /v1/sessions/{id}`, `POST /v1/sessions/{id}/turns`, `POST /v1/sessions/{id}/barge-in` | Done (part 2) |
| `PostgresRecorder`: mirrors `sessions` + `session_events` + `audit_log`; enforces immutable `(agent_id, version)` / `(campaign_id, version)` specs (409 on mismatch) | Done (part 2) |
| Dual-mode Console entry (`/login` → `/select-mode` → `/v2`) + live Simulator, Validators, Infrastructure views ([ADR 0007](../adr/0007-dual-mode-console-entry.md)) | Done |
| Audio Engine media path: SIP/RTP (G.711 μ-law), AudioSocket, jitter buffer, Silero VAD, barge-in tap wired to runtime | Remaining (part 3) |

## 2. Rules the conversation loop enforces in code

1. **Draft isolation:** `sip` / `audiosocket` sessions require a `published` agent version; `browser` / `synthetic` test sessions may run drafts.
2. **Before connect:** calling window in the lead's IANA time zone (unknown zone → 409). Browser/synthetic test sessions skip it by default and record a `calling-window` decision noting why.
3. **Before any LLM call:** opening disclosures play verbatim; stop/DNC phrases end the call with fixed farewell + `DNC` disposition (LLM is never invoked); `max_call_seconds` emits the wrap-up system nudge once, then the fixed closing line.
4. **Around every LLM turn:** streamed SSE through Gateway (`MMAVIE_GATEWAY_TOKEN`); built-in tools (`record_caller_fact`, `transfer_to_live_agent`, `set_disposition`, `add_to_dnc`, `end_call`) always offered; undeclared custom tools blocked; declared custom tools report `executed=false` until the webhook executor lands.
5. **Before TTS:** every sentence passes `PolicyEngine.filter_output`. Blocked sentences are dropped; if all are blocked, a safe fallback line is spoken. `before_transfer` disclosures play verbatim *before* `call_ended(reason="transfer")` is emitted.
6. **Barge-in:** increments the session generation; an in-flight turn whose generation changed returns `cancelled=true` and zero sentences.

## 3. Tests performed and results (2026-12-05)

| Suite | Result |
| --- | --- |
| `ruff check .` | Pass |
| `pytest` (contracts, gateway, runtime, audio, scripts; Python 3.11) | 106 passed, 5 skipped (require `MMAVIE_TEST_DATABASE_URL`; run on real Postgres 16 in CI) |
| `services/speech` pytest (CPU fakes) | 33 passed |
| `console` `npm test`, `npm run typecheck`, `npm run build` | 8/8 passed; typecheck & production build clean |
| `scripts/smoke.py` against live local processes (no Postgres in sandbox) | 21/24 passed; only the 3 `model-registry` checks fail (no Postgres server in sandbox) |
| End-to-end via Console `/api/*` → Runtime → Gateway → fake LLM | Opening disclosures, transfer-gate block + recovery question, barge-in, and DNC stop all verified |

## 4. Remaining for Phase 4 (part 3)

- Port V1's G.711/RTP framing, AudioSocket TCP server, jitter buffer, VAD/end-of-turn and barge-in audio tap into `services/audio-engine`, driving `agent-runtime` turns and Gateway STT/TTS streams.
- Before scaling `agent-runtime` beyond one worker per call sticky route, move in-memory turn locks/history to shared state (single-worker per host with sticky session routing is required today; `PostgresRecorder` already persists the audit/CDR trail).
