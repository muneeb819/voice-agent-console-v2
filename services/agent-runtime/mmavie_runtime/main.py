"""MMA Agent Runtime — Phase 4 conversation engine + contract validation.

The per-call state machine (mmavie_runtime.conversation) enforces CampaignPolicy in code
around every Gateway LLM turn and tool call. Console V2 and the Audio Engine drive calls
through /v1/sessions; Console V2 validates configs with the same contracts before saving.
"""
from __future__ import annotations

import httpx
from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from mmavie_common.app import CheckResult, create_service_app
from mmavie_common.auth import make_auth_dependency
from mmavie_common.contracts import CONTRACT_VERSION
from mmavie_common.contracts.agent import AgentVersion
from mmavie_common.contracts.policy import CampaignPolicy
from mmavie_common.settings import DEV_TOKEN_PREFIX, ConfigError, ServiceSettings

from .conversation import (
    BargeInRequest,
    CallingWindowBlocked,
    ConversationEngine,
    RuntimeFault,
    StartSessionRequest,
    TurnRequest,
)
from .recorder import PostgresRecorder


class Settings(ServiceSettings):
    service_name: str = "agent-runtime"
    gateway_url: str = "http://gateway:8000"
    gateway_token: str = ""
    database_url: str = ""
    max_active_sessions: int = Field(default=100, ge=1, le=5000)
    session_ttl_seconds: int = Field(default=7200, ge=60, le=86400)
    llm_timeout_s: float = Field(default=30.0, gt=1, le=180)

    def validate_for_start(self) -> None:
        super().validate_for_start()
        if self.is_production_like and (
            not self.gateway_token
            or self.gateway_token.startswith(DEV_TOKEN_PREFIX)
            or len(self.gateway_token) < 32
        ):
            raise ConfigError("MMAVIE_GATEWAY_TOKEN must be a non-dev secret (>= 32 chars) in staging/prod")


def build_app(settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None):
    settings = settings or Settings()

    async def gateway_ready(_app) -> CheckResult:
        try:
            async with httpx.AsyncClient(transport=transport, timeout=2) as c:
                r = await c.get(f"{settings.gateway_url}/readyz")
            return CheckResult(r.status_code == 200, f"gateway readyz {r.status_code}")
        except httpx.HTTPError as exc:
            return CheckResult(False, f"gateway unreachable: {type(exc).__name__}")

    recorder = PostgresRecorder(settings.database_url) if settings.database_url else None
    conversations = ConversationEngine(
        settings.gateway_url,
        settings.gateway_token,
        transport=transport,
        recorder=recorder,
        strict_recorder=settings.is_production_like,
        max_active_sessions=settings.max_active_sessions,
        session_ttl_seconds=settings.session_ttl_seconds,
        llm_timeout_s=settings.llm_timeout_s,
    )

    app = create_service_app(settings, title="MMA Agent Runtime", readiness={"gateway": gateway_ready})
    app.state.conversations = conversations
    auth = make_auth_dependency(settings)

    @app.exception_handler(RuntimeFault)
    async def _runtime_fault(_req: Request, exc: RuntimeFault):
        body: dict = {"detail": str(exc)}
        if isinstance(exc, CallingWindowBlocked):
            body["decision"] = exc.decision.model_dump(mode="json")
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.post("/v1/validate/agent-version")
    async def validate_agent(spec: AgentVersion, _: str = Depends(auth)):
        return {"valid": True, "contract_version": CONTRACT_VERSION, "agent_id": spec.agent_id, "version": spec.version}

    @app.post("/v1/validate/campaign-policy")
    async def validate_policy(policy: CampaignPolicy, _: str = Depends(auth)):
        return {"valid": True, "contract_version": CONTRACT_VERSION, "campaign_id": policy.campaign_id,
                "hard_rules": {"stop_phrases": len(policy.stop_phrases), "output_rules": len(policy.output_rules),
                               "disclosures": len(policy.disclosures),
                               "transfer_facts": len(policy.transfer.required_caller_facts)}}

    @app.post("/v1/sessions", status_code=201)
    async def start_session(req: StartSessionRequest, _: str = Depends(auth)):
        return await conversations.start_session(req)

    @app.get("/v1/sessions/{session_id}")
    async def get_session(session_id: str, _: str = Depends(auth)):
        return await conversations.describe(session_id)

    @app.post("/v1/sessions/{session_id}/turns")
    async def caller_turn(session_id: str, req: TurnRequest, _: str = Depends(auth)):
        return await conversations.handle_turn(session_id, req)

    @app.post("/v1/sessions/{session_id}/barge-in")
    async def barge_in(session_id: str, req: BargeInRequest | None = None, _: str = Depends(auth)):
        return await conversations.barge_in(session_id, req or BargeInRequest())

    return app


def app_factory():
    return build_app()
