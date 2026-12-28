"""Real LLM backend: Claude (Anthropic Messages API) behind the OpenAI-compatible contract.

The Gateway routes the `llm` alias here exactly as it routes to llm-fake, so this is a
routing change only — the Agent Runtime, Governor and Console never see Anthropic shapes.

Cost design (voice turns are short; the system prompt dominates input tokens):
  * Prompt caching is ON by default: the system block and the tool definitions carry
    `cache_control: ephemeral`. A cached prefix costs 10% of the input price on reads
    (writes cost 125% once, then reads are cheap for the 5-minute TTL window — voice
    sessions reuse the same prefix every turn, so this is the main cost lever).
  * Output is capped (`max_output_tokens`, default 1024) — spoken replies must be short.
  * Default model is Haiku-class: it is Anthropic's cheapest/fastest tier, which is what
    real-time voice needs. Set MMAVIE_ANTHROPIC_MODEL=claude-sonnet-4-5 for harder tasks
    at ~3x the per-token price. Token usage and estimated USD cost are exported as metrics
    and returned in the usage payload, so spend is visible per call.

Failures: 429/529/5xx from Anthropic are retried once (honouring Retry-After, capped at
2s) before the error is surfaced; the Gateway's own replica failover is the second layer.
Readiness is "API key configured" only — health probes must never spend API calls.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any

import httpx
from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from prometheus_client import Counter, Histogram
from pydantic import BaseModel, Field, model_validator

from mmavie_common.app import CheckResult, create_service_app
from mmavie_common.auth import make_auth_dependency
from mmavie_common.settings import ConfigError, ServiceSettings

log = logging.getLogger("mmavie.llm_claude")

# USD per million tokens, by model prefix (public list prices; estimates only).
MODEL_PRICES: dict[str, dict[str, float]] = {
    "claude-haiku-4-5": {"input": 1.00, "output": 5.00, "cache_read": 0.10, "cache_write": 1.25},
    "claude-sonnet-4-5": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-opus-4-5": {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
}
DEFAULT_PRICES = MODEL_PRICES["claude-haiku-4-5"]


def prices_for(model: str) -> dict[str, float]:
    for prefix, prices in MODEL_PRICES.items():
        if model.startswith(prefix):
            return prices
    return DEFAULT_PRICES


def estimate_cost_usd(model: str, usage: dict[str, int]) -> float:
    p = prices_for(model)
    return (
        usage.get("input_tokens", 0) * p["input"]
        + usage.get("output_tokens", 0) * p["output"]
        + usage.get("cache_read_input_tokens", 0) * p["cache_read"]
        + usage.get("cache_creation_input_tokens", 0) * p["cache_write"]
    ) / 1_000_000


class Settings(ServiceSettings):
    service_name: str = "llm-Muse"
    # MMAVIE_ANTHROPIC_API_KEY (env_prefix) or the conventional ANTHROPIC_API_KEY
    # (picked up by _key_from_env below — a validation_alias would break
    # programmatic construction by field name).
    anthropic_api_key: str = ""

    @model_validator(mode="before")
    @classmethod
    def _key_from_env(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("anthropic_api_key"):
            data = {**data, "anthropic_api_key": os.environ.get("ANTHROPIC_API_KEY", "")}
        return data
    anthropic_model: str = "claude-haiku-4-5"
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_version: str = "2023-06-01"
    # Applied only when the caller does not specify a temperature. Voice replies
    # should be fairly deterministic; 0.4 keeps some natural variation.
    anthropic_temperature: float | None = Field(default=0.4, ge=0, le=1)
    max_output_tokens: int = Field(default=1024, ge=64, le=8192)
    request_timeout_s: float = Field(default=60.0, gt=0, le=300)
    cache_enabled: bool = True

    def validate_for_start(self) -> None:
        super().validate_for_start()
        if self.is_production_like and not self.anthropic_api_key:
            raise ConfigError("ANTHROPIC_API_KEY must be set in staging/prod (llm-Muse has no fallback model)")


class ChatRequest(BaseModel):
    model: str
    messages: list[dict[str, Any]] = Field(min_length=1)
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    max_tokens: int | None = Field(default=None, ge=1, le=8192)
    temperature: float | None = None


# ------------------------------------------------------------------ translation: OpenAI -> Anthropic
def _text_blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    blocks: list[dict[str, Any]] = []
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text" and part.get("text"):
                blocks.append({"type": "text", "text": str(part["text"])})
            elif part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                if url.startswith("data:"):
                    header, _, data = url.partition(",")
                    media_type = header.split(";")[0].removeprefix("data:") or "image/png"
                    blocks.append({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}})
                elif url:
                    blocks.append({"type": "image", "source": {"type": "url", "url": url}})
    return blocks


def openai_messages_to_anthropic(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (system_blocks, anthropic_messages). Alternating roles are enforced by merging."""
    system_blocks: list[dict[str, Any]] = []
    out: list[dict[str, Any]] = []

    def add(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})

    for msg in messages:
        role = msg.get("role")
        if role == "system":
            system_blocks.extend(_text_blocks(msg.get("content")))
        elif role == "tool":
            add("user", [{
                "type": "tool_result",
                "tool_use_id": msg.get("tool_call_id") or "",
                "content": str(msg.get("content") or ""),
            }])
        elif role == "assistant":
            blocks = _text_blocks(msg.get("content"))
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                raw = fn.get("arguments")
                try:
                    parsed = json.loads(raw) if isinstance(raw, str) else (raw or {})
                except json.JSONDecodeError:
                    parsed = {}
                blocks.append({
                    "type": "tool_use",
                    "id": tc.get("id") or "",
                    "name": fn.get("name") or "",
                    "input": parsed if isinstance(parsed, dict) else {},
                })
            add("assistant", blocks)
        else:  # user (default)
            add("user", _text_blocks(msg.get("content")))
    if not out:
        out.append({"role": "user", "content": [{"type": "text", "text": "(begin)"}]})
    elif out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(begin)"}]})
    return system_blocks, out


