# Voice Agent Console V2 — MMA Voice Intelligence Engine (MMA-VIE)

MMA Digital Labs' self-hosted voice-agent platform. V2 runs speech-to-text, the LLM and text-to-speech on our own infrastructure, so **no external AI inference provider is needed for normal operation**. It is a separate project from [Voice Agent Console V1](https://github.com/muneeb819/Voice-Agent-Console), which stays untouched as the reference and fallback.

**Dual-mode entry:** operators sign in with email & password at `/login`, then choose on `/select-mode` between **1) Voice Agents Console** (V1 — pending V1 connection details from Muneeb) and **2) Voice Agents Console - V2** (this deployment & files). See [ADR 0007](docs/adr/0007-dual-mode-console-entry.md).

**Status:** Phase 1 done; Phase 2 prepared and waiting for the GPU host; Phase 4 parts 1–2 (policy engine + runtime conversation loop) and the dual-mode Console shell with live Simulator, Validators and Infrastructure views are in. Services run end to end on fake models for development; real models arrive on the GPU host in Phases 2–3. Nothing here is production-ready yet.

## Layout

```
packages/mmavie-common   shared service kit (settings, auth, health, metrics, logs) + data contracts
services/gateway         MMA AI Gateway: auth, model-alias routing, failover, load shedding, STT/TTS relay
services/speech          MMA Speech Engine: Faster-Whisper STT, Kokoro TTS, consented cloning (ported from V1)
services/agent-runtime   MMA Agent Runtime: conversation loop + runtime-enforced campaign policy (Phase 4)
services/audio-engine    MMA Real-Time Audio Engine: SIP/RTP, AudioSocket, VAD, barge-in (Phase 4 media pending)
services/model-registry  MMA Model Management: models with pinned revision + licence (Phase 5 builds on it)
services/llm-fake        dev/CI stand-in for the vLLM LLM Engine — never deployed
console/                 Dual-mode Console: login → mode selection → V2 workspace (Next.js + TypeScript)
db/                      PostgreSQL migrations (v1 core + v2 console users) + checksum runner
bench/                   speech benchmarks (accuracy, latency, concurrency) with recorded runs
docs/                    ADRs, AWS handoff spec, phase reports
```

## Run it locally

With Docker:

```bash
docker compose up -d --build   # Postgres, migrations, all services, console on :3000, fake LLM + fake speech
make smoke                     # 24 end-to-end checks (services, gateway streams, runtime turns, console dual-mode)
```

Open **http://127.0.0.1:3000**: sign in with the local dev account `admin@mmavie.local` / `dev-console-admin-2026` (dev only; refused in staging/prod), pick **Voice Agents Console - V2**, and try **Testing Simulator**.

Without Docker (needs Python 3.11+, Node 22+ and a PostgreSQL you can reach):

```bash
make install
make local DB=postgresql://user@127.0.0.1:5432/mmavie
make console-install && make console-dev   # second terminal: Console on 127.0.0.1:3000
make smoke                                 # third terminal
make local-stop
```

Tests: `make lint test` (set `MMAVIE_TEST_DATABASE_URL` to include the database tests), `make test-speech` and `make console-test`.

Create real console users (schema v2, V1-compatible scrypt hashes):

```bash
MMAVIE_DATABASE_URL=postgresql://... python3 scripts/create_console_user.py \
  --email admin@example.com --name "Admin" --role owner --modes v1,v2
```

All local service ports bind to `127.0.0.1`; only the Console is meant to sit behind the ALB. Tokens beginning with `dev-` are for local use only; every service and the Console refuse them in staging and prod (the Speech Engine included, when `SPEECH_ENVIRONMENT=staging|prod`).

## Deployment (live)

See **[docs/deployment.md](docs/deployment.md)** for the target topology — Console on Vercel (or its Docker image), Python services + GPU speech/LLM in a private VPC, PostgreSQL on RDS or Supabase — plus the go-live checklist. Nothing in `compose.yaml` is a production configuration (dev tokens, fake engines).

## Rules this codebase follows

- **Dual-mode by design.** Login always leads to Mode Selection: V1 stays untouched until its connection details are supplied; V2 holds all current files and deployment work ([ADR 0007](docs/adr/0007-dual-mode-console-entry.md)).
- **No external AI inference.** The Gateway only routes to internal upstreams; the route table rejects public addresses.
- **Campaign rules are enforced in code** by the Agent Runtime around every LLM turn, tool call and spoken sentence, not only written into prompts ([ADR 0005](docs/adr/0005-runtime-enforced-campaign-policy.md)).
- **Every model is pinned** to a revision with its licence recorded before it can be used.
- **No placeholder screens or benchmarks without evidence.** Console screens wire to real APIs as backend phases land; performance numbers come only from recorded runs.
- **AWS is owned by Muneeb.** Services are built against [docs/infra-handoff.md](docs/infra-handoff.md).

## Documents

- Phase 0 engineering report (architecture, costs, risks, roadmap) — kept in the project workspace
- [Architecture decisions](docs/adr/)
- [AWS infrastructure handoff spec](docs/infra-handoff.md)
- [Phase 1 milestone report](docs/phases/phase-1.md) and [Phase 4 progress report](docs/phases/phase-4.md)
- [Console guide](console/README.md)
- [Deployment guide](docs/deployment.md)
- [Phase 2 GPU runbook](docs/runbooks/phase-2-speech-gpu.md) and [benchmark guide](bench/README.md)
- [Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md)
- [Changelog](CHANGELOG.md)
