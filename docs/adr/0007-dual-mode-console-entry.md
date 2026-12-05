# ADR 0007 — Dual-mode console entry: login, then mode selection

- **Status:** Accepted (2026-12-05)
- **Context:** Operators will run both [Voice Agent Console V1](https://github.com/muneeb819/Voice-Agent-Console) (untouched reference and fallback) and Voice Agent Console V2 (MMA-VIE) during migration. There must be one entry point where an operator signs in with email and password and then explicitly chooses which console generation to open.

## Decision

`console/` is a Next.js (App Router, TypeScript) application with a mandatory two-step entry flow:

1. **`/login`** — email + password sign-in. On success, the session cookie is issued with `mode = null` and the user is **always** sent to `/select-mode`, even if a previous session had selected a mode.
2. **`/select-mode`** — two options in fixed order:
   - **Option 1: `Voice Agents Console`** (`v1`) — V1 stays untouched. Until the operator supplies V1 deployment/SSO details (`CONSOLE_V1_URL` + handoff), the card is visible as **Awaiting V1 details** and cannot be entered.
   - **Option 2: `Voice Agents Console - V2`** (`v2`) — opens `/v2`, the current MMA-VIE deployment and files.

A **Switch mode** action in the V2 top bar returns to `/select-mode` without signing out.

### Authentication and session rules

- Passwords use V1's exact `scrypt` parameters and encoding (`scrypt$<salt_hex>$<hash_hex>`, N=16384, r=8, p=1, 64-byte key, minimum 15 chars), so V1 accounts can later be imported or shared without forcing password resets.
- Users live in PostgreSQL `console_users` (migration `0002`), including `role` and `allowed_modes` (`{v1}`, `{v2}` or `{v1,v2}`), managed via `scripts/create_console_user.py`. `CONSOLE_USERS_JSON` is supported for env-managed deployments.
- Sessions are HS256-signed HttpOnly cookies (`jose`, SameSite=Lax, Secure in staging/prod, 7-day TTL matching V1) verified in Next middleware. Login is rate-limited per IP + email and runs a dummy scrypt comparison for unknown accounts.
- Fail closed (mirrors `mmavie_common.settings`): in `staging`/`prod`, `CONSOLE_SESSION_SECRET` (>= 32 chars) and non-`dev-` upstream service tokens are mandatory, DB/auth errors return 503 rather than falling back, and the `CONSOLE_DEV_EMAIL` / `CONSOLE_DEV_PASSWORD` bootstrap login is disabled.
- The browser only calls same-origin `/api/*` route handlers. Those server handlers hold the service-to-service bearer tokens and call the internal Python services; tokens and internal URLs never reach the client bundle.

## Consequences

- V1 integration is isolated to one mode descriptor (`console/src/lib/modes.ts`) plus `CONSOLE_V1_URL` (and an SSO token handoff if V1 requires it) once V1 details arrive — V2 code does not change.
- Every screen currently shipped in `/v2` (Overview, Testing Simulator, Contract Validators, Infrastructure) calls real service APIs; remaining Phase 6 modules stay clearly marked with the phase that unblocks them.
- In AWS, Console runs on the private app host behind the ALB so its server-side route handlers can reach Gateway/Runtime/Audio/Registry on private addresses. Hosting only the UI on a public serverless platform would break internal service reachability unless private connectivity is configured.
