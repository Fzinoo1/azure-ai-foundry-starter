import math

from eval.run_eval import cost_usd, grounding, load_cases, percentile, run, score_case


def test_twenty_cases_with_expected_labels():
    cases = load_cases()
    assert len(cases) == 20
    assert len({c["id"] for c in cases}) == 20
    assert all(c["expected_priority"] in {"P1", "P2", "P3", "P4"} for c in cases)


def test_percentile_nearest_rank():
    values = [float(v) for v in range(1, 21)]
    assert percentile(values, 50) == 10 and percentile(values, 95) == 19
    assert math.isnan(percentile([], 50))


def test_grounding_counts_only_retrieved_citations():
    assert grounding(["A", "B"], ["A", "B", "C"]) == (1.0, [])
    assert grounding(["A", "X"], ["A"]) == (0.5, ["X"])
    assert grounding([], ["A"]) == (0.0, [])


def test_cost_estimate_uses_both_rates():
    assert cost_usd(1_000_000, 0) == 0.40 and cost_usd(0, 1_000_000) == 1.60


def test_failed_request_scores_as_failure():
    row = score_case({"id": "x", "expected_category": "access", "expected_priority": "P2"}, None, 12.0, "HTTP 500")
    assert row["success"] is False and row["grounding"] == 0.0


def test_offline_run_end_to_end():
    report = run("offline", None, 0, 1.0, load_cases()[:5])
    s = report["summary"]
    assert s["cases"] == 5 and s["errors"] == 0
    assert 0 <= s["task_success"] <= 1 and s["input_tokens_total"] == 0
