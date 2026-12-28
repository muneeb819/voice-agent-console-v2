"""End-to-end smoke test of a running MMA-VIE stack (compose or `make local`).

Checks every service is live and ready, that the Gateway routes an LLM turn (plain and
streaming, plus a tool call) to its upstream, and that the runtime validates contracts.
Exit code 0 = pass. Prints one line per check with its latency so results can be recorded.

Defaults match compose.yaml (dev tokens only). Override with env vars for other targets.
"""
from __future__ import annotations

import json
import os
import sys
import time

import httpx

E = os.environ.get
GATEWAY = E("SMOKE_GATEWAY_URL", "http://127.0.0.1:8080")
RUNTIME = E("SMOKE_RUNTIME_URL", "http://127.0.0.1:8081")
AUDIO = E("SMOKE_AUDIO_URL", "http://127.0.0.1:8082")
REGISTRY = E("SMOKE_REGISTRY_URL", "http://127.0.0.1:8083")
SPEECH = E("SMOKE_SPEECH_URL", "http://127.0.0.1:8001")
GW_TOKEN = E("SMOKE_GATEWAY_TOKEN", "dev-console-to-gateway")
RT_TOKEN = E("SMOKE_RUNTIME_TOKEN", "dev-console-to-runtime")
RG_TOKEN = E("SMOKE_REGISTRY_TOKEN", "dev-console-to-registry")
ALIAS = E("SMOKE_LLM_ALIAS", "qwen3-voice")
STT_ALIAS = E("SMOKE_STT_ALIAS", "whisper-large-v3-turbo")
TTS_ALIAS = E("SMOKE_TTS_ALIAS", "kokoro-82m")

failures: list[str] = []


