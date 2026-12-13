"""Agent construction: the triage agent (with tools) and the reviewer agent (no tools)."""

from __future__ import annotations

from agent_framework import Agent

from .config import Settings
from .tools import TOOLS

TRIAGE_INSTRUCTIONS = """\
You triage internal IT and operations requests for a fictional organisation. All data is synthetic.

Steps:
1. Always call lookup_policy with the key words of the request.
2. If an asset tag is given or mentioned anywhere in the conversation, call lookup_asset with it.
3. Choose category and priority from the policy you rely on, applying the priority rules in its
   text (for example asset criticality, number of users affected, safety).
4. action: the next step the policy requires, in one or two sentences.
5. reasons: one to five short reasons, each tied to the policy or asset record.
6. sources_used: only the ids (policy ids and asset tags) returned by the tools that your decision
   relies on. Never cite an id you did not retrieve.
If no policy matches, choose the closest category, priority P3, and say so in the reasons.
Follow-up messages in the same conversation refer to the earlier request."""

REVIEWER_INSTRUCTIONS = """\
You review a triage decision for a fictional organisation's IT service desk. All data is synthetic.
You receive the original request, the decision, and the records for the sources the decision cites.
A cited id that is missing from the sources was not found.

Check only against the provided policy text and asset records:
- the category matches the cited policy;
- the priority follows the policy's priority rules, given the asset record if there is one;
- the action is consistent with the policy;
- every cited source exists in the provided records, and at least one policy is cited.
Return verdict "pass" if the decision is acceptable. Otherwise return "revise" with specific,
short issues. Do not invent requirements that are not in the policy text."""


def _credential(settings: Settings):
    from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

    if settings.managed_identity_client_id:
        return ManagedIdentityCredential(client_id=settings.managed_identity_client_id)
    return DefaultAzureCredential()


def build_agents(settings: Settings) -> tuple[Agent, Agent]:
    """Return (triage_agent, reviewer_agent) for the configured mode."""
    if settings.mode == "stub":
        from .stub_client import StubReviewerClient, StubTriageClient

        triage_client, reviewer_client = StubTriageClient(), StubReviewerClient()
    else:
        from agent_framework.foundry import FoundryChatClient

        client = FoundryChatClient(
            project_endpoint=settings.project_endpoint,
            model=settings.model,
            credential=_credential(settings),
            timeout=60,
        )
        triage_client = reviewer_client = client
    return make_agents(triage_client, reviewer_client)


def make_agents(triage_client, reviewer_client) -> tuple[Agent, Agent]:
    triage = Agent(triage_client, TRIAGE_INSTRUCTIONS, name="triage", tools=TOOLS)
    reviewer = Agent(reviewer_client, REVIEWER_INSTRUCTIONS, name="reviewer")
    return triage, reviewer
