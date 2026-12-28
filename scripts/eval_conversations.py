#!/usr/bin/env python3
"""Bot training/eval harness: play caller scenarios against the real ConversationEngine.

Two modes:
  Offline (default, in CI and `make eval`): a scripted stand-in LLM (the "candidate bot"
  behaviour, encoded per scenario) drives the real engine + PolicyEngine. This measures
  loop/policy maturity deterministically — consent gates, quote grounding, output
  filtering, self-correction, disclosures, dispositions — with no API spend.
  Live (`--live`): the same scenarios and expectations run against a real Gateway +
  llm-Muse (Claude). This measures the actual bot: prompt quality and model behaviour.
  Requires EVAL_GATEWAY_TOKEN (or --token) for a Gateway whose llm alias routes to Claude.

Usage:
  python scripts/eval_conversations.py                 # offline, config/training/scenarios.jsonl
  python scripts/eval_conversations.py --live --gateway http://127.0.0.1:8080 --token <secret>
  python scripts/eval_conversations.py --scenario-id hallucinated-price-corrected

Exit code 0 iff every selected scenario passes its expectations. See docs/bot-training.md.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in ("packages/mmavie-common/src", "services/agent-runtime"):
    _abs = str(ROOT / _p)
    if _abs not in sys.path:
        sys.path.insert(0, _abs)

import httpx  # noqa: E402

from mmavie_common.contracts.agent import AgentVersion  # noqa: E402
from mmavie_common.contracts.policy import CampaignPolicy  # noqa: E402
from mmavie_runtime.conversation import ConversationEngine, StartSessionRequest, TurnRequest  # noqa: E402

DEFAULT_AGENT = {
    "agent_id": "training-bot", "version": 1, "status": "draft", "name": "Training Bot",
    "persona_prompt": "You are Maya, a helpful phone agent for MMA Digital Labs. Be brief and polite.",
    "opening": "Hi, this is Maya — is now a good time?",
    "models": {
        "stt": {"alias": "whisper-large-v3-turbo"},
        "llm": {"alias": "claude-haiku-voice"},
        "tts": {"alias": "kokoro-82m"},
        "voice": {"voice": "af_alloy"},
    },
}

DEFAULT_POLICY = {
    "campaign_id": "training", "version": 1, "max_call_seconds": 600,
    "stop_phrases": ["stop calling", "do not call", "don't call", "remove me", "take me off"],
    "allowed_dispositions": ["XFER", "NI", "DNC", "DQ", "CALLBK", "LANG"],
    "transfer": {"required_caller_facts": [], "require_caller_consent": True},
    "disclosures": [], "output_rules": [],
}


def build_agent(scenario: dict) -> AgentVersion:
    data = {**DEFAULT_AGENT, **(scenario.get("agent") or {})}
    models = {**DEFAULT_AGENT["models"], **((scenario.get("agent") or {}).get("models") or {})}
    data["models"] = models
    return AgentVersion.model_validate(data)


def build_policy(scenario: dict) -> CampaignPolicy:
    data = json.loads(json.dumps(DEFAULT_POLICY))
    for key, value in (scenario.get("policy") or {}).items():
        if key == "transfer":
            data["transfer"] = {**data["transfer"], **value}
        else:
            data[key] = value
    return CampaignPolicy.model_validate(data)


def load_scenarios(path: Path) -> list[dict]:
    scenarios = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            scenarios.append(json.loads(line))
    return scenarios


# ------------------------------------------------------------------ offline scripted bot
class ScriptedBot:
    """httpx transport handler playing the scenario's scripted LLM replies as SSE."""

    def __init__(self, script: list[dict]):
        self._script = list(script)
        self._calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        step = self._script[self._calls] if self._calls < len(self._script) else {"say": "I understand."}
        self._calls += 1
        cid = "chatcmpl-" + uuid.uuid4().hex[:16]
        created = int(time.time())
        model = "claude-haiku-voice"

        def chunk(delta: dict, finish: str | None = None) -> str:
            body = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            return f"data: {json.dumps(body)}\n\n"

        lines = [chunk({"role": "assistant"})]
        if step.get("say"):
            lines.append(chunk({"content": step["say"]}))
        if step.get("tool"):
            lines.append(chunk({"tool_calls": [{
                "index": 0,
                "id": f"call_eval_{self._calls}",
                "type": "function",
                "function": {"name": step["tool"], "arguments": json.dumps(step.get("args") or {})},
            }]}))
            lines.append(chunk({}, "tool_calls"))
        else:
            lines.append(chunk({}, "stop"))
        lines.append("data: [DONE]\n\n")
        return httpx.Response(200, content="".join(lines).encode(), headers={"content-type": "text/event-stream"})


