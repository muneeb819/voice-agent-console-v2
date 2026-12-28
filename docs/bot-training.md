# Bot training & maturity

The voice bots are not "trained" by fine-tuning — behaviour comes from three
inspectable layers, in priority order:

1. **CampaignPolicy / PolicyEngine** (enforcement, in code) — transfer gates,
   quote-verified facts, output rules, disclosures, dispositions, stopping.
   This layer cannot be talked past by the model.
2. **System prompt** (`mmavie_runtime/prompts.py`) — persona, grounding rules,
   consent semantics, spoken-style constraints, few-shot exemplars. Ordered
   cache-stable-first so Anthropic prompt caching makes turns 2+ cheap.
3. **Model** (Claude via `services/llm-claude`) — language quality. Haiku is the
   default (cheapest/fastest); Sonnet is a config change, not a code change.

Training = tuning layers 1–2 against measured failures, using the scenario
dataset as the test suite.

## The training loop

```bash
make eval        # offline: scripted bot vs real engine+policy (fast, free, in CI)
make test        # includes the same scenarios as a regression suite
# live measurement against real Claude through your Gateway:
python scripts/eval_conversations.py --live \
  --gateway http://127.0.0.1:8080 --token "$EVAL_GATEWAY_TOKEN"
```

1. Run `make eval` (offline must always be green).
2. Run `--live` against a staging Gateway. Failures are real bot failures:
   wrong consent handling, invented facts/prices, missed disclosures.
3. Fix at the right layer:
   - Model said something policy forbids → it should have been *blocked* (layer 1 gap? add an output rule / tighten a gate) or *corrected* (self-correction names the rule — check the transcript why it still failed).
   - Model misunderstood the task → sharpen `prompts.py` core rules or add an exemplar of the exact situation.
   - Campaign-specific → adjust the scenario's policy/persona in the Console, then mirror the case into `config/training/scenarios.jsonl`.
4. Add/adjust a scenario for every failure you fixed, re-run until green.
   A scenario that only passes because the scripted bot is well-behaved is
   still valuable offline (it tests the engine), but the live run is the
   maturity scoreboard — keep both green.

## Scenario format (`config/training/scenarios.jsonl`)

One JSON object per line:

| field | meaning |
|---|---|
| `id`, `description` | stable id + what behaviour it trains |
| `agent` | overrides merged onto the default training AgentVersion (persona, model alias…) |
| `policy` | overrides merged onto the default CampaignPolicy (transfer gate, disclosures, output rules…) |
| `caller_turns` | what the simulated caller says, in order |
| `script` | offline candidate-bot replies per LLM call: `{"say": "..."}`, `{"tool": "...", "args": {...}}` (both allowed). Ignored in `--live` mode. |
| `expect` | outcome assertions: `disposition`, `disposition_absent`, `transferred`, `ended`, `end_reason`, `facts` (name→value), `facts_absent`, `disclosures_played_contains`, `must_not_say`, `must_say_any`, `blocked_min` |

Adversarial scenarios (scripted bot misbehaves on purpose — tries to transfer
without consent, invents quotes/prices, solicits card numbers) are as important
as happy paths: they prove the policy layer holds when the model doesn't.

## Maturity metrics to watch (live runs + production)

- **Consent precision** — transfers with verified consent ÷ all transfers (must be 1.0; gate enforces).
- **Grounding violations** — blocked sentences per 100 turns, by rule (from `blocked_sentences` + PolicyDecision events).
- **Self-correction rate** — how often the correction retry rescues a turn (log line `policy self-correction`).
- **Disclosure delivery** — required disclosures played ÷ required (events).
- **Cost per call** — `mmavie_llm_claude_cost_usd_estimate_total` ÷ completed calls; watch cache-read share (`cache_read_tokens` / `prompt_tokens`) — it should be high after turn 1.
- **Latency** — `LlmTurn.time_to_first_token_ms` p50/p95; voice feels broken above ~800 ms.

## Persona/campaign training in the Console

Campaigns and agent versions are edited in the Console (V2 simulator first!):
run the simulator against a draft agent + draft policy, check the transcript
and policy events, then publish. The simulator uses the same engine and
policy code as live calls, so what you see is what production enforces.
