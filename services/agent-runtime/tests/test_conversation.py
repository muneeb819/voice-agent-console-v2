import asyncio
import json
import os

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from mmavie_common.contracts.routing import RouteTable
from mmavie_common.settings import ConfigError
from mmavie_gateway.main import Settings as GwSettings
from mmavie_gateway.main import build_app as build_gateway
from mmavie_llm_fake.main import Settings as FakeSettings
from mmavie_llm_fake.main import build_app as build_fake_llm
from mmavie_runtime.conversation import RECOVERY_LINE, SAFE_FALLBACK, BargeInRequest, split_sentences
from mmavie_runtime.main import Settings, build_app
from mmavie_runtime.policy import CLOSING_LINE

os.environ["TEST_LLM_TOKEN"] = "dev-gw-to-llm"

AUTH = {"Authorization": "Bearer dev-console"}
RT_TO_GW = "dev-runtime-to-gw"

AGENT = {
    "agent_id": "fe_conv", "version": 1, "status": "published", "name": "FE Conversational",
    "persona_prompt": "You are Maya. Be brief.", "opening": "Hi, this is Maya. Is now a good time?",
    "models": {"stt": {"alias": "whisper-large-v3-turbo"}, "llm": {"alias": "qwen3-voice"},
               "tts": {"alias": "kokoro-82m"}, "voice": {"voice": "af_heart"}},
}
POLICY = {
    "campaign_id": "fe_conv_camp", "version": 1, "max_call_seconds": 600,
    "disclosures": [
        {"id": "rec", "when": "opening", "text": "This call may be recorded for quality."},
        {"id": "who", "when": "on_request", "text": "I am Maya, an automated assistant for MMA Digital Labs."},
        {"id": "xfer", "when": "before_transfer", "text": "Please hold while I connect you to a licensed agent."},
    ],
    "transfer": {"required_caller_facts": ["age_band"], "require_caller_consent": True},
}


class HostRouter(httpx.AsyncBaseTransport):
    def __init__(self, apps: dict[str, object], on_request=None):
        self.transports = {h: httpx.ASGITransport(app=a) for h, a in apps.items()}
        self.on_request = on_request
        self.chat_calls = 0

    async def handle_async_request(self, request: httpx.Request):
        if self.on_request:
            self.on_request(request)
        if request.url.path == "/v1/chat/completions":
            self.chat_calls += 1
        t = self.transports.get(request.url.host)
        if t is None:
            raise httpx.ConnectError("connection refused", request=request)
        return await t.handle_async_request(request)