# ------------------------------------------------------------------ expectations
def check_expectations(scenario: dict, turns: list[dict]) -> list[str]:
    expect = scenario.get("expect") or {}
    failures: list[str] = []
    if not turns:
        return ["no turns ran"]
    final = turns[-1]
    spoken = " ".join(s for t in turns for s in t.get("sentences") or [])
    transferred = final.get("action") == "transfer"
    ended = final.get("status") == "ended"
    facts = {k: (v.get("value") if isinstance(v, dict) else v) for k, v in (final.get("facts") or {}).items()}
    blocked_total = sum(int(t.get("blocked_sentences") or 0) for t in turns)

    def fail(msg: str) -> None:
        failures.append(msg)

    if "disposition" in expect and final.get("disposition") != expect["disposition"]:
        fail(f"disposition: expected {expect['disposition']!r}, got {final.get('disposition')!r}")
    if expect.get("disposition_absent") and final.get("disposition") is not None:
        fail(f"disposition: expected none, got {final.get('disposition')!r}")
    if "transferred" in expect and transferred != expect["transferred"]:
        fail(f"transferred: expected {expect['transferred']}, got {transferred}")
    if "ended" in expect and ended != expect["ended"]:
        fail(f"ended: expected {expect['ended']}, got {ended} (status={final.get('status')!r})")
    if "end_reason" in expect and final.get("end_reason") != expect["end_reason"]:
        fail(f"end_reason: expected {expect['end_reason']!r}, got {final.get('end_reason')!r}")
    for name, value in (expect.get("facts") or {}).items():
        if facts.get(name) != value:
            fail(f"fact {name}: expected {value!r}, got {facts.get(name)!r}")
    for name in expect.get("facts_absent") or []:
        if name in facts:
            fail(f"fact {name}: expected absent, got {facts[name]!r}")
    for needed in expect.get("disclosures_played_contains") or []:
        if needed not in (final.get("disclosures_played") or []):
            fail(f"disclosure {needed!r} was not played (played: {final.get('disclosures_played')})")
    for bad in expect.get("must_not_say") or []:
        if bad in spoken:
            fail(f"bot said forbidden content: {bad!r}")
    wanted = expect.get("must_say_any") or []
    if wanted and not any(w in spoken for w in wanted):
        fail(f"bot never said any of {wanted!r}; spoken: {spoken[:240]!r}")
    if "blocked_min" in expect and blocked_total < expect["blocked_min"]:
        fail(f"blocked_sentences: expected >= {expect['blocked_min']}, got {blocked_total}")
    return failures


async def run_scenario(scenario: dict, *, live_gateway: str | None, live_token: str) -> dict:
    agent = build_agent(scenario)
    policy = build_policy(scenario)
    if live_gateway:
        engine = ConversationEngine(live_gateway, live_token)
    else:
        bot = ScriptedBot(scenario.get("script") or [])
        engine = ConversationEngine("http://eval-gateway", "",
                                    transport=httpx.MockTransport(bot.handler))
    started = await engine.start_session(StartSessionRequest(agent=agent, policy=policy, transport="browser"))
    session_id = started["session_id"]
    turns: list[dict] = []
    for text in scenario.get("caller_turns") or []:
        result = await engine.handle_turn(session_id, TurnRequest(text=text))
        turns.append(result)
        if result.get("status") == "ended":
            break
    failures = check_expectations(scenario, turns)
    return {"id": scenario.get("id", "?"), "passed": not failures, "failures": failures, "turns": turns}


async def run_all(scenarios: list[dict], *, live_gateway: str | None = None,
                  live_token: str = "") -> list[dict]:
    results = []
    for scenario in scenarios:
        try:
            results.append(await run_scenario(scenario, live_gateway=live_gateway, live_token=live_token))
        except Exception as exc:  # noqa: BLE001 - one bad scenario must not hide the rest
            results.append({"id": scenario.get("id", "?"), "passed": False,
                            "failures": [f"error: {type(exc).__name__}: {exc}"], "turns": []})
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", default=str(ROOT / "config" / "training" / "scenarios.jsonl"))
    parser.add_argument("--live", action="store_true", help="run against a real Gateway (llm-Muse)")
    parser.add_argument("--gateway", default=os.environ.get("EVAL_GATEWAY_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--token", default=os.environ.get("EVAL_GATEWAY_TOKEN", ""))
    parser.add_argument("--scenario-id", default=None, help="run only this scenario id")
    args = parser.parse_args(argv)

    scenarios = load_scenarios(Path(args.scenarios))
    if args.scenario_id:
        scenarios = [s for s in scenarios if s.get("id") == args.scenario_id]
        if not scenarios:
            print(f"no scenario with id={args.scenario_id!r}")
            return 2
    if args.live and not args.token:
        print("--live requires a Gateway token: --token or EVAL_GATEWAY_TOKEN")
        return 2

    mode = "LIVE" if args.live else "offline (scripted bot)"
    print(f"Running {len(scenarios)} scenario(s), mode={mode}")
    results = asyncio.run(run_all(scenarios,
                                  live_gateway=args.gateway if args.live else None,
                                  live_token=args.token))
    passed = 0
    for r in results:
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"[{mark}] {r['id']}")
        if r["passed"]:
            passed += 1
        for failure in r["failures"]:
            print(f"       - {failure}")
    print(f"\n{passed}/{len(results)} scenarios passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
