import pytest
from fastapi.testclient import TestClient

from app.agents import make_agents
from app.config import Settings
from app.main import create_app
from app.stub_client import ScriptedClient, StubReviewerClient, StubTriageClient

PASS = {"verdict": "pass", "issues": []}
REVISE = {"verdict": "revise", "issues": ["Priority ignores the asset's criticality."]}


def decision(category="hardware", priority="P3", sources=("POL-HW-01",)):
    return {
        "category": category,
        "priority": priority,
        "action": "Repair under warranty.",
        "reasons": ["Hardware fault."],
        "sources_used": list(sources),
    }


@pytest.fixture
def stub_agents():
    triage_client, reviewer_client = StubTriageClient(), StubReviewerClient()
    triage, reviewer = make_agents(triage_client, reviewer_client)
    return triage, reviewer, triage_client, reviewer_client


def scripted_agents(triage_replies, reviewer_replies):
    triage_client, reviewer_client = ScriptedClient(triage_replies), ScriptedClient(reviewer_replies)
    triage, reviewer = make_agents(triage_client, reviewer_client)
    return triage, reviewer, triage_client, reviewer_client


@pytest.fixture
def make_client():
    def _make(rate_limit=0, agents=None):
        settings = Settings(mode="stub", rate_limit_per_minute=rate_limit)
        return TestClient(create_app(settings, agents=agents))

    return _make


@pytest.fixture
def client(make_client):
    return make_client()
