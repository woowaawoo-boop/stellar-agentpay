"""Opt-in integration test: re-verify the committed testnet evidence.

Skipped unless AGENTPAY_RUN_TESTNET=1. It does not send any transaction; it
only checks that every tx hash recorded in evidence/testnet_run.json still
reads back as SUCCESS from Soroban RPC and Horizon on Stellar Testnet, and that
the contract's on-chain state matches the recorded final scenario.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentpay.chain import AgentPayChain
from agentpay.config import Settings, repo_root

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENTPAY_RUN_TESTNET") != "1",
    reason="set AGENTPAY_RUN_TESTNET=1 to verify the live Stellar Testnet evidence",
)

EVIDENCE = repo_root() / "evidence" / "testnet_run.json"


@pytest.fixture(scope="module")
def evidence():
    if not EVIDENCE.exists():
        pytest.skip("evidence/testnet_run.json not found — run `agentpay demo` first")
    return json.loads(EVIDENCE.read_text())


@pytest.fixture(scope="module")
def chain(evidence):
    settings = Settings(contract_id=evidence["contract_id"])
    return AgentPayChain(settings)


def test_every_recorded_tx_is_successful(evidence, chain):
    hashes = []
    dep = evidence.get("deployment", {})
    for key in ("upload_tx", "create_tx"):
        if dep.get(key):
            hashes.append(dep[key])
    for job in evidence["jobs"]:
        hashes.extend(step["tx_hash"] for step in job["steps"])

    for tx_hash in dict.fromkeys(hashes):
        v = chain.get_transaction(tx_hash)
        assert v["rpc_status"] == "SUCCESS", tx_hash
        assert v["horizon_successful"] is True, tx_hash


def test_contract_state_matches_evidence(evidence, chain):
    stats = chain.get_stats()
    assert stats["total_jobs"] == evidence["final_stats"]["total_jobs"]
    assert stats["completed"] == evidence["final_stats"]["completed"]
    assert stats["refunded"] == evidence["final_stats"]["refunded"]
    assert stats["disputed"] == evidence["final_stats"]["disputed"]
    assert chain.get_arbiter() == evidence["arbiter"]

    for job in evidence["jobs"]:
        onchain = chain.get_job(job["job_id"])
        assert onchain["status"] == job["final_status"], job["job_id"]
        assert onchain["spec_hash"] == job["spec_hash"]
        assert onchain["proof_hash"] == job["proof_hash"]


def test_events_exist_for_each_job(evidence, chain):
    events = chain.get_events(limit=100)
    assert events, "expected contract events"
    job_ids = {e["job_id"] for e in events}
    for job in evidence["jobs"]:
        assert job["job_id"] in job_ids
