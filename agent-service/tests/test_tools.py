import json

from app.tools import assets, lookup_asset, lookup_policy, policies, search_policies, start_source_log


def test_policy_data_is_well_formed():
    ids = [p["id"] for p in policies()]
    assert len(ids) == len(set(ids)) >= 10
    for p in policies():
        assert p["category"] in {"access", "hardware", "software", "network", "security", "facilities"}
        assert p["default_priority"] in {"P1", "P2", "P3", "P4"}
        assert p["keywords"] and p["text"] and p["action"]


def test_asset_data_is_well_formed():
    assert len(assets()) >= 15
    assert all(a["criticality"] in {"low", "medium", "high"} for a in assets().values())


def test_search_ranks_the_most_specific_policy_first():
    assert search_policies("my vpn keeps dropping")[0]["id"] == "POL-NET-01"
    assert search_policies("I clicked a phishing link")[0]["id"] == "POL-SEC-01"


def test_search_returns_at_most_three():
    assert len(search_policies("password reset locked out login error crash broken screen vpn")) <= 3


def test_lookup_policy_with_no_match_returns_empty_list():
    out = json.loads(lookup_policy("zzz qqq"))
    assert out["matches"] == []


def test_lookup_asset_is_case_insensitive():
    assert json.loads(lookup_asset("lt-0042"))["tag"] == "LT-0042"


def test_lookup_unknown_asset_returns_error_and_is_not_logged():
    log = start_source_log()
    assert "error" in json.loads(lookup_asset("XX-9999"))
    assert log == []


def test_source_log_records_each_retrieved_id_once():
    log = start_source_log()
    lookup_policy("vpn")
    lookup_policy("vpn")
    lookup_asset("LT-0042")
    assert log == ["POL-NET-01", "LT-0042"]


def test_tools_work_without_a_source_log():
    from app.tools import _source_log

    token = _source_log.set(None)
    try:
        assert json.loads(lookup_policy("vpn"))["matches"]
    finally:
        _source_log.reset(token)
