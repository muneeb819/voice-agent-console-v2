# Model licence review (required before production approval)

`config/model-catalog.json` lists every model MMA-VIE may deploy. All entries
currently have `licence_verified: false` — that is deliberate: nobody has yet
read the upstream model cards. `scripts/check_licences.py` (in CI) fails if a
model is marked verified without a recorded licence basis, and warns about
every unverified model. Run it with `--strict` for release sign-off.

## Review checklist (per model, ~15 minutes)

1. Open the Hugging Face repo in `hf_repo` and read the licence + any
   additional restrictions (commercial use, output restrictions, attribution).
2. For derived/conversion repos (e.g. a third-party CTranslate2 conversion of
   an upstream model), check **both** licences: upstream weights and the
   conversion artefact you actually download.
3. Check bundled assets (voices, tokenizers, vocoders) — some TTS models ship
   voice data under different terms than the model weights.
4. Record the exact licence text/version in the catalog `licence` field, set
   `licence_verified: true`, and note the reviewer + date in `notes`.
5. Only then approve in the Model Registry:
   `PATCH /v1/models/{id}/status` → `approved` (audited). The Registry refuses
   nothing by licence itself — this document is the control; don't approve
   what isn't verified here.
6. Re-run `python scripts/check_licences.py --strict` — must pass before a
   production release cut.

## Current state

| model | shipped as | licence on card | verified |
|---|---|---|---|
| faster-whisper-large-v3-turbo | STT (`whisper-large-v3-turbo` alias) | MIT (upstream); conversion by third party — verify both | no |
| kokoro-82m | TTS (`kokoro-82m` alias) | Apache-2.0 (weights); verify voice data terms | no |
| chatterbox-turbo | TTS clone experiments | check card | no |

Claude models are accessed via Anthropic's API under Anthropic's commercial
terms (no weights run in our infra); the API key holder accepts those terms.