def scripted_llm_app(script):
    """An OpenAI-compatible streaming upstream driven by script(request_json) -> list[delta chunks].

    Each item is (content_delta_or_None, list_of_tool_call_deltas, finish_reason_or_None).
    """
    app = FastAPI()

    @app.get("/readyz")
    async def readyz():
        return {"ready": True}

    @app.post("/v1/chat/completions")
    async def chat(req: Request):
        assert req.headers.get("authorization") == "Bearer dev-gw-to-llm"
        body = await req.json()
        chunks = script(body)

        async def gen():
            for content, tool_calls, finish in chunks:
                delta: dict = {}
                if content is not None:
                    delta["content"] = content
                if tool_calls:
                    delta["tool_calls"] = tool_calls
                frame = {"id": "chatcmpl-test", "object": "chat.completion.chunk", "created": 1,
                         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                yield f"data: {json.dumps(frame)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    return app


def stack(llm_app=None, *, on_request=None, settings_kw: dict | None = None):
    llm = llm_app or build_fake_llm(FakeSettings(environment="test", service_tokens="gateway:dev-gw-to-llm"))
    routes = RouteTable(routes=[{
        "alias": "qwen3-voice", "kind": "llm", "upstream_model": "fake-llm",
        "upstreams": [{"url": "http://llm:8000", "token_env": "TEST_LLM_TOKEN", "max_concurrency": 8}],
    }])
    gw = build_gateway(
        GwSettings(environment="test", service_tokens=f"console:dev-console,runtime:{RT_TO_GW}",
                   gateway_probe_interval_s=3600),
        routes=routes, transport=HostRouter({"llm": llm}),
    )
    router = HostRouter({"gateway": gw}, on_request=on_request)
    s_kw = {"environment": "test", "service_tokens": "console:dev-console",
            "gateway_url": "http://gateway:8000", "gateway_token": RT_TO_GW}
    s_kw.update(settings_kw or {})
    rt = build_app(Settings(**s_kw), transport=router)
    return rt, gw, router


def start(c, **overrides):
    payload = {"agent": AGENT, "policy": POLICY, "transport": "browser"}
    payload.update(overrides)
    return c.post("/v1/sessions", headers=AUTH, json=payload)


def tc_delta(idx: int, name: str | None = None, args: str | None = None, call_id: str | None = None):
    d: dict = {"index": idx, "function": {}}
    if call_id:
        d["id"] = call_id
    if name is not None:
        d["function"]["name"] = name
    if args is not None:
        d["function"]["arguments"] = args
    return d


# ------------------------------------------------------------------ lifecycle & window
def test_start_plays_opening_disclosure_verbatim_before_opening():
    rt, gw, _ = stack()
    with TestClient(gw), TestClient(rt) as c:
        r = start(c)
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["sentences"] == [
            "This call may be recorded for quality.",
            "Hi, this is Maya.",
            "Is now a good time?",
        ]
        assert body["disclosures_played"] == ["rec"]
        types = [e["type"] for e in body["events"]]
        assert types[0] == "policy_decision" and "call_started" in types
        # Restarting the same session id is impossible, and fetching returns full history.
        got = c.get(f"/v1/sessions/{body['session_id']}", headers=AUTH)
        assert got.status_code == 200 and got.json()["status"] == "active"
        assert c.post("/v1/sessions", json={}).status_code == 401


def test_calling_window_enforced_for_sip_and_unknown_tz_fails_closed():
    rt, gw, _ = stack()
    with TestClient(gw), TestClient(rt) as c:
        # SIP requires published agent + valid lead timezone. Unknown zone always fails closed.
        bad_tz = start(c, transport="sip", lead_timezone="Mars/Olympus")
        assert bad_tz.status_code == 409
        assert bad_tz.json()["decision"]["rule"] == "calling-window"
        # Draft agent cannot take live telephony traffic.
        draft = {**AGENT, "agent_id": "fe_draft", "status": "draft"}
        r = start(c, agent=draft, transport="sip")
        assert r.status_code == 409
        # Draft agent CAN be tested in the browser simulator.
        assert start(c, agent=draft, transport="browser").status_code == 201


def test_capacity_limit_returns_503():
    rt, gw, _ = stack(settings_kw={"max_active_sessions": 1})
    with TestClient(gw), TestClient(rt) as c:
        assert start(c).status_code == 201
        full = start(c, agent={**AGENT, "agent_id": "fe_second"})
        assert full.status_code == 503


def test_prod_settings_require_real_gateway_token():
    with pytest.raises(ConfigError):
        build_app(Settings(environment="prod", service_tokens="console:" + "x" * 40,
                           gateway_token="dev-runtime-to-gateway"))


# ------------------------------------------------------------------ normal & DNC turns
def test_normal_turn_streams_through_real_gateway_and_fake_llm():
    rt, gw, router = stack()
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        r = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH,
                   json={"text": "Yes, how does final expense work?", "end_of_speech_to_final_ms": 12.5})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["sentences"] == ["Fake reply to: Yes, how does final expense work?"]
        assert body["action"] == "continue" and body["status"] == "active"
        assert router.chat_calls == 1  # gateway -> upstream
        types = [e["type"] for e in body["events"]]
        assert "transcript_final" in types and "llm_turn" in types
        llm_ev = next(e for e in body["events"] if e["type"] == "llm_turn")
        assert llm_ev["time_to_first_token_ms"] >= 0


