# Contributing

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
make install                 # shared kit + dev tools + speech test deps
cd console && npm ci         # Console (Node 22)
docker compose up -d --build # or: make local DB=postgresql://... (needs Postgres)
```

## Before opening a PR

```bash
make lint test               # ruff + Python suite (add MMAVIE_TEST_DATABASE_URL for DB tests)
make test-speech             # speech service suite (needs ffmpeg for the mp3 test)
make console-test            # console unit tests + typecheck
make smoke                   # against a running stack
```

- One concern per PR; update `CHANGELOG.md` (Unreleased section) and the
  relevant ADR/runbook when behaviour changes.
- Migrations are forward-only and checksum-enforced: never edit an applied
  migration — add the next numbered file.
- New campaign rules belong in `mmavie_runtime.policy.PolicyEngine` (enforced
  in code), not only in prompts. Add a regression test per rule.
- Model changes must pin an exact revision + licence via
  `scripts/register_models.py` (`config/model-catalog.json`); unverified
  licences stay `licence_verified: false`.
- Do not weaken fail-closed defaults (auth, prod token/backend guards,
  internal-only gateway routing) without an ADR.

## Branching

Work from `main` on a short-lived branch, keep CI green (all four jobs are
required), and request review from the code owner in `.github/CODEOWNERS`.
