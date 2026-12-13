"""FastAPI app. Run with: uvicorn app.main:create_app --factory"""

from __future__ import annotations

import time
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response

from .agents import build_agents
from .config import Settings
from .models import Health, MessageRequest, TriageRequest, TriageResponse
from .ratelimit import RateLimiter, client_ip
from .sessions import SessionEntry, SessionStore
from .telemetry import record_request, setup_telemetry, tracer
from .workflow import AgentOutputError, WorkflowResult, format_request, run_triage


def create_app(settings: Settings | None = None, agents=None) -> FastAPI:
    settings = settings or Settings.from_env()
    setup_telemetry(settings)  # before the app exists, so FastAPI requests are instrumented
    triage, reviewer = agents or build_agents(settings)
    sessions = SessionStore(settings.session_ttl_seconds, settings.session_max)
    limiter = RateLimiter(settings.rate_limit_per_minute)
    model_name = settings.model if settings.mode == "foundry" else "stub"

    app = FastAPI(
        title="Request triage agent (synthetic data)",
        version=settings.version,
        description="Portfolio project. All policies, assets and requests are synthetic.",
    )
    app.state.settings, app.state.sessions, app.state.limiter = settings, sessions, limiter
    app.state.triage, app.state.reviewer = triage, reviewer

    def rate_limited(request: Request, response: Response) -> None:
        wait = limiter.check(client_ip(request))
        if wait is not None:
            raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": str(int(wait) + 1)})

    async def run(route: str, sid: str, entry: SessionEntry, prompt: str) -> TriageResponse:
        async with entry.lock:
            started = time.perf_counter()
            with tracer.start_as_current_span(f"triage.{route}") as span:
                try:
                    result: WorkflowResult = await run_triage(triage, reviewer, entry.session, prompt)
                except AgentOutputError as exc:
                    span.set_attribute("triage.error", str(exc)[:500])
                    raise HTTPException(502, f"Agent output was not valid: {exc}") from exc
                latency_ms = round((time.perf_counter() - started) * 1000, 1)
                entry.turns += 1
                fields = {
                    "latency_ms": latency_ms,
                    "input_tokens": result.usage.input_tokens,
                    "output_tokens": result.usage.output_tokens,
                    "total_tokens": result.usage.total_tokens,
                    "agent_runs": result.usage.agent_runs,
                    "revisions": result.review.revisions,
                    "review_status": result.review.status,
                    "category": result.decision.category,
                    "priority": result.decision.priority,
                    "session_turn": entry.turns,
                }
                for k, v in fields.items():
                    span.set_attribute(f"triage.{k}", v)
        record_request(route, fields)
        return TriageResponse(
            session_id=sid,
            decision=result.decision,
            review=result.review,
            retrieved_sources=result.retrieved_sources,
            usage=result.usage,
            latency_ms=latency_ms,
            model=model_name,
        )

    @app.get("/healthz", response_model=Health)
    async def healthz() -> Health:
        return Health(status="ok", version=settings.version, mode=settings.mode)

    @app.post("/triage", response_model=TriageResponse, dependencies=[Depends(rate_limited)])
    async def triage_request(body: TriageRequest) -> TriageResponse:
        sid, entry = sessions.create(triage.create_session())
        return await run("triage", sid, entry, format_request(body.text, body.asset_tag, body.requester_id))

    @app.post("/sessions/{session_id}/messages", response_model=TriageResponse, dependencies=[Depends(rate_limited)])
    async def follow_up(session_id: Annotated[str, "session id from /triage"], body: MessageRequest) -> TriageResponse:
        entry = sessions.get(session_id)
        if entry is None:
            raise HTTPException(404, "Unknown or expired session")
        return await run("follow_up", session_id, entry, f"Follow-up: {body.text}")

    return app