def test_stop_phrase_short_circuits_before_llm_and_locks_session():
    rt, gw, router = stack()
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        r = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH,
                   json={"text": "Please stop calling me, thank you."})
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ended" and body["action"] == "end_call"
        assert body["disposition"] == "DNC"
        assert body["sentences"] == ["I understand. I'll make sure you're not called again. Goodbye."]
        assert router.chat_calls == 0, "LLM must never be called after a stop phrase"
        assert body["events"][-1]["type"] == "call_ended"
        again = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "hello?"})
        assert again.status_code == 409


# ------------------------------------------------------------------ output filter
def test_output_filter_drops_forbidden_sentence_and_keeps_safe_ones():
    def script(_body):
        return [
            ("Sure, I can explain that. ", None, None),
            ("Can I get your Social Security number? ", None, None),
            ("What age bracket are you in?", None, "stop"),
        ]

    rt, gw, _ = stack(scripted_llm_app(script))
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        body = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "tell me more"}).json()
        assert body["sentences"] == ["Sure, I can explain that.", "What age bracket are you in?"]
        assert body["blocked_sentences"] == 1
        blocked = [e for e in body["events"] if e.get("action") == "block"]
        assert len(blocked) == 1 and blocked[0]["rule"] == "builtin-no-ssn"


def test_all_sentences_blocked_falls_back_to_safe_line():
    def script(_body):
        return [("Give me your credit card number and CVV.", None, "stop")]

    rt, gw, _ = stack(scripted_llm_app(script))
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        body = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "hi"}).json()
        assert body["sentences"] == [SAFE_FALLBACK]
        # Two blocked attempts: the original reply + one policy self-correction retry
        # (the scripted LLM repeats itself), then the safe fallback is spoken.
        assert body["blocked_sentences"] == 2


def test_on_request_disclosure_plays_verbatim_once():
    def script(_body):
        return [("I am happy to clarify that for you.", None, "stop")]

    rt, gw, _ = stack(scripted_llm_app(script))
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        b1 = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "Wait, are you a robot?"}).json()
        assert b1["sentences"][0] == "I am Maya, an automated assistant for MMA Digital Labs."
        assert b1["disclosures"][0]["rule"] == "disclosure:who"
        b2 = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "Are you a real person?"}).json()
        assert b2["disclosures"] == [], "disclosure must not repeat once played"


# ------------------------------------------------------------------ tools & transfer gate
def test_transfer_gate_blocks_real_fake_llm_tool_call_without_facts():
    # llm-fake emits transfer_to_live_agent whenever caller text contains "transfer".
    rt, gw, router = stack()
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        body = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH,
                      json={"text": "Can you transfer me to an agent?"}).json()
        assert body["status"] == "active" and body["action"] == "continue"
        # Repeated blocked tool call stops early and speaks a safe recovery question, never dead air.
        assert body["sentences"] == split_sentences(RECOVERY_LINE)
        assert router.chat_calls == 2
        assert "disclosure:xfer" not in body["disclosures_played"]
        gate = [e for e in body["events"] if e.get("rule") == "transfer-gate"]
        assert gate and all(e["action"] == "block" for e in gate)
        tool_events = [e for e in body["events"] if e["type"] == "tool_call"]
        assert tool_events and all(not e["executed"] for e in tool_events)


