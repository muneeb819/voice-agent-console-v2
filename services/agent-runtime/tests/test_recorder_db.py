"""PostgresRecorder against real PostgreSQL (CI sets MMAVIE_TEST_DATABASE_URL)."""
import os
import subprocess
import sys
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from mmavie_runtime.main import Settings, build_app

DB = os.environ.get("MMAVIE_TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parents[3]
needs_db = pytest.mark.skipif(not DB, reason="MMAVIE_TEST_DATABASE_URL not set")
AUTH = {"Authorization": "Bearer dev-console"}


@needs_db
def test_sessions_events_and_immutable_versions_persist_to_postgres():
    subprocess.run([sys.executable, str(ROOT / "db" / "migrate.py")], check=True,
                   env={**os.environ, "MMAVIE_DATABASE_URL": DB})
    suffix = uuid.uuid4().hex[:8]
    agent = {
        "agent_id": f"dbagent_{suffix}", "version": 1, "status": "published", "name": "DB Agent",
        "persona_prompt": "Be brief.", "opening": "Hello there.",
        "models": {"stt": {"alias": "whisper-large-v3-turbo"}, "llm": {"alias": "qwen3-voice"},
                   "tts": {"alias": "kokoro-82m"}, "voice": {"voice": "af_heart"}},
    }
    policy = {"campaign_id": f"dbcamp_{suffix}", "version": 1,
              "disclosures": [{"id": "rec", "when": "opening", "text": "This call is recorded."}]}
    # Stop-phrase turns never reach the LLM, so a ready-gateway mock transport suffices here.
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json={"ready": True}))
    rt = build_app(Settings(environment="test", service_tokens="console:dev-console",
                            gateway_url="http://gateway:8000", database_url=DB), transport=transport)
    with TestClient(rt) as c:
        r = c.post("/v1/sessions", headers=AUTH,
                   json={"agent": agent, "policy": policy, "transport": "browser"})
        assert r.status_code == 201, r.text
        sid = r.json()["session_id"]
        turn = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH,
                      json={"text": "Please stop calling me."})
        assert turn.status_code == 200, turn.text

        # Identical immutable version may be reused; changed content under the same version is 409.
        r2 = c.post("/v1/sessions", headers=AUTH,
                    json={"agent": agent, "policy": policy, "transport": "browser"})
        assert r2.status_code == 201, r2.text
        mutated = {**agent, "persona_prompt": "A different prompt under the same version!"}
        r3 = c.post("/v1/sessions", headers=AUTH,
                    json={"agent": mutated, "policy": policy, "transport": "browser"})
        assert r3.status_code == 409

    import psycopg

    with psycopg.connect(DB) as conn:
        row = conn.execute(
            "SELECT disposition, end_reason, ended_at IS NOT NULL FROM sessions WHERE id = %s", (sid,)
        ).fetchone()
        assert row == ("DNC", "stop_phrase", True)
        count = conn.execute("SELECT COUNT(*) FROM session_events WHERE session_id = %s", (sid,)).fetchone()[0]
        assert count >= 6
