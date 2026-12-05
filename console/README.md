# Voice Agents Console — Dual-Mode Entry + V2 Workspace

Next.js (App Router, TypeScript) administration console for MMA Digital Labs. See [ADR 0007](../docs/adr/0007-dual-mode-console-entry.md).

## Operator flow

1. **`/login`** — operator enters **email & password**.
2. **`/select-mode`** — the immediate next screen after every login:
   - **1st: `Voice Agents Console`** — V1 reference/fallback. Shown as **Awaiting V1 details** until `CONSOLE_V1_URL` (and V1 handoff details from Muneeb) are configured. V1 itself is untouched.
   - **2nd: `Voice Agents Console - V2`** — the current deployment & files (`/v2`).
3. **`/v2`** — V2 workspace with **Switch mode** in the top bar to change consoles without signing out.

### Live V2 screens today

Every shipped screen calls a real backend API — no mock dashboards:

- **Overview** (`/v2`): live `/healthz` + `/readyz` for all 5 services, Gateway aliases, pinned model count, roadmap status.
- **Testing Simulator** (`/v2/simulator`): starts a real `agent-runtime` session and runs turns through `PolicyEngine` → Gateway → LLM. One-click probes for normal reply, transfer-gate blocking, verified facts + consent, and stop/DNC, plus barge-in and a live `PolicyDecision` event feed.
- **Contract Validators** (`/v2/validators`): validates `AgentVersion` and `CampaignPolicy` JSON against `agent-runtime`, showing exact Pydantic field errors.
- **Infrastructure** (`/v2/infrastructure`): service latencies, Gateway healthy upstreams, Audio Engine ports, Model Registry revisions & licences.
- Remaining Phase 6 studios are listed with the phase that unblocks each one.

## Run locally

From `console/` (Node 22+):

```bash
npm ci
npm run dev          # http://127.0.0.1:3000 (or npm run build && npm start)
```

Or with the full stack from the repo root: `docker compose up -d --build` (starts `console` on `127.0.0.1:3000`).

**Local dev login only** (`MMAVIE_ENVIRONMENT=dev`/`test`, refused in staging/prod):
- Email: `admin@mmavie.local`
- Password: `dev-console-admin-2026`

## Real users (PostgreSQL schema v2)

Apply migrations (`make migrate`), then create users (password prompted or piped, never in argv):

```bash
MMAVIE_DATABASE_URL=postgresql://... python3 scripts/create_console_user.py \
  --email muneeb@example.com --name "Muneeb" --role owner --modes v1,v2
```

Hashes use V1's exact `scrypt` format (`scrypt$<salt_hex>$<hash_hex>`, N=16384, r=8, p=1, min 15 chars), so V1 accounts can be imported later without password resets. Copy `console/.env.example` for all settings.

## Connecting V1 later

Once Muneeb shares V1's deployment URL and sign-in handoff details:
- Set `CONSOLE_V1_URL=https://<v1-host>` (and keep `CONSOLE_V1_ENABLED=true`).
- Option 1 becomes selectable automatically. If V1 requires an SSO token handoff rather than its own login, that adapter plugs into `POST /api/auth/mode` without touching V2.

## Deployment note (AWS vs Vercel)

In AWS, run `console/Dockerfile` on the private app host behind the ALB (`sg-mmavie-alb` → `console:3000`). Its server-side `/api/*` handlers must reach Gateway, Runtime, Audio Engine and Registry on private VPC addresses. A public Vercel deployment cannot reach private VPC services unless private connectivity (and `CONSOLE_SESSION_SECRET` + non-dev service tokens) is explicitly configured; keep production traffic on the AWS ALB path.

## Checks

```bash
npm test             # auth, scrypt V1 compatibility, JWT sessions, dual-mode order & gating, rate limit
npm run typecheck
npm run build
```