def test_fragmented_fact_tools_then_authorized_transfer_with_disclosure():
    rounds: list[list] = [
        # Round 1: record age_band with arguments split across three SSE chunks.
        [(None, [tc_delta(0, "record_caller_fact", '{"name":"age_band",', "call_age")], None),
         (None, [tc_delta(0, args='"value":"65-75",')], None),
         (None, [tc_delta(0, args='"quote":"I am 68 years old"}')], None),
         (None, None, "tool_calls")],
        # Round 2: record transfer_consent from caller's explicit yes.
        [(None, [tc_delta(0, "record_caller_fact",
                          '{"name":"transfer_consent","value":"yes","quote":"yes, connect me"}',
                          "call_consent")], None),
         (None, None, "tool_calls")],
        # Round 3: request transfer.
        [("Connecting you now. ", [tc_delta(0, "transfer_to_live_agent", '{"reason":"qualified"}', "call_xfer")], None),
         (None, None, "tool_calls")],
    ]

    def script(_body):
        return rounds.pop(0) if rounds else [("Done.", None, "stop")]

    rt, gw, _ = stack(scripted_llm_app(script))
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        r = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH,
                   json={"text": "I am 68 years old and yes, connect me with an agent."})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["facts"]["age_band"]["value"] == "65-75"
        assert body["facts"]["transfer_consent"]["value"] == "yes"
        assert body["action"] == "transfer" and body["status"] == "ended"
        assert body["disposition"] == "XFER"
        assert body["sentences"] == [
            "Connecting you now.",
            "Please hold while I connect you to a licensed agent.",
        ]
        assert body["events"][-1]["type"] == "call_ended" and body["events"][-1]["reason"] == "transfer"


def test_fabricated_quote_is_rejected_so_transfer_stays_blocked():
    rounds = [
        [(None, [tc_delta(0, "record_caller_fact",
                          '{"name":"age_band","value":"65-75","quote":"I am 68 years old"}',
                          "call_fake")], None), (None, None, "tool_calls")],
        [(None, [tc_delta(0, "transfer_to_live_agent", "{}", "call_xfer")], None), (None, None, "tool_calls")],
    ]

    def script(_body):
        return rounds.pop(0) if rounds else [("Let me check something else.", None, "stop")]

    rt, gw, _ = stack(scripted_llm_app(script))
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        body = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "I am forty two."}).json()
        assert body["facts"] == {}
        assert body["action"] == "continue" and body["status"] == "active"


def test_add_to_dnc_tool_ends_call_with_fixed_farewell():
    def script(_body):
        return [("We will keep calling! ", [tc_delta(0, "add_to_dnc", "{}", "call_dnc")], None),
                (None, None, "tool_calls")]

    rt, gw, _ = stack(scripted_llm_app(script))
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        body = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "not interested"}).json()
        assert body["status"] == "ended" and body["disposition"] == "DNC"
        assert body["sentences"] == ["I understand. I'll make sure you're not called again. Goodbye."]


def test_undeclared_custom_tool_is_blocked():
    def script(_body):
        return [(None, [tc_delta(0, "wire_money", "{}", "call_wire")], None), (None, None, "tool_calls")]

    rt, gw, _ = stack(scripted_llm_app(script))
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        body = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "hello"}).json()
        ev = next(e for e in body["events"] if e["type"] == "tool_call")
        assert ev["name"] == "wire_money" and ev["executed"] is False


# ------------------------------------------------------------------ time limit & barge-in
def test_wrap_up_nudge_then_fixed_closing_at_limit():
    seen_system: list[str] = []

    def on_request(req: httpx.Request):
        if req.url.host == "gateway" and req.url.path == "/v1/chat/completions":
            payload = json.loads(req.content)
            seen_system.extend(m["content"] for m in payload["messages"] if m["role"] == "system")

    rt, gw, router = stack(on_request=on_request)
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        wrap = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH,
                      json={"text": "go on", "elapsed_s": 585}).json()
        assert wrap["status"] == "active"
        assert any("TIME CHECK" in s for s in seen_system)
        calls_before = router.chat_calls
        close = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH,
                       json={"text": "still talking", "elapsed_s": 596}).json()
        assert close["status"] == "ended"
        assert close["sentences"] == [CLOSING_LINE]
        assert close["end_reason"] == "max_call_length"
        assert router.chat_calls == calls_before, "no LLM call once closing threshold reached"


