"""Evaluate the triage service on eval/cases.jsonl.

    python -m eval.run_eval --mode offline                 # in-process, stub clients, no Azure
    python -m eval.run_eval --mode live --url https://...  # against a running service

Reports task success (category and priority both correct), grounding (cited sources that the
tools actually retrieved), p50/p95 latency and tokens with an estimated cost per case.
Offline numbers measure the plumbing with rule-based stubs, not a model.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).parent
CASES = EVAL_DIR / "cases.jsonl"
RESULTS = EVAL_DIR / "results"

# Assumed price for gpt-4.1-mini, Global Standard, in US$ per 1M tokens. This is an input to the
# estimate, not a measurement: check the current rate on
# https://azure.microsoft.com/pricing/details/cognitive-services/openai-service/
PRICE_PER_M = {"input": 0.40, "output": 1.60}


def load_cases(path: Path = CASES) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    return input_tokens / 1e6 * PRICE_PER_M["input"] + output_tokens / 1e6 * PRICE_PER_M["output"]


def grounding(cited: list[str], retrieved: list[str]) -> tuple[float, list[str]]:
    """Share of cited sources that were retrieved, and the ones that were not. No citations scores 0."""
    if not cited:
        return 0.0, []
    missing = [c for c in cited if c not in retrieved]
    return (len(cited) - len(missing)) / len(cited), missing


def score_case(case: dict[str, Any], body: dict[str, Any] | None, round_trip_ms: float, error: str | None) -> dict[str, Any]:
    row: dict[str, Any] = {"id": case["id"], "round_trip_ms": round(round_trip_ms, 1), "error": error}
    if body is None:
        return {**row, "success": False, "category_ok": False, "priority_ok": False, "grounding": 0.0}
    d = body["decision"]
    g, missing = grounding(d["sources_used"], body["retrieved_sources"])
    usage = body["usage"]
    return {
        **row,
        "expected": [case["expected_category"], case["expected_priority"]],
        "got": [d["category"], d["priority"]],
        "category_ok": d["category"] == case["expected_category"],
        "priority_ok": d["priority"] == case["expected_priority"],
        "success": d["category"] == case["expected_category"] and d["priority"] == case["expected_priority"],
        "sources_used": d["sources_used"],
        "retrieved_sources": body["retrieved_sources"],
        "grounding": g,
        "ungrounded": missing,
        "review_status": body["review"]["status"],
        "server_latency_ms": body["latency_ms"],
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
        "cost_usd": cost_usd(usage["input_tokens"], usage["output_tokens"]),
    }


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in rows if r["error"] is None]
    rt = [r["round_trip_ms"] for r in ok]
    srv = [r["server_latency_ms"] for r in ok]
    n = len(rows)
    return {
        "cases": n,
        "errors": n - len(ok),
        "task_success": sum(r["success"] for r in rows) / n if n else 0.0,
        "category_accuracy": sum(r["category_ok"] for r in rows) / n if n else 0.0,
        "priority_accuracy": sum(r["priority_ok"] for r in rows) / n if n else 0.0,
        "grounding_mean": statistics.fmean(r["grounding"] for r in rows) if n else 0.0,
        "fully_grounded_cases": sum(1 for r in ok if r["grounding"] == 1.0),
        "sent_back_by_reviewer": sum(1 for r in ok if r["review_status"] != "passed"),
        "round_trip_ms_p50": percentile(rt, 50),
        "round_trip_ms_p95": percentile(rt, 95),
        "server_latency_ms_p50": percentile(srv, 50),
        "server_latency_ms_p95": percentile(srv, 95),
        "input_tokens_total": sum(r.get("input_tokens", 0) for r in ok),
        "output_tokens_total": sum(r.get("output_tokens", 0) for r in ok),
        "tokens_per_case_mean": statistics.fmean(r["input_tokens"] + r["output_tokens"] for r in ok) if ok else 0.0,
        "cost_usd_total_estimate": sum(r.get("cost_usd", 0.0) for r in ok),
        "cost_usd_per_case_estimate": statistics.fmean(r["cost_usd"] for r in ok) if ok else 0.0,
    }


def _offline_poster():
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    client = TestClient(create_app(Settings(mode="stub", rate_limit_per_minute=0)))
    return lambda payload: client.post("/triage", json=payload)


def _live_poster(url: str):
    import httpx

    client = httpx.Client(base_url=url.rstrip("/"), timeout=120)
    return lambda payload: client.post("/triage", json=payload)


def run(mode: str, url: str | None, interval: float, budget_usd: float, cases: list[dict[str, Any]]) -> dict[str, Any]:
    post = _offline_poster() if mode == "offline" else _live_poster(url or "")
    rows: list[dict[str, Any]] = []
    spent = 0.0
    stopped_early = None
    for i, case in enumerate(cases):
        if rows and mode == "live":
            per_case = spent / len(rows)
            if spent + per_case > budget_usd:
                stopped_early = (
                    f"stopped before {case['id']}: estimated spend {spent:.4f} + {per_case:.4f} would exceed {budget_usd}"
                )
                break
            time.sleep(interval)
        payload = {k: case[k] for k in ("text", "asset_tag") if case.get(k)}
        started = time.perf_counter()
        try:
            resp = post(payload)
            elapsed = (time.perf_counter() - started) * 1000
            if resp.status_code == 200:
                row = score_case(case, resp.json(), elapsed, None)
            else:
                row = score_case(case, None, elapsed, f"HTTP {resp.status_code}: {resp.text[:300]}")
        except Exception as exc:  # network errors are results too
            row = score_case(case, None, (time.perf_counter() - started) * 1000, f"{type(exc).__name__}: {exc}")
        rows.append(row)
        spent += row.get("cost_usd", 0.0)
        flag = "ok " if row["success"] else "MISS"
        detail = f"got={row.get('got')} expected={row.get('expected')} {row['error'] or ''}"
        print(f"[{i + 1:2}/{len(cases)}] {case['id']} {flag} {detail}", file=sys.stderr)
    return {
        "mode": mode,
        "url": url if mode == "live" else None,
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "price_per_million_tokens_usd_assumed": PRICE_PER_M,
        "note": "Offline mode uses rule-based stub clients and reports no tokens; it tests plumbing, not a model."
        if mode == "offline"
        else "Live run against the deployed service and the gpt-4.1-mini deployment.",
        "stopped_early": stopped_early,
        "summary": summarise(rows),
        "cases": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    parser.add_argument("--url", help="service base URL for --mode live")
    parser.add_argument("--interval", type=float, default=6.5, help="seconds between live requests (rate limit is 10/min)")
    parser.add_argument("--budget-usd", type=float, default=0.9, help="stop a live run before the estimate passes this")
    parser.add_argument("--limit", type=int, default=None, help="run only the first N cases")
    parser.add_argument("--no-save", action="store_true")
    args = parser.parse_args(argv)
    if args.mode == "live" and not args.url:
        parser.error("--url is required for --mode live")

    cases = load_cases()[: args.limit]
    report = run(args.mode, args.url, args.interval, args.budget_usd, cases)
    print(json.dumps(report["summary"], indent=2))
    if report["stopped_early"]:
        print(report["stopped_early"], file=sys.stderr)
    if not args.no_save:
        RESULTS.mkdir(exist_ok=True)
        out = RESULTS / f"{args.mode}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json"
        out.write_text(json.dumps(report, indent=2) + "\n")
        print(f"saved {out.relative_to(EVAL_DIR.parent)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
