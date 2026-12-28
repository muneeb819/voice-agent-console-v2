"""The bot-training scenario dataset is a regression suite.

Runs every scenario in config/training/scenarios.jsonl against the real
ConversationEngine + PolicyEngine with a scripted stand-in LLM (offline mode of
scripts/eval_conversations.py). Any change to consent gating, quote grounding,
output filtering, self-correction, disclosures or dispositions that breaks a
trained behaviour fails here. See docs/bot-training.md.
"""
import asyncio
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "eval_conversations", ROOT / "scripts" / "eval_conversations.py")
eval_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eval_mod)


def test_training_scenarios_all_pass():
    scenarios = eval_mod.load_scenarios(ROOT / "config" / "training" / "scenarios.jsonl")
    assert len(scenarios) >= 10, "training dataset shrank unexpectedly"
    results = asyncio.run(eval_mod.run_all(scenarios))
    failures = {
        r["id"]: r["failures"] for r in results if not r["passed"]
    }
    assert not failures, f"training scenarios failing: {failures}"
