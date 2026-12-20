import json

import pytest

from agentpay.service import AgentPayService, ServiceError
from fakes import FakeChain, TOKEN


@pytest.fixture
def chain(identities):
    return FakeChain(arbiter=identities["arbiter"].public_key)


@pytest.fixture
def service(settings, chain):
    return AgentPayService(settings, chain)


def test_create_job_locks_funds_and_stores_offchain_spec(service, chain, settings, identities):
    result = service.create_job("Translate 10 sentences", "1.25", deadline_minutes=15, review_seconds=30)

    assert result.action == "created"
    assert result.job_id == 1
    assert result.job["status"] == "Open"
    assert result.receipt.function == "create_job"

    call = chain.calls[0]
    assert call[0] == "create_job"
    assert call[2] == identities["client"].public_key  # signed by the client
    assert call[3] == 12_500_000
    assert call[4] == chain.now + 15 * 60
    assert call[5] == 30

    specs = json.loads(settings.specs_path.read_text())
    assert specs["1"]["spec"] == "Translate 10 sentences"
    ledger = json.loads(settings.ledger_path.read_text())
    assert ledger[-1]["job_id"] == 1
    assert ledger[-1]["action"] == "created"
    assert ledger[-1]["tx_hash"] == result.receipt.tx_hash


@pytest.mark.parametrize(
    "kwargs,fragment",
    [
        ({"spec": "   "}, "Describe the task"),
        ({"spec": "x", "amount_xlm": "0"}, "greater than zero"),
        ({"spec": "x", "amount_xlm": "abc"}, "invalid XLM amount"),
        ({"spec": "x", "deadline_minutes": 0}, "Deadline"),
        ({"spec": "x", "review_seconds": 0}, "Review window"),
    ],
)
def test_create_job_validates_inputs(service, kwargs, fragment):
    payload = {"spec": "task", "amount_xlm": "1", "deadline_minutes": 10, "review_seconds": 30}
    payload.update(kwargs)
    with pytest.raises(ServiceError) as exc:
        service.create_job(**payload)
    assert fragment.lower() in str(exc.value).lower()
    assert not service.chain.calls


def test_full_paths_and_state_flags(service, chain):
    # job 1: approve
    j1 = service.create_job("job one", "1", 10, 60).job_id
    service.deliver(j1, "deliverable one")
    service.approve(j1)
    # job 2: delivered, waiting in review window
    j2 = service.create_job("job two", "2", 10, 60).job_id
    service.deliver(j2, "deliverable two")
    # job 3: open and still before deadline
    j3 = service.create_job("job three", "3", 10, 60).job_id
    # job 4: open and expired
    j4 = service.create_job("job four", "4", 1, 60).job_id

    chain.now += 61  # j2 review window (60s) elapses, j4 deadline (60s) passes
    state = service.state()

    by_id = {job["id"]: job for job in state["jobs"]}
    assert by_id[j1]["status"] == "Completed"
    assert by_id[j2]["status"] == "Delivered"
    assert by_id[j2]["can"]["claim"] is True
    assert by_id[j2]["can"]["approve"] is True
    assert by_id[j2]["can"]["dispute"] is False
    assert by_id[j3]["status"] == "Open"
    assert by_id[j3]["can"]["deliver"] is True  # deadline still ahead (10 min)
    assert by_id[j3]["can"]["refund"] is False
    assert by_id[j4]["can"]["refund"] is True  # j4 had a 1 minute deadline
    assert by_id[j1]["spec"] == "job one"
    assert by_id[j1]["spec_matches"] is True
    assert state["stats"]["completed"] == 1
    assert state["stats"]["total_jobs"] == 4
    assert len(state["events"]) == 7  # created x4 + delivered x2 + paid x1
    assert state["locked_xlm"] == "9"


def test_claim_after_review_enforces_window(service, chain):
    job = service.create_job("job", "1", 10, 30).job_id
    service.deliver(job, "proof")

    with pytest.raises(ServiceError) as exc:
        service.claim(job)
    assert exc.value.code == 11
    assert exc.value.name == "ReviewWindowActive"

    chain.now += 30
    result = service.claim(job)
    assert result.action == "auto_paid"
    assert result.job["status"] == "Completed"


def test_refund_requires_expired_deadline(service, chain):
    job = service.create_job("job", "1", 1, 30).job_id
    with pytest.raises(ServiceError) as exc:
        service.refund(job)
    assert exc.value.name == "DeadlineNotPassed"

    chain.now += 61
    result = service.refund(job)
    assert result.action == "refunded"
    assert result.job["status"] == "Refunded"


def test_dispute_and_resolution_paths(service, chain, identities):
    # resolved for the agent
    j1 = service.create_job("job a", "1", 10, 300).job_id
    service.deliver(j1, "proof a")
    service.dispute(j1, "palette is wrong")
    assert chain.get_job(j1)["status"] == "Disputed"
    res1 = service.resolve(j1, release_to_agent=True)
    assert res1.action == "resolved:agent"
    assert res1.job["status"] == "Completed"
    assert chain.calls[-1][2] == identities["arbiter"].public_key

    # resolved for the client
    j2 = service.create_job("job b", "1", 10, 300).job_id
    service.deliver(j2, "proof b")
    service.dispute(j2, "incomplete")
    res2 = service.resolve(j2, release_to_agent=False)
    assert res2.job["status"] == "Refunded"
    stats = chain.get_stats()
    assert stats["completed"] == 1
    assert stats["refunded"] == 1
    assert stats["disputed"] == 2


def test_dispute_blocked_after_review_window(service, chain):
    job = service.create_job("job", "1", 10, 10).job_id
    service.deliver(job, "proof")
    chain.now += 10
    with pytest.raises(ServiceError) as exc:
        service.dispute(job, "late")
    assert exc.value.name == "ReviewWindowClosed"


def test_approve_before_delivery_maps_contract_error(service):
    job = service.create_job("job", "1", 10, 60).job_id
    with pytest.raises(ServiceError) as exc:
        service.approve(job)
    assert exc.value.code == 8
    assert exc.value.name == "InvalidState"


def test_state_without_keys_still_works(settings, chain):
    settings.state_dir = settings.state_dir / "no-keys-here"
    svc = AgentPayService(settings, chain)  # settings.keys_path does not exist
    state = svc.state()
    assert state["accounts"] == {}
    assert state["contract_id"] == settings.contract_id
    assert state["arbiter"] == chain.arbiter_public


def test_service_requires_deployment(settings, chain):
    settings.contract_id = ""
    svc = AgentPayService(settings, chain)
    with pytest.raises(ServiceError):
        svc.create_job("x", "1", 1, 1)
