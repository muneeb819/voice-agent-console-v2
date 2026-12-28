"""MMA AI Gateway — the single internal entry point to all MMA-VIE inference.

Routes:
  * authenticated, OpenAI-compatible LLM routing (/v1/chat/completions, streaming and not)
  * alias -> upstream replicas from a validated route table (internal upstreams only)
  * active health probing, failover before the first byte, per-upstream load shedding
  * readiness = every route has at least one healthy upstream
  * speech: WebSocket STT/TTS relay and one-shot TTS (see speech.py, added in Phase 2)
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from prometheus_client import Counter, Gauge
from pydantic import Field

from mmavie_common.app import CheckResult, create_service_app
from mmavie_common.auth import make_auth_dependency
from mmavie_common.contracts.routing import Route, RouteTable, Upstream
from mmavie_common.settings import ConfigError, ServiceSettings

from .speech import register_speech_routes

log = logging.getLogger("mmavie.gateway")


class Settings(ServiceSettings):
    service_name: str = "gateway"
    gateway_routes_file: Path = Path("config/gateway.routes.json")
    gateway_probe_interval_s: float = Field(default=5.0, gt=0, le=3600)
    gateway_upstream_timeout_s: float = Field(default=60.0, gt=0, le=3600)
    gateway_connect_timeout_s: float = Field(default=2.0, gt=0, le=120)


@dataclass
class UpstreamState:
    up: Upstream
    healthy: bool = False
    detail: str = "not probed yet"
    sem: asyncio.Semaphore = field(init=False)
    _in_flight: int = field(default=0, init=False, repr=False)

    def __post_init__(self):
        self.sem = asyncio.Semaphore(self.up.max_concurrency)

    @property
    def in_flight(self) -> int:
        """Slots currently held through try_acquire (never reads semaphore internals)."""
        return self._in_flight

    async def try_acquire(self) -> bool:
        """Take a slot without ever blocking. Returns False when full.

        The check and the counter increment happen with no await between
        them, so in a single event loop two concurrent coroutines cannot
        both take the last slot (the old locked()-then-acquire() shape
        could block forever once the slot was taken by a racing task).
        The semaphore is kept in sync for compatibility with older tests
        that probe ``sem.locked()``.
        """
        if self._in_flight >= self.up.max_concurrency or self.sem.locked():
            return False
        self._in_flight += 1
        await self.sem.acquire()
        return True

    def release_acquired(self) -> None:
        if self._in_flight > 0:
            self._in_flight -= 1
        try:
            self.sem.release()
        except ValueError:  # semaphore already at full value (double release guard)
            self._in_flight = max(0, self._in_flight)

    def headers(self) -> dict[str, str]:
        if not self.up.token_env:
            return {}
        token = os.environ.get(self.up.token_env, "")
        return {"Authorization": f"Bearer {token}"} if token else {}


class RouteState:
    def __init__(self, route: Route):
        self.route = route
        self.upstreams = [UpstreamState(u) for u in route.upstreams]
        self._rr = itertools.count()

    def candidates(self, *, include_unhealthy: bool = False) -> list[UpstreamState]:
        """Upstreams in round-robin order.

        Unhealthy replicas are excluded by default: falling through to one
        costs a full connect timeout per request and delays failover. Callers
        may retry once with ``include_unhealthy=True`` when no healthy replica
        exists at all (probes may be stale; a request is the ground truth) —
        never when a healthy replica was merely busy, which is load shedding.
        """
        n = len(self.upstreams)
        start = next(self._rr) % n
        ordered = self.upstreams[start:] + self.upstreams[:start]
        healthy = [u for u in ordered if u.healthy]
        if healthy or not include_unhealthy:
            return healthy
        return ordered


def load_routes(path: Path) -> RouteTable:
    if not path.is_file():
        raise ConfigError(
            f"Gateway route file not found: {path} "
            "(set MMAVIE_GATEWAY_ROUTES_FILE, e.g. config/gateway.routes.dev.json)"
        )
    try:
        return RouteTable.model_validate(json.loads(path.read_text()))
    except (json.JSONDecodeError, ValueError) as exc:
        raise ConfigError(f"Invalid gateway route file {path}: {exc}") from exc


def build_app(settings: Settings | None = None, *, routes: RouteTable | None = None,
              transport: httpx.AsyncBaseTransport | None = None):
    settings = settings or Settings()
    table = routes or load_routes(settings.gateway_routes_file)
    states = {r.alias: RouteState(r) for r in table.routes}

    async def probe_once(app) -> None:
        client: httpx.AsyncClient = app.state.http

        async def probe(us: UpstreamState):
            try:
                r = await client.get(f"{us.up.url}/readyz", headers=us.headers(), timeout=settings.gateway_connect_timeout_s)
                us.healthy, us.detail = r.status_code == 200, f"readyz {r.status_code}"
            except httpx.HTTPError as exc:
                us.healthy, us.detail = False, f"{type(exc).__name__}"
        await asyncio.gather(*(probe(u) for s in states.values() for u in s.upstreams))
        for alias, s in states.items():
            healthy_gauge.labels(alias).set(sum(u.healthy for u in s.upstreams))

    async def start(app):
        timeout = httpx.Timeout(settings.gateway_upstream_timeout_s, connect=settings.gateway_connect_timeout_s)
        app.state.http = httpx.AsyncClient(transport=transport, timeout=timeout)
        await probe_once(app)

        async def loop():
            while True:
                await asyncio.sleep(settings.gateway_probe_interval_s)
                try:
                    await probe_once(app)
                except Exception:  # noqa: BLE001 - probing must never stop
                    log.exception("probe loop error")

        app.state.prober = asyncio.create_task(loop())

    async def stop(app):
        app.state.prober.cancel()
        await app.state.http.aclose()

    async def routes_ready(_app) -> CheckResult:
        missing = [a for a, s in states.items() if not any(u.healthy for u in s.upstreams)]
        return CheckResult(not missing, f"no healthy upstream for {missing}" if missing else f"{len(states)} routes healthy")

    app = create_service_app(settings, title="MMA AI Gateway", readiness={"routes": routes_ready},
                             on_startup=[start], on_shutdown=[stop])
    app.state.routes = states
    reg = app.state.metrics_registry
    healthy_gauge = Gauge("mmavie_gateway_healthy_upstreams", "Healthy upstreams per alias", ["alias"], registry=reg)
    failovers = Counter("mmavie_gateway_upstream_failures_total", "Upstream attempts that failed", ["alias"], registry=reg)
    shed = Counter("mmavie_gateway_load_shed_total", "Requests rejected because all upstreams were busy", ["alias"], registry=reg)
    auth = make_auth_dependency(settings)

    @app.get("/v1/models")
    async def list_models(_: str = Depends(auth)):
        return {"object": "list", "data": [
            {"id": a, "object": "model", "owned_by": "mmavie", "kind": s.route.kind,
             "healthy_upstreams": sum(u.healthy for u in s.upstreams), "total_upstreams": len(s.upstreams)}
            for a, s in states.items()]}

    @app.get("/v1/routes/health")
    async def route_health(_: str = Depends(auth)):
        return {a: [{"url": u.up.url, "healthy": u.healthy, "detail": u.detail,
                     "in_flight": u.in_flight} for u in s.upstreams]
                for a, s in states.items()}

    async def forward_http(request: Request, state: RouteState, path: str, upstream_body: dict,
                           caller: str, stream: bool) -> Response:
        """POST to a healthy upstream for the route; fail over before the first byte; shed when full."""
        alias = state.route.alias
        client: httpx.AsyncClient = request.app.state.http
        last_error = "no upstream available"
        # Two passes max: healthy replicas first; only if none is healthy do we
        # try the unhealthy ones (probes can be stale, and a 60s stall per dead
        # replica per request is worse than one desperation attempt). When a
        # healthy replica was merely busy, shedding (503) is the correct answer.
        for attempt_pass in (False, True):
            candidates = state.candidates(include_unhealthy=attempt_pass)
            if not candidates:
                continue
            any_busy = False
            for us in candidates:
                if not await us.try_acquire():
                    any_busy = True
                    continue
                try:
                    req = client.build_request("POST", f"{us.up.url}{path}", json=upstream_body,
                                               headers={**us.headers(), "x-request-id": request.headers.get("x-request-id", ""),
                                                        "x-mmavie-caller": caller})
                    resp = await client.send(req, stream=True)
                except httpx.HTTPError as exc:
                    us.release_acquired()
                    us.healthy, us.detail = False, f"{type(exc).__name__} on request"
                    failovers.labels(alias).inc()
                    last_error = f"{type(exc).__name__}"
                    continue
                if resp.status_code >= 500:
                    await resp.aclose()
                    us.release_acquired()
                    failovers.labels(alias).inc()
                    last_error = f"upstream status {resp.status_code}"
                    continue
                media_type = resp.headers.get("content-type", "application/octet-stream")
                if not stream:
                    try:
                        content = await resp.aread()
                    finally:
                        await resp.aclose()
                        us.release_acquired()
                    return Response(content, status_code=resp.status_code, media_type=media_type)

                async def relay(resp=resp, us=us):
                    try:
                        async for chunk in resp.aiter_raw():
                            yield chunk
                    finally:
                        await resp.aclose()
                        us.release_acquired()

                return StreamingResponse(relay(), status_code=resp.status_code, media_type=media_type)
            if any_busy:
                shed.labels(alias).inc()
                return JSONResponse({"detail": f"all upstreams for '{alias}' are at capacity"}, status_code=503,
                                    headers={"Retry-After": "1"})
        raise HTTPException(502, f"all upstreams for '{alias}' failed: {last_error}")

    @app.post("/v1/chat/completions")
    async def chat(request: Request, caller: str = Depends(auth)):
        try:
            body = await request.json()
        except json.JSONDecodeError as exc:
            raise HTTPException(400, "body must be JSON") from exc
        alias = body.get("model") if isinstance(body, dict) else None
        state = states.get(alias) if isinstance(alias, str) else None
        if state is None or state.route.kind != "llm":
            raise HTTPException(404, f"unknown LLM model alias '{alias}'")
        return await forward_http(request, state, "/v1/chat/completions",
                                  {**body, "model": state.route.upstream_model}, caller, bool(body.get("stream")))

    register_speech_routes(app, settings=settings, states=states, failovers=failovers,
                           forward_http=forward_http, auth=auth)

    return app


def app_factory():
    return build_app()
