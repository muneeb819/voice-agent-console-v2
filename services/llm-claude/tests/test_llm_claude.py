"""llm-Muse against a mocked Anthropic transport: translation, caching flags, streaming, retries."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from mmavie_common.settings import ConfigError
from mmavie_llm_claude.main import Settings, build_app

AUTH = {"Authorization": "Bearer dev-gateway-to-Muse"}
MODEL = "claude-haiku-4-5"

TOOL = {"type": "function", "function": {
    "name": "transfer_to_live_agent",
    "description": "Transfer to a live agent",
    "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}},
}}


class FakeAnthropic:
    """Records requests; answers like the Messages API. `fail_times` injects transient 429s."""

    def __init__(self, fail_times: int = 0):
        self.requests: list[dict] = []
        self.fail_times = fail_times
        self.calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        payload = json.loads(request.content)
        self.requests.append(payload)
        assert request.headers.get("x-api-key") == "test-anthropic-key"
        assert request.url.path == "/v1/messages"
        if self.calls <= self.fail_times:
            return httpx.Response(429, json={
                "type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}})
        last_text = ""
        for m in reversed(payload.get("messages", [])):
            for block in m.get("content", []):
                if block.get("type") == "text":
                    last_text = block["text"]
                    break
            if last_text:
                break
        usage = {"input_tokens": 120, "output_tokens": 9,
                 "cache_read_input_tokens": 800, "cache_creation_input_tokens": 50}
        if payload.get("stream"):
            events = [
                ("message_start", {"type": "message_start", "message": {
                    "id": "msg_1", "type": "message", "role": "assistant", "model": MODEL,
                    "content": [], "usage": {"input_tokens": 120, "cache_read_input_tokens": 800,
                                             "cache_creation_input_tokens": 50}}}),
                ("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": "Hello "}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": "there."}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta",
                                   "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                   "usage": {"output_tokens": 9}}),
                ("message_stop", {"type": "message_stop"}),
            ]
            body = "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events)
            return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})
        if "transfer" in last_text.lower():
            content = [{"type": "tool_use", "id": "toolu_1", "name": "transfer_to_live_agent",
                        "input": {"reason": "caller asked"}}]
            stop_reason = "tool_use"
        else:
            content = [{"type": "text", "text": "Hello there."}]
            stop_reason = "end_turn"
        return httpx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": MODEL,
            "content": content, "stop_reason": stop_reason, "usage": usage})


def make_client(fake: FakeAnthropic, *, api_key: str = "test-anthropic-key"):
    settings = Settings(environment="test", service_tokens="gateway:dev-gateway-to-Muse",
                        anthropic_api_key=api_key)
    return TestClient(build_app(settings, transport=httpx.MockTransport(fake.handler)))


BASE_MESSAGES = [
    {"role": "system", "content": "You are a helpful phone agent. Keep replies short."},
    {"role": "user", "content": "hello"},
]


def test_non_stream_text_and_payload_translation():
    fake = FakeAnthropic()
    with make_client(fake) as c:
        r = c.post("/v1/chat/completions", headers=AUTH,
                   json={"model": MODEL, "messages": BASE_MESSAGES, "tools": [TOOL]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["choices"][0]["message"]["content"] == "Hello there."
    assert body["usage"]["prompt_tokens"] == 120 + 800 + 50
    assert body["usage"]["cache_read_tokens"] == 800
    assert float(r.headers["x-llm-cost-usd"]) > 0
    sent = fake.requests[0]
    assert sent["model"] == MODEL and sent["max_tokens"] == 1024 and sent["temperature"] == 0.4
    assert sent["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert sent["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hello"}]}]
    tool = sent["tools"][0]
    assert tool["name"] == "transfer_to_live_agent"
    assert tool["input_schema"]["properties"] == {"reason": {"type": "string"}}
    assert tool["cache_control"] == {"type": "ephemeral"}


def test_tool_use_response_maps_to_openai_tool_calls():
    fake = FakeAnthropic()
    with make_client(fake) as c:
        r = c.post("/v1/chat/completions", headers=AUTH,
                   json={"model": MODEL, "messages": [
                       {"role": "user", "content": "please transfer me"}], "tools": [TOOL]})
    assert r.status_code == 200
    msg = r.json()["choices"][0]["message"]
    assert msg["tool_calls"][0]["function"]["name"] == "transfer_to_live_agent"
    assert json.loads(msg["tool_calls"][0]["function"]["arguments"]) == {"reason": "caller asked"}
    assert r.json()["choices"][0]["finish_reason"] == "tool_calls"


def test_history_tool_calls_and_results_become_anthropic_blocks():
    fake = FakeAnthropic()
    messages = [
        {"role": "user", "content": "transfer me please"},
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "toolu_1", "type": "function",
            "function": {"name": "transfer_to_live_agent", "arguments": '{"reason": "caller asked"}'}}]},
        {"role": "tool", "tool_call_id": "toolu_1", "content": '{"ok": true}'},
        {"role": "user", "content": "thanks"},
    ]
    with make_client(fake) as c:
        r = c.post("/v1/chat/completions", headers=AUTH, json={"model": MODEL, "messages": messages})
    assert r.status_code == 200
    sent_messages = fake.requests[0]["messages"]
    assert sent_messages[0]["role"] == "user"
    assistant_blocks = sent_messages[1]["content"]
    assert assistant_blocks[0]["type"] == "tool_use" and assistant_blocks[0]["id"] == "toolu_1"
    tool_turn = sent_messages[2]
    assert tool_turn["role"] == "user"
    assert tool_turn["content"][0]["type"] == "tool_result"
    assert tool_turn["content"][0]["tool_use_id"] == "toolu_1"


def test_stream_translation():
    fake = FakeAnthropic()
    with make_client(fake) as c:
        with c.stream("POST", "/v1/chat/completions", headers=AUTH,
                      json={"model": MODEL, "messages": BASE_MESSAGES, "stream": True}) as r:
            assert r.status_code == 200
            lines = [ln for ln in r.iter_lines() if ln.startswith("data: ")]
    assert lines[-1] == "data: [DONE]"
    chunks = [json.loads(ln[6:]) for ln in lines[:-1]]
    text = "".join(ch["choices"][0]["delta"].get("content") or "" for ch in chunks)
    assert text == "Hello there."
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
    assert chunks[-1]["usage"]["cache_read_tokens"] == 800


def test_retry_once_on_429_then_success():
    fake = FakeAnthropic(fail_times=1)
    with make_client(fake) as c:
        r = c.post("/v1/chat/completions", headers=AUTH, json={"model": MODEL, "messages": BASE_MESSAGES})
    assert r.status_code == 200 and fake.calls == 2


def test_model_mismatch_and_missing_key_and_auth():
    fake = FakeAnthropic()
    with make_client(fake) as c:
        assert c.post("/v1/chat/completions", headers=AUTH,
                      json={"model": "gpt-4o", "messages": BASE_MESSAGES}).status_code == 404
        assert c.post("/v1/chat/completions", json={"model": MODEL, "messages": BASE_MESSAGES}).status_code == 401
        assert c.get("/readyz").json()["ready"] is True
    with make_client(FakeAnthropic(), api_key="") as c:
        assert c.get("/readyz").status_code == 503
        assert c.post("/v1/chat/completions", headers=AUTH,
                      json={"model": MODEL, "messages": BASE_MESSAGES}).status_code == 503


def test_prod_like_requires_key():
    with pytest.raises(ConfigError):
        Settings(environment="prod", service_tokens="gateway:" + "x" * 40).validate_for_start()
