# Changelog

## 0.4.0 — Dual-mode Console entry + Phase 4 (part 2) conversation loop (2026-12-05)

### Added
- **Dual-mode Console (`console/`, Next.js 15 + TypeScript, ADR 0007):** email + password login (`/login`) always leads to Mode Selection (`/select-mode`) with **1st: Voice Agents Console** (V1 — visible as *Awaiting V1 details* until `CONSOLE_V1_URL` and V1 handoff details are supplied) and **2nd: Voice Agents Console - V2** (`/v2`, current deployment & files). Top-bar *Switch mode* returns to selection without signing out.
- Console auth: V1-compatible `scrypt` password hashes (`N=16384, r=8, p=1`, min 15 chars), HS256 HttpOnly session cookie verified in middleware, per-IP+email login rate limiting, dummy-hash timing equalization, `allowed_modes` per user, fail-closed staging/prod config (refuses `dev-` tokens, default session secret and dev bootstrap login), login audit rows. Schema v2 migration `0002_console_users.sql` + CLI `scripts/create_console_user.py`.
- Live V2 Console screens backed by real APIs: **Overview**, **Testing Simulator** (real runtime sessions/turns, quick probes for transfer gate and DNC, barge-in, verified facts, live `PolicyDecision` feed), **Contract Validators** (exact Pydantic errors from Agent Runtime), and **Infrastructure** (health/readiness latency, Gateway route health, Audio Engine ports, pinned models). Remaining Phase 6 studios show the phase that unblocks them.
- **Agent Runtime conversation loop (`mmavie_runtime.conversation`):** per-call state machine connecting `PolicyEngine` to Gateway streamed chat completions — opening/on-request/before-transfer verbatim disclosures, stop/DNC short-circuit before any LLM call, wrap-up system nudge + fixed closing, streamed SSE tool-call reassembly (including fragmented arguments) with TTFT `LlmTurn` events, multi-round built-in tool execution, undeclared-tool blocking, sentence-by-sentence output filtering before TTS with safe fallback, and generation-counter barge-in cancellation of in-flight output. New endpoints: `POST /v1/sessions`, `GET /v1/sessions/{id}`, `POST /v1/sessions/{id}/turns`, `POST /v1/sessions/{id}/barge-in`.
- `PostgresRecorder` (`mmavie_runtime.recorder`): persists `sessions`, ordered `session_events` and `audit_log` rows; enforces ADR 0004 immutability by rejecting changed inline specs under an existing `(agent_id, version)` or `(campaign_id, version)` with HTTP 409. Fails closed in staging/prod if persistence is unavailable.
- Compose + `run-local.sh` + smoke + CI updates: `console` service on `127.0.0.1:3000`, runtime `MMAVIE_GATEWAY_TOKEN` wiring, 24-check smoke suite (22 without console), new `console` CI job (`npm test`, `typecheck`, `build`), Makefile `console-*` targets, Phase 4 progress report (`docs/phases/phase-4.md`).

### Fixed
- Runtime history windowing drops only the rebuilt system prompt — the first caller turn and wrap-up nudge are never truncated away.
- `before_transfer` disclosures are queued before `call_ended(reason="transfer")` so event order matches call chronology.
- Repeated policy-blocked tool calls (e.g. a model retrying `transfer_to_live_agent` with unchanged state) stop after the second identical blocked call and speak a safe recovery question instead of burning all tool rounds in silence; any newly verified fact clears the repeat guard so a newly authorized transfer proceeds.
- `agent-runtime` `/readyz` reports gateway connection errors as not-ready instead of raising an unhandled exception.

## 0.3.0 — Phase 4 start: runtime policy engine (2026-11-22)

### Added
- `mmavie_runtime.policy.PolicyEngine`: campaign rules enforced in code — calling window in the lead's time zone (unknown zone fails closed), stop/DNC phrases end the call with a DNC disposition, output filter on every sentence before TTS (campaign rules plus always-on built-ins blocking requests for SSN, card, bank, Medicare numbers and passwords), caller facts accepted only with a quote the caller really said, transfer gate on required facts plus verified consent, disposition allowlist, call-length wrap-up and fixed closing, verbatim disclosures. Every verdict converts to a `PolicyDecision` session event.
- `record_caller_fact` added to the built-in functions. A fact counts only if the quote is real caller speech AND the value matches that turn: numbers/ranges must contain a number the caller said (digits or words), yes/no needs an un-negated affirmative or a clear negative, free text must use the caller's words. A DNC disposition cannot be replaced.

## 0.2.0 — Phase 2 preparation, before GPU (2026-11-22)

### Added
- Gateway speech routes: WebSocket relay for live STT and streaming TTS (`/v1/stream/stt`, `/v1/stream/tts`, `?model=<alias>`) and one-shot TTS (`/v1/audio/speech`), with header-only service auth, failover before accept, and one concurrency slot held per stream.
- `bench/`: speech benchmark (WER, end-of-speech → final, TTS first audio, real-time factor, concurrency) that saves every run with its commit, host and instance type; synthetic test-set builder; call-centre sentence set.
- `config/model-catalog.json` and `scripts/register_models.py`: pin Hugging Face revisions, download once, register with licence; the Speech Engine then runs with `HF_HUB_OFFLINE=1`.
- Runbook `docs/runbooks/phase-2-speech-gpu.md`.
- Smoke test now covers streaming STT and TTS through the Gateway (19 checks).

### Fixed
- Gateway stream slots are released even if the handler is cancelled while closing the upstream (found by test; would have leaked capacity).

### Found
- faster-whisper's `large-v3-turbo` downloads a third-party conversion (`mobiuslabsgmbh/faster-whisper-large-v3-turbo`); recorded in the catalog and notices as licence-to-verify.

## 0.1.0 — Phase 1 foundation (2026-11-22)

### Added
- `packages/mmavie-common`: service kit (fail-closed settings, bearer-token auth, `/healthz`, `/readyz`, `/metrics`, JSON logs with request ids) and versioned contracts for agent versions with per-agent model pins, campaign policies, session events and Gateway routes.
- MMA AI Gateway: OpenAI-compatible LLM routing by alias, active health probes, failover before first byte, per-upstream load shedding (503 + `Retry-After`), internal-upstream-only route validation.
- Speech Engine ported unchanged from V1 `speech-service` v1.1.0, plus a CPU-only `dev` Docker target.
- Agent Runtime, Audio Engine and Model Registry service shells with health contracts; contract validation endpoints; model registration with revision + licence and audit logging.
- PostgreSQL schema v1 (agents and policies as immutable versions, sessions, session events, model registry, voices and consents, audit log) with a checksum-enforcing migration runner.
- Local stack: `compose.yaml`, `scripts/run-local.sh`, `scripts/smoke.py`.
- CI: lint, tests with real PostgreSQL, speech tests, image build + stack smoke test.
- ADRs 0001–0006 and the AWS infrastructure handoff spec.
