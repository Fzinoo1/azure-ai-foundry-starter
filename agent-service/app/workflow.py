"""Two-agent workflow: triage, then review, with at most one send-back.

TriageTask ─▶ triage ─▶ reviewer ──pass, or second review──▶ finalise ─▶ output
                ▲          │
                └─revise───┘  (only while revisions == 0)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from agent_framework import Agent, AgentSession, Executor, WorkflowBuilder, WorkflowContext, add_usage_details, handler
from pydantic import ValidationError

from .models import Review, ReviewResult, TriageDecision, Usage
from .stub_client import REVISION_PREFIX
from .tools import assets, policy_by_id, start_source_log

MAX_REVISIONS = 1


class AgentOutputError(RuntimeError):
    """The model returned output that does not satisfy the schema."""


@dataclass
class TriageTask:
    prompt: str
    revisions: int = 0


@dataclass
class Draft:
    task: TriageTask
    request: str
    decision: TriageDecision


@dataclass
class Reviewed:
    task: TriageTask
    request: str
    decision: TriageDecision
    review: Review


@dataclass
class UsageTally:
    details: dict[str, Any] | None = None
    agent_runs: int = 0

    def add(self, usage: dict[str, Any] | None) -> None:
        self.agent_runs += 1
        if usage:
            self.details = add_usage_details(self.details, usage)  # type: ignore[arg-type]

    def to_model(self) -> Usage:
        d = self.details or {}
        i, o = int(d.get("input_token_count") or 0), int(d.get("output_token_count") or 0)
        return Usage(input_tokens=i, output_tokens=o, total_tokens=i + o, agent_runs=self.agent_runs)


@dataclass
class WorkflowResult:
    decision: TriageDecision
    review: ReviewResult
    usage: Usage
    retrieved_sources: list[str] = field(default_factory=list)


async def _structured(agent: Agent, prompt: str, schema: type, tally: UsageTally, session: AgentSession | None = None):
    response = await agent.run(prompt, session=session, options={"response_format": schema})
    tally.add(response.usage_details)
    try:
        value = response.value
    except ValidationError as exc:
        raise AgentOutputError(f"{agent.name} output failed validation: {exc.errors()[:3]}") from exc
    if value is None:
        raise AgentOutputError(f"{agent.name} returned no structured output")
    return value


def cited_records(source_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Records for the cited ids that exist. The reviewer sees only these."""
    out: dict[str, dict[str, Any]] = {}
    for sid in source_ids:
        policy = policy_by_id(sid)
        if policy:
            out[sid] = {k: policy[k] for k in ("id", "title", "category", "default_priority", "action", "text")}
        elif sid in assets():
            out[sid] = assets()[sid]
    return out


def revision_prompt(issues: list[str]) -> str:
    lines = "\n".join(f"- {i}" for i in issues) or "- (no detail given)"
    return (
        f"{REVISION_PREFIX}: the reviewer asked for a revision of your last decision.\n"
        f"Issues:\n{lines}\nCall the tools again if you need to, and return a corrected decision."
    )


class TriageExecutor(Executor):
    def __init__(self, agent: Agent, session: AgentSession, tally: UsageTally, request: str) -> None:
        super().__init__(id="triage")
        self._agent, self._session, self._tally, self._request = agent, session, tally, request

    async def _run(self, task: TriageTask, ctx: WorkflowContext[Draft]) -> None:
        decision = await _structured(self._agent, task.prompt, TriageDecision, self._tally, self._session)
        await ctx.send_message(Draft(task=task, request=self._request, decision=decision))

    @handler
    async def on_task(self, task: TriageTask, ctx: WorkflowContext[Draft]) -> None:
        await self._run(task, ctx)

    @handler
    async def on_send_back(self, reviewed: Reviewed, ctx: WorkflowContext[Draft]) -> None:
        task = TriageTask(prompt=revision_prompt(reviewed.review.issues), revisions=reviewed.task.revisions + 1)
        await self._run(task, ctx)


class ReviewerExecutor(Executor):
    def __init__(self, agent: Agent, tally: UsageTally) -> None:
        super().__init__(id="reviewer")
        self._agent, self._tally = agent, tally

    @handler
    async def on_draft(self, draft: Draft, ctx: WorkflowContext[Reviewed]) -> None:
        payload = {
            "request": draft.request,
            "decision": draft.decision.model_dump(),
            "sources": cited_records(draft.decision.sources_used),
        }
        prompt = "Review this triage decision.\n```json\n" + json.dumps(payload, indent=2) + "\n```"
        review = await _structured(self._agent, prompt, Review, self._tally)
        await ctx.send_message(Reviewed(task=draft.task, request=draft.request, decision=draft.decision, review=review))


class FinaliseExecutor(Executor):
    def __init__(self) -> None:
        super().__init__(id="finalise")

    @handler
    async def on_reviewed(self, reviewed: Reviewed, ctx: WorkflowContext[None, Reviewed]) -> None:
        await ctx.yield_output(reviewed)


def send_back(message: Any) -> bool:
    return isinstance(message, Reviewed) and message.review.verdict == "revise" and message.task.revisions < MAX_REVISIONS


def finish(message: Any) -> bool:
    return isinstance(message, Reviewed) and not send_back(message)


def review_status(reviewed: Reviewed) -> ReviewResult:
    revisions = reviewed.task.revisions
    if reviewed.review.verdict == "pass":
        status = "passed" if revisions == 0 else "passed_after_revision"
    else:
        status = "rejected_after_revision"
    return ReviewResult(verdict=reviewed.review.verdict, issues=reviewed.review.issues, revisions=revisions, status=status)


def format_request(text: str, asset_tag: str | None = None, requester_id: str | None = None) -> str:
    lines = [f"Request: {text}"]
    if asset_tag:
        lines.append(f"Asset tag: {asset_tag.upper()}")
    if requester_id:
        lines.append(f"Requester: {requester_id}")
    return "\n".join(lines)


async def run_triage(triage: Agent, reviewer: Agent, session: AgentSession, prompt: str) -> WorkflowResult:
    """Run the workflow once for one user message (a new request or a follow-up)."""
    sources = start_source_log()
    tally = UsageTally()
    t, r, f = TriageExecutor(triage, session, tally, prompt), ReviewerExecutor(reviewer, tally), FinaliseExecutor()
    workflow = (
        WorkflowBuilder(start_executor=t)
        .add_edge(t, r)
        .add_edge(r, t, condition=send_back)
        .add_edge(r, f, condition=finish)
        .build()
    )
    try:
        result = await workflow.run(TriageTask(prompt=prompt))
    except AgentOutputError:
        raise
    except Exception as exc:  # the runner may wrap executor errors
        cause = exc.__cause__ or exc
        if isinstance(cause, AgentOutputError):
            raise cause from exc
        raise
    outputs = result.get_outputs()
    if not outputs:
        failure = next((e for e in result if getattr(e, "type", None) in ("failed", "executor_failed", "error")), None)
        detail = getattr(failure, "data", None) or getattr(failure, "details", None)
        raise AgentOutputError(f"workflow produced no output: {detail}")
    reviewed: Reviewed = outputs[-1]
    return WorkflowResult(reviewed.decision, review_status(reviewed), tally.to_model(), list(sources))
