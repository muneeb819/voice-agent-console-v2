"""Per-call conversation state machine — Phase 4 (part 2).

Ties the immutable AgentVersion + CampaignPolicy to the PolicyEngine and the Gateway LLM:

  caller STT final -> PolicyEngine.on_caller_turn (stop/DNC short-circuits before any LLM call)
    -> PolicyEngine.time_check (wrap-up nudge, or fixed closing at limit)
    -> Gateway /v1/chat/completions (streamed, TTFT measured, built-in tools offered)
    -> every tool call authorized by PolicyEngine (quote-verified facts, transfer gate, dispositions)
    -> every spoken sentence filtered by PolicyEngine.filter_output BEFORE it can reach TTS
    -> verbatim disclosures at opening / on_request / before_transfer
    -> ordered SessionEvents per turn (audit, CDRs, latency metrics)

Barge-in invalidates in-flight output via a per-session generation counter: if the caller
starts speaking while the LLM is still generating, that turn returns no audio.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, Field

from mmavie_common.contracts.agent import BUILTIN_FUNCTIONS, AgentVersion
from mmavie_common.contracts.events import (
    BargeIn,
    CallEnded,
    CallStarted,
    LlmTurn,
    PolicyDecision,
    SessionEvent,
    ToolCall,
    TranscriptFinal,
)
from mmavie_common.contracts.policy import CampaignPolicy

from .policy import CallState, PolicyEngine
from .prompts import build_system_prompt

log = logging.getLogger("mmavie.runtime.conversation")

Transport = Literal["sip", "audiosocket", "browser", "synthetic"]
TurnAction = Literal["continue", "transfer", "end_call"]

SAFE_FALLBACK = "I'm not able to cover those details on this call. How else can I help you today?"
DNC_FAREWELL = "I understand. I'll make sure you're not called again. Goodbye."
RECOVERY_LINE = "Before I can do that, I need a little more information. Could you tell me a bit more about what you need?"
MAX_TOOL_ROUNDS = 4
MAX_HISTORY_MESSAGES = 40

_REQUEST_DISCLOSURE_RX = re.compile(
    r"\b(are you recording|is this recorded|being recorded|call recorded|who is this|who are you|"
    r"what company|real person|are you a robot|are you an? ai)\b",
    re.I,
)

DEFAULT_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "record_caller_fact": {
        "description": "Record a caller-stated fact with an exact verbatim quote from what the caller said.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Fact key, e.g. age_band or transfer_consent"},
                "value": {"type": "string", "description": "Normalized value supported by the quote"},
                "quote": {"type": "string", "description": "Exact substring spoken by the caller"},
            },
            "required": ["name", "value", "quote"],
        },
    },
    "transfer_to_live_agent": {
        "description": "Transfer the call to a live agent once all required facts and consent are recorded.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}},
    },
    "set_disposition": {
        "description": "Set the call disposition from the campaign's allowed list.",
        "parameters": {
            "type": "object",
            "properties": {"disposition": {"type": "string"}},
            "required": ["disposition"],
        },
    },
    "add_to_dnc": {
        "description": "Add the caller to the do-not-call list and end the call politely.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}},
    },
    "end_call": {
        "description": "Politely end the call.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}},
    },
}


class RuntimeFault(Exception):
    """Base class for errors mapped to HTTP responses by the service layer."""

    status_code = 400


class SessionNotFound(RuntimeFault):
    status_code = 404


class SessionEnded(RuntimeFault):
    status_code = 409


class CapacityExceeded(RuntimeFault):
    status_code = 503


class UpstreamUnavailable(RuntimeFault):
    status_code = 502


class SpecConflict(RuntimeFault):
    status_code = 409


class CallingWindowBlocked(RuntimeFault):
    status_code = 409

    def __init__(self, decision: PolicyDecision):
        super().__init__(decision.detail)
        self.decision = decision


# ------------------------------------------------------------------ request models
class StartSessionRequest(BaseModel):
    agent: AgentVersion
    policy: CampaignPolicy
    workspace_id: str = Field(default="default", pattern=r"^[a-z0-9_-]{1,64}$")
    transport: Transport = "browser"
    lead_timezone: str = Field(default="UTC", min_length=1, max_length=64)
    enforce_calling_window: bool | None = None
    lead_id: str | None = Field(default=None, max_length=80)


class TurnRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    stt_model: str | None = Field(default=None, max_length=120)
    end_of_speech_to_final_ms: float = Field(default=0, ge=0)
    elapsed_s: float | None = Field(default=None, ge=0)


class BargeInRequest(BaseModel):
    speech_to_silence_ms: float = Field(default=0, ge=0)


# ------------------------------------------------------------------ session state
@dataclass
class Session:
    id: str
    agent: AgentVersion
    policy: CampaignPolicy
    engine: PolicyEngine
    state: CallState
    workspace_id: str
    transport: Transport
    lead_timezone: str
    started_at: datetime
    turn: int = 0
    wrap_up_sent: bool = False
    generation: int = 0
    action: TurnAction = "continue"
    end_reason: str | None = None
    ended_at: datetime | None = None
    last_activity: datetime = field(default_factory=lambda: datetime.now(UTC))
    messages: list[dict[str, Any]] = field(default_factory=list)
    events: list[SessionEvent] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def status(self) -> Literal["active", "ended"]:
        return "ended" if self.state.ended else "active"

    def elapsed_s(self, now: datetime | None = None) -> float:
        return max(0.0, ((now or datetime.now(UTC)) - self.started_at).total_seconds())

    def emit(self, event: SessionEvent) -> None:
        self.events.append(event)


class SessionRecorder(Protocol):
    async def on_start(self, session: Session) -> None: ...
    async def on_events(self, session: Session, events: list[SessionEvent]) -> None: ...
    async def on_end(self, session: Session) -> None: ...


@dataclass
class _LlmResult:
    content: str
    tool_calls: list[dict[str, Any]]
    ttft_ms: float
    output_tokens: int


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text.strip()) if s.strip()]


def _now() -> datetime:
    return datetime.now(UTC)


def fn_args_key(tc: dict[str, Any]) -> str:
    fn = tc.get("function") or {}
    raw = fn.get("arguments")
    args = raw if isinstance(raw, str) else json.dumps(raw, sort_keys=True)
    return f"{fn.get('name') or ''}:{args}"


class ConversationEngine:
    def __init__(
        self,
        gateway_url: str,
        gateway_token: str = "",
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        recorder: SessionRecorder | None = None,
        strict_recorder: bool = False,
        max_active_sessions: int = 100,
        session_ttl_seconds: int = 7200,
        llm_timeout_s: float = 30.0,
    ):
        self.gateway_url = gateway_url.rstrip("/")
        self.gateway_token = gateway_token
        self._transport = transport
        self._recorder = recorder
        self._strict_recorder = strict_recorder
        self._max_active = max_active_sessions
        self._ttl = session_ttl_seconds
        self._timeout = llm_timeout_s
        self._sessions: dict[str, Session] = {}

    # -------------------------------------------------------------- helpers
    def _sweep(self) -> None:
        cutoff = _now().timestamp() - self._ttl
        stale = [sid for sid, s in self._sessions.items()
                 if s.last_activity.timestamp() < cutoff or
                 (s.ended_at is not None and s.ended_at.timestamp() < _now().timestamp() - 300)]
        for sid in stale:
            del self._sessions[sid]

    async def _record(self, fn_name: str, *args: Any) -> None:
        if self._recorder is None:
            return
        try:
            await getattr(self._recorder, fn_name)(*args)
        except SpecConflict:
            raise
        except Exception as exc:
            if self._strict_recorder:
                log.error("session recorder failed closed: %s", exc)
                raise UpstreamUnavailable("session recorder unavailable; refusing unrecorded call") from exc
            log.warning("session recorder error (non-strict dev mode): %s", exc)

    async def _flush_events(self, session: Session, from_idx: int) -> None:
        new_events = session.events[from_idx:]
        if new_events:
            await self._record("on_events", session, new_events)

    def _tools_for(self, agent: AgentVersion) -> list[dict[str, Any]]:
        # Built-in tools are always offered (with DEFAULT_TOOL_SCHEMAS) even
        # when the agent version does not declare them: PolicyEngine — not
        # the tool list — is the security boundary for transfer/disposition/
        # fact recording. A declared FunctionSpec only overrides the
        # description/parameters presented to the model.
        declared = {f.name: f for f in agent.functions}
        tools: list[dict[str, Any]] = []
        for name in sorted(BUILTIN_FUNCTIONS):
            spec = declared.get(name)
            fn = {
                "name": name,
                "description": spec.description if spec else DEFAULT_TOOL_SCHEMAS[name]["description"],
                "parameters": spec.parameters if spec else DEFAULT_TOOL_SCHEMAS[name]["parameters"],
            }
            tools.append({"type": "function", "function": fn})
        for f in agent.functions:
            if not f.builtin and f.name not in BUILTIN_FUNCTIONS:
                tools.append({
                    "type": "function",
                    "function": {"name": f.name, "description": f.description, "parameters": f.parameters},
                })
        return tools

    def _system_message(self, session: Session) -> dict[str, str]:
        # Built by prompts.py: cache-stable prefix (rules/persona/campaign/examples),
        # verified facts last so the prefix survives intact across turns.
        return {"role": "system", "content": build_system_prompt(session.agent, session.policy, session.state.facts)}

    def _filter_peek(self, session: Session, text: str) -> tuple[int, list[str]]:
        """(allowed_count, block_reasons) for `text` WITHOUT emitting events.

        The authoritative pass in _filter_sentences emits the PolicyDecision events;
        this peek only decides whether to ask the model to rephrase before dead air.
        Self-correction fires only when NOTHING would be spoken (allowed == 0):
        a partially blocked reply keeps its allowed sentences with no extra round-trip.
        """
        allowed = 0
        reasons: list[str] = []
        for sentence in split_sentences(text):
            verdict = session.engine.filter_output(sentence)
            if verdict.allowed:
                allowed += 1
            else:
                reasons.append(f"{verdict.rule}: {verdict.detail}")
        return allowed, reasons

    def _window_messages(self, session: Session) -> list[dict[str, Any]]:
        # session.messages holds non-system turns only; the system prompt (with verified facts)
        # is rebuilt on every call so history truncation can never lose verified facts.
        return [self._system_message(session), *session.messages[-MAX_HISTORY_MESSAGES:]]

    def _end(self, session: Session, reason: str, action: TurnAction = "end_call") -> None:
        if session.ended_at is not None:
            return
        session.state.ended = True
        session.ended_at = _now()
        session.end_reason = reason
        session.action = action
        session.emit(CallEnded(
            session_id=session.id, turn=session.turn, reason=reason,
            disposition=session.state.disposition, duration_s=round(session.elapsed_s(session.ended_at), 3),
        ))

    def _play_disclosures(
        self, session: Session, when: str, sentences: list[str], out_meta: list[dict[str, str]],
    ) -> None:
        for v in session.engine.disclosures(when, session.state):
            session.engine.mark_disclosure_played(session.state, v.rule)
            session.emit(v.to_event(session.id, session.turn))
            if v.say:
                sentences.append(v.say)
                out_meta.append({"rule": v.rule, "text": v.say})

    def _filter_sentences(self, session: Session, text: str) -> tuple[list[str], int]:
        allowed: list[str] = []
        blocked = 0
        for sentence in split_sentences(text):
            verdict = session.engine.filter_output(sentence)
            session.emit(verdict.to_event(session.id, session.turn))
            if verdict.allowed:
                allowed.append(sentence)
            else:
                blocked += 1
        if blocked and not allowed:
            fallback_verdict = session.engine.filter_output(SAFE_FALLBACK)
            if fallback_verdict.allowed:
                allowed = [SAFE_FALLBACK]
        return allowed, blocked

    def _snapshot(self, session: Session, from_idx: int) -> dict[str, Any]:
        return {
            "session_id": session.id,
            "status": session.status,
            "turn": session.turn,
            "action": session.action,
            "agent_id": session.agent.agent_id,
            "agent_version": session.agent.version,
            "campaign_id": session.policy.campaign_id,
            "policy_version": session.policy.version,
            "elapsed_s": round(session.elapsed_s(), 2),
            "facts": session.state.facts,
            "disposition": session.state.disposition,
            "disclosures_played": sorted(session.state.disclosures_played),
            "end_reason": session.end_reason,
            "events": [e.model_dump(mode="json") for e in session.events[from_idx:]],
        }

    # -------------------------------------------------------------- start
    async def start_session(self, req: StartSessionRequest) -> dict[str, Any]:
        self._sweep()
        active = sum(1 for s in self._sessions.values() if not s.state.ended)
        if active >= self._max_active:
            raise CapacityExceeded("maximum active sessions reached on this runtime")

        # Per-campaign live-call cap (CampaignPolicy.max_concurrent_calls).
        # Browser/synthetic simulator sessions are not dialer calls, so the
        # cap counts only active telephony sessions of the same campaign.
        if req.transport in ("sip", "audiosocket"):
            campaign_live = sum(
                1 for s in self._sessions.values()
                if not s.state.ended and s.transport in ("sip", "audiosocket")
                and s.policy.campaign_id == req.policy.campaign_id
            )
            if campaign_live >= req.policy.max_concurrent_calls:
                raise CapacityExceeded(
                    f"campaign '{req.policy.campaign_id}' already has {campaign_live} active live calls "
                    f"(max_concurrent_calls={req.policy.max_concurrent_calls})"
                )

        if req.transport in ("sip", "audiosocket") and req.agent.status != "published":
            raise SpecConflict("live telephony calls require a published agent version (drafts are browser-only)")

        enforce_window = req.enforce_calling_window
        if enforce_window is None:
            enforce_window = req.transport in ("sip", "audiosocket")

        engine = PolicyEngine(req.policy)
        state = CallState()
        now = _now()
        sid = f"ses_{uuid.uuid4().hex[:24]}"
        session = Session(
            id=sid, agent=req.agent, policy=req.policy, engine=engine, state=state,
            workspace_id=req.workspace_id, transport=req.transport, lead_timezone=req.lead_timezone,
            started_at=now,
        )
        if enforce_window:
            window = engine.check_connect(req.lead_timezone, now)
            decision = window.to_event(sid, 0)
            if not window.allowed:
                raise CallingWindowBlocked(decision)
            session.emit(decision)
        else:
            session.emit(PolicyDecision(
                session_id=sid, turn=0, rule="calling-window", action="allow",
                detail=f"not enforced for {req.transport} test session",
            ))

        session.emit(CallStarted(
            session_id=sid, turn=0, campaign_id=req.policy.campaign_id,
            agent_id=req.agent.agent_id, agent_version=req.agent.version, transport=req.transport,
        ))

        sentences: list[str] = []
        disclosures: list[dict[str, str]] = []
        self._play_disclosures(session, "opening", sentences, disclosures)
        if req.agent.opening.strip():
            opening_sentences, _ = self._filter_sentences(session, req.agent.opening)
            sentences.extend(opening_sentences)

        await self._record("on_start", session)
        self._sessions[sid] = session
        await self._flush_events(session, 0)
        return {**self._snapshot(session, 0), "sentences": sentences, "disclosures": disclosures}

    # -------------------------------------------------------------- read / barge-in
    def get_session(self, session_id: str) -> Session:
        self._sweep()
        session = self._sessions.get(session_id)
        if session is None:
            raise SessionNotFound(f"session '{session_id}' not found")
        return session

    async def describe(self, session_id: str) -> dict[str, Any]:
        return self._snapshot(self.get_session(session_id), 0)

    async def barge_in(self, session_id: str, req: BargeInRequest) -> dict[str, Any]:
        session = self.get_session(session_id)
        from_idx = len(session.events)
        session.generation += 1
        session.last_activity = _now()
        session.emit(BargeIn(
            session_id=session.id, turn=session.turn, speech_to_silence_ms=req.speech_to_silence_ms,
        ))
        await self._flush_events(session, from_idx)
        return {
            "session_id": session.id,
            "generation": session.generation,
            "cancelled": True,
            "event": session.events[-1].model_dump(mode="json"),
        }

    # -------------------------------------------------------------- caller turn
    async def handle_turn(self, session_id: str, req: TurnRequest) -> dict[str, Any]:
        session = self.get_session(session_id)
        async with session.lock:
            if session.state.ended:
                raise SessionEnded(f"session '{session_id}' has already ended ({session.end_reason})")

            session.turn += 1
            session.last_activity = _now()
            from_idx = len(session.events)
            start_gen = session.generation
            sentences: list[str] = []
            disclosures: list[dict[str, str]] = []
            tool_results: list[dict[str, Any]] = []
            blocked_total = 0
            cancelled = False

            session.emit(TranscriptFinal(
                session_id=session.id, turn=session.turn, text=req.text,
                stt_model=req.stt_model or session.agent.models.stt.alias,
                end_of_speech_to_final_ms=req.end_of_speech_to_final_ms,
            ))

            # 1. Stop/DNC phrases never reach the LLM.
            caller_verdict = session.engine.on_caller_turn(session.state, req.text)
            session.emit(caller_verdict.to_event(session.id, session.turn))
            if not caller_verdict.allowed:
                if caller_verdict.say:
                    sentences.append(caller_verdict.say)
                self._end(session, "stop_phrase")
                await self._finish_turn(session, from_idx)
                return self._turn_response(session, from_idx, sentences, disclosures, tool_results, 0, False)

            # 2. Call-length wrap-up nudge or fixed closing.
            elapsed = req.elapsed_s if req.elapsed_s is not None else session.elapsed_s()
            time_verdict = session.engine.time_check(session.state, elapsed, session.wrap_up_sent)
            if time_verdict is not None:
                session.emit(time_verdict.to_event(session.id, session.turn))
                if time_verdict.action == "end_call":
                    if time_verdict.say:
                        sentences.append(time_verdict.say)
                    self._end(session, "max_call_length")
                    await self._finish_turn(session, from_idx)
                    return self._turn_response(session, from_idx, sentences, disclosures, tool_results, 0, False)
                if time_verdict.rule == "wrap-up":
                    session.wrap_up_sent = True
                    session.messages.append({"role": "system", "content": time_verdict.detail})

            # 3. On-request disclosures play verbatim before any LLM-generated reply.
            if _REQUEST_DISCLOSURE_RX.search(req.text):
                self._play_disclosures(session, "on_request", sentences, disclosures)

            session.messages.append({"role": "user", "content": req.text})
            tools = self._tools_for(session.agent)
            declared_names = {f.name for f in session.agent.functions} | BUILTIN_FUNCTIONS
            spoken_parts: list[str] = []
            blocked_sigs: set[str] = set()
            repeated_block = False
            correction_attempted = False

            for _round in range(MAX_TOOL_ROUNDS):
                llm = await self._complete(session, tools)
                session.emit(LlmTurn(
                    session_id=session.id, turn=session.turn, llm_model=session.agent.models.llm.alias,
                    time_to_first_token_ms=round(llm.ttft_ms, 2), output_tokens=llm.output_tokens,
                ))
                if session.generation != start_gen:
                    cancelled = True
                    break

                assistant_msg: dict[str, Any] = {"role": "assistant", "content": llm.content or None}
                if llm.tool_calls:
                    assistant_msg["tool_calls"] = llm.tool_calls
                session.messages.append(assistant_msg)

                spoken_text = llm.content or ""
                if spoken_text:
                    spoken_parts.append(spoken_text)
                if not llm.tool_calls:
                    # Self-correction: if every sentence would be policy-blocked, the
                    # caller would otherwise hear the generic SAFE_FALLBACK. Give the
                    # model ONE chance to rephrase with the rule named (bounded: once
                    # per turn, and still capped by MAX_TOOL_ROUNDS). Peeking here does
                    # not emit events; the final filter pass remains authoritative.
                    if spoken_text and not correction_attempted:
                        allowed_peek, reasons = self._filter_peek(session, spoken_text)
                        if allowed_peek == 0 and reasons:
                            correction_attempted = True
                            log.info("session %s turn %s: policy self-correction (%s)",
                                     session.id, session.turn, "; ".join(reasons[:2]))
                            session.messages.append({"role": "system", "content": (
                                "CORRECTION: your last reply was blocked by policy and was not spoken. "
                                f"Blocked because: {'; '.join(reasons[:3])}. "
                                "Say the same thing differently, in one or two short sentences, "
                                "without the blocked content."
                            )})
                            continue
                    break
                needs_followup = False
                for tc in llm.tool_calls:
                    result, terminal = self._execute_tool(session, tc, declared_names, tool_results)
                    if terminal:
                        if session.action == "transfer":
                            filtered, b = self._filter_sentences(session, " ".join(spoken_parts))
                            sentences.extend(filtered)
                            blocked_total += b
                            self._play_disclosures(session, "before_transfer", sentences, disclosures)
                            self._end(session, "transfer", action="transfer")
                        break
                    if result.get("ok"):
                        # New verified state (e.g. a caller fact) can unlock a previously blocked tool.
                        blocked_sigs.clear()
                    else:
                        sig = fn_args_key(tc)
                        if sig in blocked_sigs:
                            repeated_block = True
                        blocked_sigs.add(sig)
                    needs_followup = True
                    session.messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                        "content": json.dumps(result),
                    })
                if repeated_block:
                    break
                if session.state.ended:
                    if session.end_reason == "dnc_requested":
                        sentences.append(DNC_FAREWELL)
                    elif session.action == "end_call" and spoken_parts:
                        filtered, b = self._filter_sentences(session, " ".join(spoken_parts))
                        sentences.extend(filtered)
                        blocked_total += b
                    break
                if session.generation != start_gen:
                    cancelled = True
                    break
                if not needs_followup:
                    break
            else:
                log.warning("session %s hit max tool rounds on turn %s", session.id, session.turn)

            if not cancelled and not session.state.ended:
                if spoken_parts:
                    filtered, b = self._filter_sentences(session, " ".join(spoken_parts))
                    sentences.extend(filtered)
                    blocked_total += b
                if not sentences:
                    # Tool loop ended without terminal action or speech (e.g. model kept calling a
                    # policy-blocked tool): never leave the caller in dead air.
                    recovery, b = self._filter_sentences(session, RECOVERY_LINE)
                    sentences.extend(recovery)
                    blocked_total += b

            if cancelled:
                # A barge-in invalidated this turn's audio: nothing queued for TTS.
                sentences = []
                disclosures = []

            await self._finish_turn(session, from_idx)
            return self._turn_response(
                session, from_idx, sentences, disclosures, tool_results, blocked_total, cancelled,
            )

    async def _finish_turn(self, session: Session, from_idx: int) -> None:
        if session.ended_at is not None:
            await self._record("on_end", session)
        await self._flush_events(session, from_idx)

    def _turn_response(
        self,
        session: Session,
        from_idx: int,
        sentences: list[str],
        disclosures: list[dict[str, str]],
        tool_results: list[dict[str, Any]],
        blocked_sentences: int,
        cancelled: bool,
    ) -> dict[str, Any]:
        return {
            **self._snapshot(session, from_idx),
            "sentences": sentences,
            "disclosures": disclosures,
            "tool_results": tool_results,
            "blocked_sentences": blocked_sentences,
            "cancelled": cancelled,
        }

    # -------------------------------------------------------------- tools
    def _execute_tool(
        self,
        session: Session,
        tc: dict[str, Any],
        declared_names: set[str],
        tool_results: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], bool]:
        fn = tc.get("function") or {}
        name = str(fn.get("name") or "")
        raw_args = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            session.emit(PolicyDecision(
                session_id=session.id, turn=session.turn, rule=f"tool:{name}", action="block",
                detail=f"invalid tool arguments: {exc}",
            ))
            session.emit(ToolCall(
                session_id=session.id, turn=session.turn, name=name or "unknown", executed=False,
                result="invalid tool arguments JSON",
            ))
            tool_results.append({"name": name, "executed": False, "result": "invalid tool arguments JSON"})
            return {"ok": False, "error": "invalid tool arguments JSON"}, False

        if name not in declared_names:
            session.emit(PolicyDecision(
                session_id=session.id, turn=session.turn, rule=f"tool:{name}", action="block",
                detail="tool is not declared on this agent version",
            ))
            session.emit(ToolCall(
                session_id=session.id, turn=session.turn, name=name, executed=False,
                result="tool not declared on agent version",
            ))
            tool_results.append({"name": name, "executed": False, "result": "not declared"})
            return {"ok": False, "error": "tool not declared on agent version"}, False

        if name == "record_caller_fact":
            verdict = session.engine.record_caller_fact(
                session.state,
                str(args.get("name") or ""),
                str(args.get("value") or ""),
                str(args.get("quote") or ""),
            )
            executed = verdict.allowed
            terminal = False
        else:
            verdict = session.engine.authorize_tool(session.state, name, args)
            executed = verdict.allowed and name in BUILTIN_FUNCTIONS
            terminal = False
            if verdict.allowed and name == "transfer_to_live_agent":
                if session.state.disposition is None and "XFER" in session.policy.allowed_dispositions:
                    session.state.disposition = "XFER"
                # Disclosures play first; handle_turn emits call_ended once they are queued.
                session.action = "transfer"
                terminal = True
            elif verdict.allowed and name == "end_call":
                self._end(session, "agent_end_call")
                terminal = True
            elif verdict.allowed and name == "add_to_dnc":
                self._end(session, "dnc_requested")
                terminal = True

        detail = verdict.detail if executed or verdict.action != "allow" else (
            "custom tool execution is not enabled in this runtime build"
        )
        session.emit(verdict.to_event(session.id, session.turn))
        session.emit(ToolCall(
            session_id=session.id, turn=session.turn, name=name, executed=executed, result=detail[:500],
        ))
        tool_results.append({"name": name, "executed": executed, "result": detail})
        if terminal and session.end_reason == "dnc_requested":
            # DNC farewell is fixed text; never let the model talk past a DNC request.
            session.messages.append({"role": "assistant", "content": DNC_FAREWELL})
        return {"ok": executed, "rule": verdict.rule, "detail": detail}, terminal

    # -------------------------------------------------------------- Gateway LLM call
    async def _complete(self, session: Session, tools: list[dict[str, Any]]) -> _LlmResult:
        headers = {"Accept": "text/event-stream"}
        if self.gateway_token:
            headers["Authorization"] = f"Bearer {self.gateway_token}"
        params = dict(session.agent.models.llm.params)
        payload: dict[str, Any] = {
            "model": session.agent.models.llm.alias,
            "messages": self._window_messages(session),
            "tools": tools,
            "stream": True,
            **params,
        }
        content_parts: list[str] = []
        tool_acc: dict[int, dict[str, Any]] = {}
        ttft_ms: float | None = None
        usage_tokens = 0
        start = time.perf_counter()

        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as client:
                async with client.stream(
                    "POST", f"{self.gateway_url}/v1/chat/completions", headers=headers, json=payload,
                ) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode("utf-8", "replace")[:300]
                        raise UpstreamUnavailable(f"gateway LLM error {resp.status_code}: {body}")
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data = line[6:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if chunk.get("usage"):
                            usage_tokens = int(chunk["usage"].get("completion_tokens") or 0)
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content")
                        if piece:
                            if ttft_ms is None:
                                ttft_ms = (time.perf_counter() - start) * 1000
                            content_parts.append(piece)
                        for tc_delta in delta.get("tool_calls") or []:
                            if ttft_ms is None:
                                ttft_ms = (time.perf_counter() - start) * 1000
                            idx = int(tc_delta.get("index", 0))
                            acc = tool_acc.setdefault(idx, {
                                "id": "", "type": "function",
                                "function": {"name": "", "arguments": ""},
                            })
                            if tc_delta.get("id"):
                                acc["id"] += tc_delta["id"]
                            fn = tc_delta.get("function") or {}
                            if fn.get("name"):
                                acc["function"]["name"] += fn["name"]
                            if fn.get("arguments"):
                                acc["function"]["arguments"] += fn["arguments"]
        except UpstreamUnavailable:
            raise
        except (httpx.HTTPError, TimeoutError) as exc:
            raise UpstreamUnavailable(f"gateway LLM request failed: {type(exc).__name__}") from exc

        content = "".join(content_parts)
        tool_calls = [tool_acc[i] for i in sorted(tool_acc)]
        for i, tc in enumerate(tool_calls):
            if not tc["id"]:
                tc["id"] = f"call_{uuid.uuid4().hex[:12]}"
            tc["index"] = i
        if not usage_tokens:
            usage_tokens = max(1, len(content.split())) if content else 0
        return _LlmResult(
            content=content,
            tool_calls=tool_calls,
            ttft_ms=ttft_ms if ttft_ms is not None else (time.perf_counter() - start) * 1000,
            output_tokens=usage_tokens,
        )
