import pytest

from agentpay.service import AgentPayService
from agentpay.web import create_app
from fakes import FakeChain


@pytest.fixture
def chain(identities):
    return FakeChain(arbiter=identities["arbiter"].public_key)


@pytest.fixture
def client(settings, chain):
    service = AgentPayService(settings, chain)
    app = create_app(settings, service)
    app.testing = True
    return app.test_client()


def test_index_and_health(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b"AgentPay" in res.data

    health = client.get("/api/health").get_json()
    assert health["ok"] is True
    assert health["service"] == "agentpay"


def test_state_endpoint_empty(client):
    data = client.get("/api/state").get_json()
    assert data["ok"] is True
    assert data["jobs"] == []
    assert data["stats"]["total_jobs"] == 0
    assert data["network"] == "testnet"
    assert data["token"]["symbol"] == "XLM"
    assert set(data["accounts"]) == {"client", "agent", "arbiter"}


def test_full_flow_through_api(client, chain):
    res = client.post(
        "/api/jobs",
        json={"spec": "Write 3 haiku about Stellar", "amount_xlm": "0.5", "deadline_minutes": 10, "review_seconds": 30},
    )
    assert res.status_code == 200
    created = res.get_json()
    assert created["ok"] is True
    assert created["job_id"] == 1
    assert created["tx"]["tx_hash"]
    assert created["tx"]["explorer_url"].startswith("https://stellar.expert/explorer/testnet/tx/")
    assert created["job"]["status"] == "Open"

    # cannot approve before delivery
    bad = client.post("/api/jobs/1/approve", json={})
    assert bad.status_code == 400
    assert bad.get_json()["error"]["name"] == "InvalidState"

    delivered = client.post("/api/jobs/1/deliver", json={"note": "three haiku delivered"}).get_json()
    assert delivered["ok"] is True
    assert delivered["job"]["status"] == "Delivered"

    approved = client.post("/api/jobs/1/approve", json={}).get_json()
    assert approved["ok"] is True
    assert approved["job"]["status"] == "Completed"
    assert approved["tx"]["function"] == "approve"

    state = client.get("/api/state").get_json()
    assert state["stats"]["completed"] == 1
    assert state["jobs"][0]["spec"] == "Write 3 haiku about Stellar"
    assert state["jobs"][0]["txs"][0]["action"] == "paid"
    assert state["events"][0]["action"] == "paid"


def test_dispute_and_resolve_through_api(client, chain):
    job = client.post(
        "/api/jobs",
        json={"spec": "task", "amount_xlm": "1", "deadline_minutes": 10, "review_seconds": 300},
    ).get_json()["job_id"]
    client.post(f"/api/jobs/{job}/deliver", json={"note": "proof"})
    client.post(f"/api/jobs/{job}/dispute", json={"reason": "off-brand"})
    res = client.post(f"/api/jobs/{job}/resolve", json={"release_to_agent": False})
    assert res.status_code == 200
    assert res.get_json()["job"]["status"] == "Refunded"


def test_resolve_requires_flag(client, chain):
    res = client.post("/api/jobs/1/resolve", json={})
    assert res.status_code == 400
    assert "release_to_agent" in res.get_json()["error"]["message"]


def test_create_job_validation_error_is_json(client):
    res = client.post("/api/jobs", json={"spec": "", "amount_xlm": "1", "deadline_minutes": 10, "review_seconds": 30})
    assert res.status_code == 400
    data = res.get_json()
    assert data["ok"] is False
    assert "Describe the task" in data["error"]["message"]


def test_claim_and_refund_endpoints(client, chain):
    job = client.post(
        "/api/jobs",
        json={"spec": "task", "amount_xlm": "1", "deadline_minutes": 1, "review_seconds": 10},
    ).get_json()["job_id"]
    client.post(f"/api/jobs/{job}/deliver", json={"note": "proof"})

    early = client.post(f"/api/jobs/{job}/claim", json={})
    assert early.status_code == 400
    assert early.get_json()["error"]["name"] == "ReviewWindowActive"

    chain.now += 10
    claimed = client.post(f"/api/jobs/{job}/claim", json={})
    assert claimed.status_code == 200
    assert claimed.get_json()["job"]["status"] == "Completed"

    job2 = client.post(
        "/api/jobs",
        json={"spec": "expiring", "amount_xlm": "1", "deadline_minutes": 1, "review_seconds": 10},
    ).get_json()["job_id"]
    chain.now += 61
    refunded = client.post(f"/api/jobs/{job2}/refund", json={})
    assert refunded.status_code == 200
    assert refunded.get_json()["job"]["status"] == "Refunded"
