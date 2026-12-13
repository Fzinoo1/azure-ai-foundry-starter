import pytest

from app.workflow import AgentOutputError, format_request, run_triage

from .conftest import PASS, REVISE, decision, scripted_agents


async def test_stub_workflow_passes_first_time(stub_agents):
    triage, reviewer, *_ = stub_agents
    result = await run_triage(triage, reviewer, triage.create_session(), format_request("My laptop won't turn on", "LT-0042"))
    assert (result.decision.category, result.decision.priority) == ("hardware", "P2")
    assert result.review.status == "passed" and result.review.revisions == 0
    assert result.retrieved_sources == ["POL-HW-01", "LT-0042"]
    assert result.usage.agent_runs == 2


async def test_revise_then_pass_sends_back_once():
    triage, reviewer, tc, rc = scripted_agents([decision(priority="P3"), decision(priority="P2")], [REVISE, PASS])
    result = await run_triage(triage, reviewer, triage.create_session(), "Request: laptop dead")
    assert result.decision.priority == "P2"
    assert result.review.status == "passed_after_revision" and result.review.revisions == 1
    assert len(tc.calls) == 2 and len(rc.calls) == 2
    assert "REVIEWER FEEDBACK" in tc.calls[1][-1].text and "criticality" in tc.calls[1][-1].text


async def test_second_rejection_stops_the_loop():
    triage, reviewer, tc, rc = scripted_agents([decision(), decision()], [REVISE, REVISE])
    result = await run_triage(triage, reviewer, triage.create_session(), "Request: laptop dead")
    assert result.review.status == "rejected_after_revision"
    assert result.review.verdict == "revise"
    assert len(tc.calls) == 2 and len(rc.calls) == 2


async def test_reviewer_sees_cited_policy_text_and_asset():
    triage, reviewer, _, rc = scripted_agents([decision(sources=("POL-HW-01", "LT-0042"))], [PASS])
    await run_triage(triage, reviewer, triage.create_session(), "Request: laptop dead")
    prompt = rc.calls[0][-1].text
    assert "Raise the priority by one level" in prompt and '"criticality": "high"' in prompt


async def test_unknown_citation_is_not_given_to_the_reviewer():
    triage, reviewer, _, rc = scripted_agents([decision(sources=("POL-HW-01", "POL-FAKE-99"))], [PASS])
    await run_triage(triage, reviewer, triage.create_session(), "Request: laptop dead")
    assert "POL-FAKE-99" not in rc.calls[0][-1].text.split('"sources"')[1]


async def test_stub_reviewer_sends_back_a_decision_without_a_policy(stub_agents):
    triage, reviewer, *_ = stub_agents
    result = await run_triage(triage, reviewer, triage.create_session(), "Request: zzz qqq")
    assert result.review.status == "rejected_after_revision"


async def test_invalid_triage_output_raises():
    triage, reviewer, *_ = scripted_agents([{**decision(), "priority": "P9"}], [PASS])
    with pytest.raises(AgentOutputError):
        await run_triage(triage, reviewer, triage.create_session(), "Request: laptop dead")


async def test_session_memory_carries_the_asset_tag_into_a_follow_up(stub_agents):
    triage, reviewer, tc, _ = stub_agents
    session = triage.create_session()
    await run_triage(triage, reviewer, session, format_request("Laptop screen cracked", "LT-0042"))
    follow = await run_triage(triage, reviewer, session, "Follow-up: it is also not charging")
    assert "LT-0042" in follow.retrieved_sources
    assert any("Laptop screen cracked" in (m.text or "") for m in tc.calls[-1])


async def test_separate_sessions_do_not_share_history(stub_agents):
    triage, reviewer, tc, _ = stub_agents
    await run_triage(triage, reviewer, triage.create_session(), format_request("Laptop screen cracked", "LT-0042"))
    other = await run_triage(triage, reviewer, triage.create_session(), "Request: my vpn keeps dropping")
    assert "LT-0042" not in other.retrieved_sources