def check(name: str, fn) -> None:
    start = time.perf_counter()
    try:
        detail = fn()
        print(f"PASS  {name:<42} {1000 * (time.perf_counter() - start):7.1f} ms  {detail or ''}")
    except Exception as exc:  # noqa: BLE001 - report every failure, keep going
        failures.append(name)
        print(f"FAIL  {name:<42} {1000 * (time.perf_counter() - start):7.1f} ms  {type(exc).__name__}: {exc}")


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def main() -> int:
    c = httpx.Client(timeout=10)
    for name, url in [("gateway", GATEWAY), ("agent-runtime", RUNTIME), ("audio-engine", AUDIO),
                      ("model-registry", REGISTRY), ("speech", SPEECH)]:
        check(f"{name} /healthz", lambda url=url: expect(c.get(f"{url}/healthz").status_code == 200, "not live"))
        check(f"{name} /readyz", lambda url=url: (lambda r: (expect(r.status_code == 200, r.text[:200]), "")[1])(
            c.get(f"{url}/readyz")))

    gw = {"Authorization": f"Bearer {GW_TOKEN}"}
    check("gateway rejects missing token", lambda: expect(c.get(f"{GATEWAY}/v1/models").status_code == 401, "auth not enforced"))

    def models():
        data = c.get(f"{GATEWAY}/v1/models", headers=gw).json()["data"]
        unhealthy = [m["id"] for m in data if m["healthy_upstreams"] < 1]
        expect(not unhealthy, f"no healthy upstream for {unhealthy}")
        return ", ".join(m["id"] for m in data)
    check("gateway routes healthy", models)

    msg = [{"role": "user", "content": "smoke test"}]

    def plain():
        r = c.post(f"{GATEWAY}/v1/chat/completions", headers=gw, json={"model": ALIAS, "messages": msg})
        expect(r.status_code == 200, f"{r.status_code} {r.text[:200]}")
        return repr(r.json()["choices"][0]["message"]["content"])[:60]
    check("LLM turn via gateway", plain)

    def streamed():
        first = None
        start = time.perf_counter()
        text = ""
        with c.stream("POST", f"{GATEWAY}/v1/chat/completions", headers=gw,
                      json={"model": ALIAS, "messages": msg, "stream": True}) as r:
            expect(r.status_code == 200, f"status {r.status_code}")
            for line in r.iter_lines():
                if line.startswith("data: ") and line != "data: [DONE]":
                    delta = json.loads(line[6:])["choices"][0]["delta"].get("content")
                    if delta:
                        first = first or (time.perf_counter() - start)
                        text += delta
        expect(bool(text), "no streamed content")
        return f"first token {1000 * first:.1f} ms"
    check("LLM streamed turn via gateway", streamed)

    def tool():
        r = c.post(f"{GATEWAY}/v1/chat/completions", headers=gw, json={
            "model": ALIAS, "messages": [{"role": "user", "content": "transfer me please"}],
            "tools": [{"type": "function", "function": {"name": "transfer_to_live_agent", "parameters": {}}}]})
        calls = r.json()["choices"][0]["message"].get("tool_calls") or []
        expect(calls and calls[0]["function"]["name"] == "transfer_to_live_agent", "tool call missing")
    check("LLM tool call via gateway", tool)

    def stt_stream():
        import math
        import struct

        from websockets.sync.client import connect
        sr = 16000
        tone = [int(0.3 * 32767 * math.sin(2 * math.pi * 300 * i / sr)) for i in range(sr)]
        pcm = struct.pack(f"<{3 * sr}h", *([0] * sr + tone + [0] * sr))
        with connect(GATEWAY.replace("http", "ws", 1) + f"/v1/stream/stt?model={STT_ALIAS}",
                     additional_headers=gw, open_timeout=5) as ws:
            ws.send(json.dumps({"sample_rate": sr, "partials": False}))
            expect(json.loads(ws.recv(timeout=5))["type"] == "ready", "no ready")
            for i in range(0, len(pcm), 3200):
                ws.send(pcm[i:i + 3200])
            ws.send(json.dumps({"type": "flush"}))
            while True:
                msg = json.loads(ws.recv(timeout=10))
                if msg["type"] == "final":
                    return repr(msg["text"])[:50]
                expect(msg["type"] != "error", msg.get("message", "error"))
    check("STT stream via gateway", stt_stream)

    def tts_stream():
        from websockets.sync.client import connect
        start = time.perf_counter()
        with connect(GATEWAY.replace("http", "ws", 1) + f"/v1/stream/tts?model={TTS_ALIAS}",
                     additional_headers=gw, open_timeout=5) as ws:
            ws.send(json.dumps({"type": "config", "format": "ulaw", "sample_rate": 8000}))
            expect(json.loads(ws.recv(timeout=5))["type"] == "configured", "not configured")
            ws.send(json.dumps({"type": "speak", "id": "s1", "text": "One. Two."}))
            first, total = None, 0
            while True:
                m = ws.recv(timeout=10)
                if isinstance(m, bytes):
                    first = first or time.perf_counter() - start
                    total += len(m)
                elif json.loads(m)["type"] == "done":
                    break
        expect(total > 0, "no audio")
        return f"{total} bytes ulaw, first audio {1000 * first:.1f} ms"
    check("TTS stream via gateway", tts_stream)

    def validate():
        agent = {"agent_id": "smoke", "version": 1, "name": "Smoke", "persona_prompt": "Be brief.",
                 "models": {"stt": {"alias": "whisper-large-v3-turbo"}, "llm": {"alias": ALIAS},
                            "tts": {"alias": "kokoro-82m"}, "voice": {"voice": "af_heart"}}}
        r = c.post(f"{RUNTIME}/v1/validate/agent-version", headers={"Authorization": f"Bearer {RT_TOKEN}"}, json=agent)
        expect(r.status_code == 200 and r.json()["valid"], r.text[:200])
    check("runtime validates agent contract", validate)

    rt_auth = {"Authorization": f"Bearer {RT_TOKEN}"}
    smoke_agent = {"agent_id": "smoke_conv", "version": 1, "status": "published", "name": "Smoke Conv",
                   "persona_prompt": "Be brief.", "opening": "Hello, this is a smoke check.",
                   "models": {"stt": {"alias": STT_ALIAS}, "llm": {"alias": ALIAS},
                              "tts": {"alias": TTS_ALIAS}, "voice": {"voice": "af_heart"}}}
    smoke_policy = {"campaign_id": "smoke_camp", "version": 1,
                    "disclosures": [{"id": "rec", "when": "opening", "text": "This call may be recorded."}]}
    session_box: dict[str, str] = {}

    def start_session():
        r = c.post(f"{RUNTIME}/v1/sessions", headers=rt_auth,
                   json={"agent": smoke_agent, "policy": smoke_policy, "transport": "browser"})
        expect(r.status_code == 201, f"{r.status_code} {r.text[:300]}")
        body = r.json()
        expect(body["sentences"][0] == "This call may be recorded.", "opening disclosure missing")
        session_box["sid"] = body["session_id"]
        return body["session_id"]
    check("runtime starts session with disclosure", start_session)

    def normal_turn():
        sid = session_box["sid"]
        r = c.post(f"{RUNTIME}/v1/sessions/{sid}/turns", headers=rt_auth, json={"text": "How does this work?"})
        expect(r.status_code == 200 and r.json()["action"] == "continue", r.text[:200])
        types = {e["type"] for e in r.json()["events"]}
        expect({"transcript_final", "llm_turn", "policy_decision"} <= types, f"missing events: {types}")
        return repr(" ".join(r.json()["sentences"]))[:60]
    check("runtime conversation turn via gateway", normal_turn)

    def dnc_turn():
        sid = session_box["sid"]
        r = c.post(f"{RUNTIME}/v1/sessions/{sid}/turns", headers=rt_auth, json={"text": "Please stop calling me."})
        body = r.json()
        expect(r.status_code == 200 and body["disposition"] == "DNC" and body["status"] == "ended", r.text[:200])
        after = c.post(f"{RUNTIME}/v1/sessions/{sid}/turns", headers=rt_auth, json={"text": "hello?"})
        expect(after.status_code == 409, f"ended session accepted turn: {after.status_code}")
        return f"DNC + ended ({body['end_reason']})"
    check("runtime stop phrase ends call with DNC", dnc_turn)

    def registry():
        r = c.get(f"{REGISTRY}/v1/models", headers={"Authorization": f"Bearer {RG_TOKEN}"})
        expect(r.status_code == 200, r.text[:200])
        return f"{len(r.json()['data'])} models registered"
    check("model registry reads database", registry)

    console_url = E("SMOKE_CONSOLE_URL", "http://127.0.0.1:3000")
    try:
        up = c.get(f"{console_url}/login", timeout=2).status_code == 200
    except httpx.HTTPError:
        up = False
    if up or E("SMOKE_CONSOLE_REQUIRED") == "1":
        def console_guard():
            r = c.get(f"{console_url}/v2", follow_redirects=False)
            expect(r.status_code in (307, 308) and "/login" in r.headers.get("location", ""), f"got {r.status_code}")
            anon = c.get(f"{console_url}/api/modes")
            expect(anon.status_code == 401, f"anon /api/modes got {anon.status_code}")
        check("console guards V2 behind login", console_guard)

        console_client = httpx.Client(timeout=10, follow_redirects=False)

        def console_dual_mode():
            email = E("SMOKE_CONSOLE_EMAIL", "admin@mmavie.local")
            password = E("SMOKE_CONSOLE_PASSWORD", "dev-console-admin-2026")
            r = console_client.post(f"{console_url}/api/auth/login", json={"email": email, "password": password})
            expect(r.status_code == 200 and r.json()["next"] == "/select-mode", f"{r.status_code} {r.text[:200]}")
            modes = console_client.get(f"{console_url}/api/modes").json()["modes"]
            titles = [m["title"] for m in modes]
            expect(titles == ["Voice Agents Console", "Voice Agents Console - V2"], f"mode order {titles}")
            sel = console_client.post(f"{console_url}/api/auth/mode", json={"mode": "v2"})
            expect(sel.status_code == 200 and sel.json()["href"] == "/v2", sel.text[:200])
            v2 = console_client.get(f"{console_url}/v2")
            expect(v2.status_code == 200 and "Voice Agents Console - V2" in v2.text, f"/v2 {v2.status_code}")
            status = console_client.get(f"{console_url}/api/v2/status").json()
            return f"login -> mode select -> /v2 ({sum(s['ready'] for s in status['services'])}/5 ready)"
        check("console login -> mode select -> V2", console_dual_mode)
    else:
        print("SKIP  console checks (console not listening on 127.0.0.1:3000)")

    print(f"\n{'PASSED' if not failures else 'FAILED'}: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
