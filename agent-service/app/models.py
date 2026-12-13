"""Pydantic models: the agents' structured outputs and the HTTP API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

Category = Literal["access", "hardware", "software", "network", "security", "facilities"]
Priority = Literal["P1", "P2", "P3", "P4"]


class TriageDecision(BaseModel):
    """Structured output of the triage agent.

    Constraints that JSON-schema strict mode cannot express are enforced by validators,
    so a malformed model answer is rejected rather than passed on.
    """

    category: Category
    priority: Priority
    action: str = Field(description="The next step the policy requires.")
    reasons: list[str] = Field(description="One to five short reasons.")
    sources_used: list[str] = Field(description="Ids of policies and assets returned by the tools.")

    @field_validator("action")
    @classmethod
    def _action_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("action must not be blank")
        return value.strip()

    @field_validator("reasons")
    @classmethod
    def _one_to_five_reasons(cls, value: list[str]) -> list[str]:
        cleaned = [r.strip() for r in value if r.strip()]
        if not 1 <= len(cleaned) <= 5:
            raise ValueError("reasons must contain between 1 and 5 non-empty items")
        return cleaned

    @field_validator("sources_used")
    @classmethod
    def _dedupe_sources(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(s.strip().upper() for s in value if s.strip()))


class Review(BaseModel):
    """Structured output of the reviewer agent."""

    verdict: Literal["pass", "revise"]
    issues: list[str] = Field(description="Specific problems found; empty when the verdict is pass.")


# ---------------------------------------------------------------------------
# HTTP API
# ---------------------------------------------------------------------------

ASSET_TAG_PATTERN = r"^[A-Za-z]{2,4}-\d{4}$"


class TriageRequest(BaseModel):
    text: str = Field(min_length=3, max_length=2000, description="The IT or operations request.")
    requester_id: str | None = Field(default=None, max_length=64)
    asset_tag: str | None = Field(default=None, pattern=ASSET_TAG_PATTERN)


class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    agent_runs: int = 0


class ReviewResult(BaseModel):
    verdict: Literal["pass", "revise"]
    issues: list[str]
    revisions: int
    status: Literal["passed", "passed_after_revision", "rejected_after_revision"]


class TriageResponse(BaseModel):
    session_id: str
    decision: TriageDecision
    review: ReviewResult
    retrieved_sources: list[str] = Field(description="Ids the tools actually returned during this request.")
    usage: Usage
    latency_ms: float
    model: str


class Health(BaseModel):
    status: Literal["ok"]
    version: str
    mode: str