def openai_tools_to_anthropic(tools: list[dict[str, Any]] | None, *, cache: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in tools or []:
        fn = t.get("function") or t
        params = fn.get("parameters") or {"type": "object", "properties": {}}
        if not isinstance(params, dict) or params.get("type") != "object":
            params = {"type": "object", "properties": {}}
        out.append({
            "name": fn.get("name") or "",
            "description": fn.get("description") or "",
            "input_schema": params,
        })
    if cache and out:
        out[-1]["cache_control"] = {"type": "ephemeral"}
    return out


def build_anthropic_payload(req: ChatRequest, settings: Settings) -> dict[str, Any]:
    system_blocks, messages = openai_messages_to_anthropic(req.messages)
    if settings.cache_enabled and system_blocks:
        system_blocks[-1]["cache_control"] = {"type": "ephemeral"}
    payload: dict[str, Any] = {
        "model": settings.anthropic_model,
        "max_tokens": min(req.max_tokens or settings.max_output_tokens, settings.max_output_tokens),
        "messages": messages,
        "stream": req.stream,
    }
    if system_blocks:
        payload["system"] = system_blocks
    temperature = req.temperature if req.temperature is not None else settings.anthropic_temperature
    if temperature is not None:
        payload["temperature"] = temperature
    tools = openai_tools_to_anthropic(req.tools, cache=settings.cache_enabled)
    if tools:
        payload["tools"] = tools
    return payload


# ------------------------------------------------------------------ translation: Anthropic -> OpenAI
STOP_REASON_MAP = {"end_turn": "stop", "stop_sequence": "stop", "tool_use": "tool_calls", "max_tokens": "length"}


def anthropic_usage_to_openai(usage: dict[str, Any] | None, model: str) -> dict[str, Any]:
    u = usage or {}
    inp = int(u.get("input_tokens") or 0)
    cache_read = int(u.get("cache_read_input_tokens") or 0)
    cache_write = int(u.get("cache_creation_input_tokens") or 0)
    out = int(u.get("output_tokens") or 0)
    anthropic_usage = {
        "input_tokens": inp,
        "output_tokens": out,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
    }
    return {
        "prompt_tokens": inp + cache_read + cache_write,
        "completion_tokens": out,
        "total_tokens": inp + cache_read + cache_write + out,
        "cache_read_tokens": cache_read,
        "cache_creation_tokens": cache_write,
        "cost_usd_estimate": round(estimate_cost_usd(model, anthropic_usage), 6),
    }


def anthropic_to_openai(body: dict[str, Any], model: str) -> dict[str, Any]:
    texts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for block in body.get("content") or []:
        if block.get("type") == "text":
            texts.append(block.get("text") or "")
        elif block.get("type") == "tool_use":
            tool_calls.append({
                "id": block.get("id") or ("call_" + uuid.uuid4().hex[:12]),
                "type": "function",
                "function": {
                    "name": block.get("name") or "",
                    "arguments": json.dumps(block.get("input") or {}),
                },
            })
    message: dict[str, Any] = {"role": "assistant", "content": "".join(texts) or None}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": body.get("id") or ("chatcmpl-" + uuid.uuid4().hex[:16]),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": STOP_REASON_MAP.get(body.get("stop_reason") or "", "stop"),
        }],
        "usage": anthropic_usage_to_openai(body.get("usage"), model),
    }


