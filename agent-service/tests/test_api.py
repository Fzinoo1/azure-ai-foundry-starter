from .conftest import PASS, decision, scripted_agents


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_triage_returns_typed_response(client):
    r = client.post("/triage", json={"text": "My VPN keeps dropping when I work from home"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"session_id", "decision", "review", "retrieved_sources", "usage", "latency_ms", "model"}
    assert body["decision"]["category"] == "network"
    assert body["retrieved_sources"][0] == "POL-NET-01"
    assert body["model"] == "stub"


def test_follow_up_uses_the_same_session(client):
    first = client.post("/triage", json={"text": "Laptop screen cracked", "asset_tag": "LT-0042"}).json()
    r = client.post(f"/sessions/{first['session_id']}/messages", json={"text": "It also will not charge"})
    assert r.status_code == 200
    assert r.json()["session_id"] == first["session_id"]
    assert "LT-0042" in r.json()["retrieved_sources"]


def test_unknown_session_is_404(client):
    r = client.post("/sessions/does-not-exist/messages", json={"text": "hello"})
    assert r.status_code == 404


def test_validation_errors_are_422(client):
    assert client.post("/triage", json={"text": "x" * 2001}).status_code == 422
    assert client.post("/triage", json={"text": "broken", "asset_tag": "bad tag"}).status_code == 422
    assert client.post("/triage", json={}).status_code == 422


def test_rate_limit_returns_429_with_retry_after(make_client):
    c = make_client(rate_limit=2)
    for _ in range(2):
        assert c.post("/triage", json={"text": "vpn dropping"}).status_code == 200
    r = c.post("/triage", json={"text": "vpn dropping"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


def test_rate_limit_keys_on_last_forwarded_address(make_client):
    c = make_client(rate_limit=1)
    assert c.post("/triage", json={"text": "vpn"}, headers={"x-forwarded-for": "1.1.1.1, 10.0.0.1"}).status_code == 200
    # A spoofed first entry does not get a fresh allowance: the last entry is what ingress saw.
    assert c.post("/triage", json={"text": "vpn"}, headers={"x-forwarded-for": "9.9.9.9, 10.0.0.1"}).status_code == 429
    assert c.post("/triage", json={"text": "vpn"}, headers={"x-forwarded-for": "10.0.0.2"}).status_code == 200


def test_invalid_model_output_is_502(make_client):
    triage, reviewer, *_ = scripted_agents([{**decision(), "category": "plumbing"}], [PASS])
    c = make_client(agents=(triage, reviewer))
    assert c.post("/triage", json={"text": "laptop dead"}).status_code == 502
