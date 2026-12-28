# Security policy

## Reporting a vulnerability

Do **not** open a public issue for security problems. Email the project owner
(Muneeb, MMA Digital Labs) with:

- a description and impact assessment,
- reproduction steps or proof-of-concept,
- affected component(s) and commit/version.

You will receive an acknowledgement within 72 hours. Fixes are developed on a
private branch and released with a changelog entry once a patch is available.

## Hard rules for contributors

- Never commit secrets. Service tokens, API keys and database URLs come from
  environment variables / AWS Secrets Manager / the host's secret store only.
- `dev-` prefixed tokens and the dev bootstrap login are local-only; every
  service and the Console refuse them in staging/prod. Keep it that way.
- Speech Engine: `SPEECH_BACKEND=fake` and `SPEECH_AUTH_DISABLED=true` are
  refused when `SPEECH_ENVIRONMENT` is staging/prod — do not weaken this.
- `/metrics` endpoints are unauthenticated unless a metrics token is set
  (`MMAVIE_METRICS_TOKEN` / `SPEECH_METRICS_TOKEN`). Keep them on private
  networks, or set a token.
- Caller audio and transcripts are sensitive personal data: never log raw
  audio, never commit call recordings or benchmark audio to this repository.
