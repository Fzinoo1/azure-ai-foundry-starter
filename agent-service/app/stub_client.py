"""Offline chat clients for tests, CI and the offline evaluation.

They run the real function-invocation loop (so the real tools execute and the source log is
filled) but replace the model with fixed rules. They test the service's plumbing, not a
model, and they report no token usage.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from agent_framework import BaseChatClient, ChatResponse, Content, FunctionInvocationLayer, Message

ASSET_TAG_RE = re.compile(r"\b([A-Za-z]{2,4}-\d{4})\b")
REVISION_PREFIX = "REVIEWER FEEDBACK"
_BUMP = {"P4": "P3", "P3": "P2", "P2": "P1", "P1": "P1"}


def _texts(messages: Sequence[Message], role: str) -> list[str]:
    return [m.text for m in messages if m.role == role and m.text]


def _current_turn(messages: Sequence[Message]) -> Sequence[Message]:
    last_user = max((i for i, m in enumerate(messages) if m.role == "user"), default=-1)
    return messages[last_user + 1 :]


def _function_results(messages: Sequence[Message]) -> list[Any]:
    out = []
    for m in messages:
        for c in m.contents:
            if c.type == "function_result":
                try:
                    out.append(json.loads(c.result) if isinstance(c.result, str) else c.result)
                except (TypeError, ValueError):
                    continue
    return out


def _reply(text: str) -> ChatResponse:
    return ChatResponse(messages=[Message(role="assistant", contents=[text])])


class _RecordingClient(FunctionInvocationLayer, BaseChatClient):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[list[Message]] = []

    def _inner_get_response(self, *, messages, stream, options, **kwargs):  # type: ignore[override]
        if stream:
            raise NotImplementedError("the stub clients do not stream")
        self.calls.append(list(messages))
        return self._respond(list(messages), options)

    async def _respond(self, messages: list[Message], options: Any) -> ChatResponse:
        raise NotImplementedError


class StubTriageClient(_RecordingClient):
    """Calls lookup_policy and lookup_asset, then decides from the top policy and the asset."""

    async def _respond(self, messages: list[Message], options: Any) -> ChatResponse:
        request_texts = [t for t in _texts(messages, "user") if not t.startswith(REVISION_PREFIX)]
        turn = _current_turn(messages)
        results = _function_results(turn)

        if not results:
            calls = [Content.from_function_call("call-policy", "lookup_policy", arguments={"query": " ".join(request_texts)})]
            tags = [t for text in request_texts for t in ASSET_TAG_RE.findall(text)]
            if tags:
                calls.append(Content.from_function_call("call-asset", "lookup_asset", arguments={"asset_tag": tags[-1]}))
            return ChatResponse(messages=[Message(role="assistant", contents=calls)])

        matches = next((r["matches"] for r in results if isinstance(r, dict) and "matches" in r), [])
        asset = next((r for r in results if isinstance(r, dict) and "tag" in r), None)
        if matches:
            top = matches[0]
            category, priority = top["category"], top["default_priority"]
            if category == "hardware" and asset and asset.get("criticality") == "high":
                priority = _BUMP[priority]
            reasons = [f"Matched policy {top['id']}: {top['title']}."]
            action, sources = top["action"], [top["id"]]
        else:
            category, priority = "software", "P3"
            reasons, action, sources = ["No policy matched; closest category chosen."], "Ask the requester for more detail.", []
        if asset:
            reasons.append(f"Asset {asset['tag']} criticality is {asset['criticality']}.")
            sources.append(asset["tag"])
        decision = {"category": category, "priority": priority, "action": action, "reasons": reasons, "sources_used": sources}
        return _reply(json.dumps(decision))


class StubReviewerClient(_RecordingClient):
    """Passes a decision whose cited sources exist and whose category matches the cited policy."""

    async def _respond(self, messages: list[Message], options: Any) -> ChatResponse:
        text = _texts(messages, "user")[-1]
        payload = json.loads(text[text.index("{") : text.rindex("}") + 1])
        decision, sources = payload["decision"], payload["sources"]
        issues = [f"Cited source {s} was not provided." for s in decision["sources_used"] if s not in sources]
        policies = [v for v in sources.values() if "category" in v]
        if not policies:
            issues.append("No policy is cited.")
        elif decision["category"] != policies[0]["category"]:
            issues.append(f"Category {decision['category']} does not match policy {policies[0]['id']}.")
        return _reply(json.dumps({"verdict": "revise" if issues else "pass", "issues": issues}))


class ScriptedClient(_RecordingClient):
    """Returns pre-written replies in order. Used by tests to force specific workflow routes."""

    def __init__(self, replies: list[str | dict]) -> None:
        super().__init__()
        self._replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]

    async def _respond(self, messages: list[Message], options: Any) -> ChatResponse:
        if not self._replies:
            raise AssertionError("ScriptedClient ran out of replies")
        return _reply(self._replies.pop(0))