class StreamTranslator:
    """Anthropic SSE events -> OpenAI chat.completion.chunk lines ('data: ...' + blank line)."""

    def __init__(self, model: str):
        self.model = model
        self.cid = "chatcmpl-" + uuid.uuid4().hex[:16]
        self.created = int(time.time())
        self._role_sent = False
        self._tool_index_by_block: dict[int, int] = {}
        self._next_tool_index = 0
        self._usage: dict[str, Any] = {}
        self._finish_reason: str | None = None

    def _chunk(self, delta: dict[str, Any], finish: str | None = None, usage: dict[str, Any] | None = None) -> str:
        body: dict[str, Any] = {
            "id": self.cid,
            "object": "chat.completion.chunk",
            "created": self.created,
            "model": self.model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        if usage is not None:
            body["usage"] = usage
        return f"data: {json.dumps(body)}\n\n"

    def feed(self, event_type: str, data: dict[str, Any]) -> list[str]:
        lines: list[str] = []
        if event_type == "message_start":
            msg = data.get("message") or {}
            if msg.get("id"):
                self.cid = msg["id"] if str(msg["id"]).startswith("chatcmpl-") else self.cid
            self._usage.update(msg.get("usage") or {})
            if not self._role_sent:
                lines.append(self._chunk({"role": "assistant"}))
                self._role_sent = True
        elif event_type == "content_block_start":
            block = data.get("content_block") or {}
            idx = int(data.get("index", 0))
            if block.get("type") == "tool_use":
                t_idx = self._next_tool_index
                self._next_tool_index += 1
                self._tool_index_by_block[idx] = t_idx
                lines.append(self._chunk({"tool_calls": [{
                    "index": t_idx,
                    "id": block.get("id") or ("call_" + uuid.uuid4().hex[:12]),
                    "type": "function",
                    "function": {"name": block.get("name") or "", "arguments": ""},
                }]}))
            if block.get("type") == "text" and block.get("text"):
                lines.append(self._chunk({"content": block["text"]}))
        elif event_type == "content_block_delta":
            idx = int(data.get("index", 0))
            delta = data.get("delta") or {}
            if delta.get("type") == "text_delta" and delta.get("text"):
                lines.append(self._chunk({"content": delta["text"]}))
            elif delta.get("type") == "input_json_delta" and idx in self._tool_index_by_block:
                lines.append(self._chunk({"tool_calls": [{
                    "index": self._tool_index_by_block[idx],
                    "function": {"arguments": delta.get("partial_json") or ""},
                }]}))
        elif event_type == "message_delta":
            self._usage.update(data.get("usage") or {})
            stop_reason = (data.get("delta") or {}).get("stop_reason")
            if stop_reason:
                self._finish_reason = STOP_REASON_MAP.get(stop_reason, "stop")
        return lines

    def usage_openai(self) -> dict[str, Any]:
        return anthropic_usage_to_openai(self._usage, self.model)

    def finish(self) -> list[str]:
        usage = anthropic_usage_to_openai(self._usage, self.model) if self._usage else None
        return [
            self._chunk({}, self._finish_reason or "stop", usage=usage),
            "data: [DONE]\n\n",
        ]


# ------------------------------------------------------------------ service
RETRYABLE_STATUSES = {429, 500, 502, 503, 529}


def build_app(settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None):
    settings = settings or Settings()

    async def backend_ready(_app) -> CheckResult:
        if not settings.anthropic_api_key:
            return CheckResult(False, "ANTHROPIC_API_KEY/MMAVIE_ANTHROPIC_API_KEY not configured")
        return CheckResult(True, f"anthropic key configured (model {settings.anthropic_model})")

    async def start(app):
        app.state.anthropic = httpx.AsyncClient(
            base_url=settings.anthropic_base_url.rstrip("/"),
            transport=transport,
            timeout=httpx.Timeout(settings.request_timeout_s, connect=10.0),
        )

    async def stop(app):
        await app.state.anthropic.aclose()

    app = create_service_app(settings, title="MMA-VIE Claude LLM", readiness={"backend": backend_ready},
                             on_startup=[start], on_shutdown=[stop])
    reg = app.state.metrics_registry
    requests_total = Counter("mmavie_llm_claude_requests_total", "Chat requests by outcome",
                             ["outcome"], registry=reg)
    tokens_total = Counter("mmavie_llm_claude_tokens_total", "Tokens by kind", ["kind"], registry=reg)
    cost_total = Counter("mmavie_llm_claude_cost_usd_estimate_total", "Estimated USD spend", registry=reg)
    latency = Histogram("mmavie_llm_claude_latency_seconds", "Anthropic call latency", registry=reg)
    auth = make_auth_dependency(settings)

    def _record(usage_openai: dict[str, Any]) -> None:
        tokens_total.labels("input").inc(usage_openai.get("prompt_tokens", 0))
        tokens_total.labels("output").inc(usage_openai.get("completion_tokens", 0))
        tokens_total.labels("cache_read").inc(usage_openai.get("cache_read_tokens", 0))
        tokens_total.labels("cache_write").inc(usage_openai.get("cache_creation_tokens", 0))
        cost_total.inc(float(usage_openai.get("cost_usd_estimate") or 0))

    def anthropic_headers() -> dict[str, str]:
        return {
            "x-api-key": settings.anthropic_api_key,
            "anthropic-version": settings.anthropic_version,
            "content-type": "application/json",
        }

    async def _post_with_retry(client: httpx.AsyncClient, payload: dict[str, Any]) -> httpx.Response:
        """One retry on transient Anthropic statuses, before any bytes are consumed."""
        resp = await client.post("/v1/messages", json=payload, headers=anthropic_headers())
        if resp.status_code in RETRYABLE_STATUSES:
            retry_after = resp.headers.get("retry-after", "")
            try:
                delay = min(float(retry_after), 2.0)
            except ValueError:
                delay = 0.5
            await asyncio.sleep(delay if delay > 0 else 0.5)
            resp = await client.post("/v1/messages", json=payload, headers=anthropic_headers())
        return resp

    def error_response(resp: httpx.Response) -> JSONResponse:
        try:
            err = (resp.json().get("error") or {})
            message = str(err.get("message") or "Anthropic API error")
            err_type = str(err.get("type") or "anthropic_error")
        except (ValueError, AttributeError):
            message, err_type = resp.text[:300] or "Anthropic API error", "anthropic_error"
        return JSONResponse(
            status_code=resp.status_code,
            content={"error": {"message": message, "type": err_type, "code": resp.status_code}},
        )

    @app.get("/v1/models")
    async def models(_: str = Depends(auth)):
        return {"object": "list", "data": [{
            "id": settings.anthropic_model, "object": "model", "owned_by": "anthropic",
        }]}

    @app.post("/v1/chat/completions")
    async def chat(req: ChatRequest, _: str = Depends(auth)):
        if req.model != settings.anthropic_model:
            raise HTTPException(404, f"model '{req.model}' not served here (this instance serves '{settings.anthropic_model}')")
        if not settings.anthropic_api_key:
            raise HTTPException(503, "ANTHROPIC_API_KEY is not configured on llm-Muse")
        client: httpx.AsyncClient = app.state.anthropic
        payload = build_anthropic_payload(req, settings)
        started = time.perf_counter()
        try:
            if not req.stream:
                resp = await _post_with_retry(client, payload)
                latency.observe(time.perf_counter() - started)
                if resp.status_code != 200:
                    requests_total.labels("error").inc()
                    return error_response(resp)
                body = anthropic_to_openai(resp.json(), settings.anthropic_model)
                _record(body["usage"])
                requests_total.labels("ok").inc()
                return JSONResponse(body, headers={"x-llm-cost-usd": str(body["usage"]["cost_usd_estimate"])})

            # Open the upstream stream BEFORE returning so Anthropic error
            # statuses propagate as real HTTP errors (the Gateway fails over
            # on >=500 before the first byte, exactly as with llm-fake).
            async def _open_stream() -> httpx.Response:
                request = client.build_request(
                    "POST", "/v1/messages", json=payload, headers=anthropic_headers())
                return await client.send(request, stream=True)

            upstream_resp = await _open_stream()
            if upstream_resp.status_code in RETRYABLE_STATUSES:
                await upstream_resp.aclose()
                retry_after = upstream_resp.headers.get("retry-after", "")
                try:
                    delay = min(float(retry_after), 2.0)
                except ValueError:
                    delay = 0.5
                await asyncio.sleep(delay if delay > 0 else 0.5)
                upstream_resp = await _open_stream()
            if upstream_resp.status_code != 200:
                body = await upstream_resp.aread()
                await upstream_resp.aclose()
                latency.observe(time.perf_counter() - started)
                requests_total.labels("error").inc()
                try:
                    err = (json.loads(body).get("error") or {})
                    message = str(err.get("message") or "Anthropic API error")
                    err_type = str(err.get("type") or "anthropic_error")
                except (ValueError, AttributeError):
                    message, err_type = "Anthropic API error", "anthropic_error"
                return JSONResponse(
                    status_code=upstream_resp.status_code,
                    content={"error": {"message": message, "type": err_type, "code": upstream_resp.status_code}},
                )

            translator = StreamTranslator(settings.anthropic_model)

            async def gen():
                try:
                    event_type = ""
                    async for line in upstream_resp.aiter_lines():
                        if line.startswith("event: "):
                            event_type = line[7:].strip()
                        elif line.startswith("data: "):
                            try:
                                data = json.loads(line[6:])
                            except json.JSONDecodeError:
                                continue
                            for out_line in translator.feed(event_type, data):
                                yield out_line
                    for out_line in translator.finish():
                        yield out_line
                    _record(translator.usage_openai())
                    requests_total.labels("ok").inc()
                except httpx.HTTPError as exc:
                    log.warning("anthropic stream transport error mid-response: %s", type(exc).__name__)
                    yield "data: " + json.dumps({"error": {"message": type(exc).__name__}}) + "\n\n"
                    yield "data: [DONE]\n\n"
                    requests_total.labels("error").inc()
                finally:
                    await upstream_resp.aclose()
                    latency.observe(time.perf_counter() - started)

            return StreamingResponse(gen(), media_type="text/event-stream")
        except httpx.HTTPError as exc:
            requests_total.labels("error").inc()
            raise HTTPException(502, f"Anthropic API unreachable: {type(exc).__name__}") from exc

    return app


def app_factory():
    return build_app()
