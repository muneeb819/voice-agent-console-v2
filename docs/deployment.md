# Deployment guide — live topology

This repo has three deployable shapes. Only the first is finished today;
the others are runbooks for when their phases land (see README status).

## What runs where

| Piece | Host | Why |
|---|---|---|
| **Console** (`console/`, Next.js) | **Vercel** (Root Directory `console/`, config in `console/vercel.json`) **or** its standalone Docker image on the app host | Stateless web tier; proxies `/api/*` server-side to the services below with bearer tokens that never reach the browser. |
| **Gateway, Agent Runtime, Audio Engine, Model Registry** | CPU host in a private VPC (EC2/ECS per `docs/infra-handoff.md`) | Long-lived HTTP/WebSocket processes with in-process state (gateway slots, runtime sessions). They cannot run on Vercel/serverless. |
| **Speech Engine, LLM (vLLM)** | GPU host in the same VPC | CUDA models; reached only through the Gateway. |
| **PostgreSQL** (schema v1 + v2) | RDS **or Supabase** | Registry, runtime recorder, console users, audit log. |

## Database (RDS or Supabase)

1. Create the database, then apply migrations **once** from a trusted host:
   `MMAVIE_DATABASE_URL=<url with sslmode=require on hosted providers> python db/migrate.py`
2. Supabase specifics:
   - Use the **session pooler** (port 5432) or direct connection for
     `db/migrate.py` and the Python services (they use advisory locks,
     explicit transactions and connection pooling). The transaction pooler
     (6543) is only safe for the console's short queries.
   - `pg` (console) ignores `sslmode=` in the URL string; the console maps
     Supabase/`sslmode=require` URLs to TLS options automatically
     (`pgSslOptions` in `console/src/lib/users.ts`). Python/psycopg honours
     `sslmode=require` in the DSN directly. **Never use `sslmode=disable`
     against a hosted database.**
   - There are no Supabase Auth/RLS tables in this repo: the app accesses
     Postgres with its own database user over the connection string. Keep
     the service-role/auth keys out of this project entirely.
3. Backups/PITR are the provider's job (RDS snapshots / Supabase backups) —
   rehearse a restore before go-live. Migrations are forward-only.

## Console on Vercel

1. Import the repo; set **Root Directory = `console`**.
2. Environment variables (Production): see `console/.env.example`. Minimum:
   - `MMAVIE_ENVIRONMENT=prod`
   - `CONSOLE_SESSION_SECRET` (≥32 chars, generated secret)
   - `MMAVIE_DATABASE_URL` (Supabase **transaction pooler** `:6543` URL with `sslmode=require` — serverless functions must not hold session connections; use the session pooler/direct URL for Python services and the migrator)
   - `CONSOLE_TRUST_PROXY=true` (Vercel sets `x-forwarded-for`; without this
     the login rate-limiter treats everyone as one "direct" client)
   - `MMAVIE_GATEWAY_URL`, `MMAVIE_RUNTIME_URL`, `MMAVIE_AUDIO_URL`,
     `MMAVIE_REGISTRY_URL`, `MMAVIE_SPEECH_URL` pointing at the **public**
     (ALB-terminated, TLS) endpoints of the VPC services, plus the matching
     `*_TOKEN` secrets (≥32 chars, non-`dev-` — prod refuses anything else)
   - Optionally `CONSOLE_SESSION_TTL_SECONDS` (default 12 h, max 7 days)
3. Create the first admin out-of-band:
   `MMAVIE_DATABASE_URL=... python scripts/create_console_user.py --email ... --role owner`
   (the dev bootstrap login is refused in prod by design).
4. Caveat: login rate limiting in the console is per-process memory, so on
   Vercel it is best-effort per instance. Add a shared store (e.g. Upstash
   Redis) before exposing the login endpoint to hostile traffic.

## Python services (CPU + GPU hosts)

Follow `docs/infra-handoff.md` for instance types, ports and security groups,
`docs/runbooks/phase-2-speech-gpu.md` for the GPU host, and
`config/model-catalog.json` + `scripts/register_models.py` for model pinning
(`HF_HUB_OFFLINE=1` + `register_models.py --check` before starting speech).

Non-negotiable prod settings (enforced in code, refused at startup otherwise):

- `MMAVIE_ENVIRONMENT=staging|prod` on every Python service, with ≥32-char
  non-`dev-` tokens from Secrets Manager (see infra-handoff §5).
- Speech: `SPEECH_ENVIRONMENT=prod`, `SPEECH_BACKEND=real`, real
  `SPEECH_API_KEYS`, no wildcard CORS, optional `SPEECH_METRICS_TOKEN`.
- LLM: the `llm-claude` service (`services/llm-claude`) fronts the Anthropic
  API behind the same OpenAI-compatible contract as `llm-fake`. Set
  `ANTHROPIC_API_KEY` (or `MMAVIE_ANTHROPIC_API_KEY`) from Secrets Manager,
  point the Gateway at `config/gateway.routes.claude.json`
  (`LLM_CLAUDE_TOKEN` = its inbound secret), and pin agent versions to the
  `claude-haiku-voice` alias (the legacy `qwen3-voice` alias routes to Claude
  in that file too). Default model `claude-haiku-4-5` — cheapest/fastest
  Claude tier, right for voice; `MMAVIE_ANTHROPIC_MODEL=claude-sonnet-4-5`
  trades ~3x tokens cost for harder reasoning. Prompt caching is on (system
  prompt + tools carry `ephemeral` cache_control; cache reads cost 10% of
  input price) and the runtime prompt is ordered cache-stable-first, so most
  turns of a call are cache reads. Spend is metered:
  `mmavie_llm_claude_cost_usd_estimate_total` + token counters on `/metrics`.
  Compose: `ANTHROPIC_API_KEY=... docker compose --profile claude up -d llm-claude`.
  Local processes: `MMAVIE_LLM=claude ANTHROPIC_API_KEY=... scripts/run-local.sh start`.
- Gateway route file with **private** upstream URLs only (validated at load;
  cloud-metadata/public addresses are rejected).
- `/metrics` either token-protected (`MMAVIE_METRICS_TOKEN`) or reachable
  only from inside the VPC (Prometheus scrape network).

## Go-live checklist

- [ ] `main` branch protection on; CI green (all four jobs)
- [ ] Model licences verified by a person (`licence_verified: true` in the catalog; `python scripts/check_licences.py --strict` passes — see docs/licence-review.md)
- [ ] Claude key provisioned in Secrets Manager; `make eval` offline green and one `--live` eval run recorded (docs/bot-training.md)
- [ ] Phase 2 GPU runbook executed; bench results committed with run IDs
- [ ] Secrets rotated (nothing from `compose.yaml` dev values anywhere)
- [ ] DB migrations applied once; backup/restore rehearsed; first console admin created
- [ ] TLS terminated in front of Console + services; service ports private (loopback/VPC only)
- [ ] Prometheus scraping (with metrics tokens if exposed); alerts on
      gateway load-shed, TTS first-audio, speech queue, DB pool saturation
- [ ] Load test at target concurrency recorded (1 / 4 / 10 calls)
- [ ] Rollback rehearsed: previous image digests + previous route file +
      RDS/Supabase snapshot restore