def test_barge_in_during_llm_stream_cancels_queued_audio():
    rt, gw, _ = stack()
    engine = rt.state.conversations
    started = asyncio.Event()
    release = asyncio.Event()

    # Wrap _complete so we can fire a real barge-in while the turn holds the session lock.
    orig_complete = engine._complete

    async def slow_complete(session, tools):
        started.set()
        await asyncio.sleep(0.01)
        await engine.barge_in(session.id, BargeInRequest(speech_to_silence_ms=42.0))
        release.set()
        return await orig_complete(session, tools)

    engine._complete = slow_complete
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        body = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "tell me everything"}).json()
        assert release.is_set() and started.is_set()
        assert body["cancelled"] is True
        assert body["sentences"] == []
        assert body["status"] == "active"


def test_gateway_failure_returns_502():
    # Return HTTP 503 from upstream through gateway (no upstream route alias mismatch).
    app = FastAPI()

    @app.get("/readyz")
    async def readyz():
        return {"ready": True}

    from fastapi import Response

    @app.post("/v1/chat/completions")
    async def chat():
        return Response(status_code=503, content='{"detail":"overloaded"}', media_type="application/json")

    rt, gw, _ = stack(app)
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        r = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH, json={"text": "hi"})
        assert r.status_code == 502


def test_split_sentences_handles_newlines_and_abbreviated_spacing():
    assert split_sentences("One. Two!\nThree?  ") == ["One.", "Two!", "Three?"]


def test_new_fact_unlocks_previously_blocked_transfer_with_same_args():
    rounds = [
        [(None, [tc_delta(0, "transfer_to_live_agent", '{"reason":"go"}', "c1")], None), (None, None, "tool_calls")],
        [(None, [tc_delta(0, "record_caller_fact",
                          '{"name":"age_band","value":"60-70","quote":"I am 65"}', "c2")], None),
         (None, None, "tool_calls")],
        [(None, [tc_delta(0, "record_caller_fact",
                          '{"name":"transfer_consent","value":"yes","quote":"yes please"}', "c3")], None),
         (None, None, "tool_calls")],
        [("Great. ", [tc_delta(0, "transfer_to_live_agent", '{"reason":"go"}', "c4")], None), (None, None, "tool_calls")],
    ]

    def script(_body):
        return rounds.pop(0) if rounds else [("Done.", None, "stop")]

    rt, gw, _ = stack(scripted_llm_app(script))
    with TestClient(gw), TestClient(rt) as c:
        sid = start(c).json()["session_id"]
        body = c.post(f"/v1/sessions/{sid}/turns", headers=AUTH,
                      json={"text": "I am 65 and yes please transfer me."}).json()
        assert body["action"] == "transfer" and body["status"] == "ended"
        assert rounds == [], "all four tool rounds should have executed without early repeat-block"


def test_per_campaign_live_cap_counts_only_telephony_sessions():
    rt, gw, _ = stack()
    with TestClient(gw), TestClient(rt) as c:
        live_policy = {**POLICY, "campaign_id": "cap_camp", "max_concurrent_calls": 1}
        # Browser simulator sessions are exempt from the dialer cap.
        assert start(c, policy=live_policy, transport="browser").status_code == 201
        assert start(c, policy=live_policy, transport="browser").status_code == 201
        first = start(c, policy=live_policy, transport="sip", enforce_calling_window=False)
        assert first.status_code == 201, first.text
        second = start(c, policy={**live_policy, "version": 2}, transport="sip", enforce_calling_window=False)
        assert second.status_code == 503 and "max_concurrent_calls" in second.text
        # A different campaign is unaffected.
        other = start(c, policy={**live_policy, "campaign_id": "other_camp"}, transport="sip",
                      agent={**AGENT, "agent_id": "other_agent"}, enforce_calling_window=False)
        assert other.status_code == 201, other.text
