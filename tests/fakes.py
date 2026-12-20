"""In-memory fake of AgentPayChain mirroring the real contract's state machine.

Used by the unit tests so service/web logic can be exercised without a network.
The real contract's rules (error codes, timestamps, statuses) are reproduced here
and additionally verified against Stellar Testnet in tests/testnet_integration.py.
"""

from __future__ import annotations

import copy
import hashlib

from agentpay.chain import ContractInvocationError, TxReceipt
from agentpay.scvals import (
    commitment,
    parse_contract_error,
    stroops_to_xlm_str,
)

ZERO = "0" * 64
ARBITER = "G" + "R" * 55
TOKEN = "C" + "T" * 55


def _err(code: int, function: str):
    return ContractInvocationError(parse_contract_error(f"HostError: Error(Contract, #{code})"), function)


class FakeChain:
    def __init__(self, now: int = 1_800_000_000, arbiter: str | None = None):
        self.now = now
        self.arbiter_public = arbiter or ARBITER
        self.jobs: dict[int, dict] = {}
        self.events: list[dict] = []
        self.calls: list[tuple] = []
        self._next_id = 1
        self._tx_counter = 0
        self.stats = {
            "total_jobs": 0,
            "completed": 0,
            "refunded": 0,
            "disputed": 0,
            "total_volume": 0,
            "total_volume_xlm": "0",
            "total_released": 0,
            "total_released_xlm": "0",
        }
        self.explorer_base = "https://stellar.expert/explorer/testnet"
        self.contract_id = "C" + "A" * 55

    # ------------------------------------------------------------- helpers
    def _receipt(self, function: str, result=None) -> TxReceipt:
        self._tx_counter += 1
        tx_hash = hashlib.sha256(f"fake-tx-{self._tx_counter}".encode()).hexdigest()
        return TxReceipt(
            tx_hash=tx_hash,
            ledger=1000 + self._tx_counter,
            function=function,
            result=result,
            explorer_url=f"{self.explorer_base}/tx/{tx_hash}",
        )

    def _event(self, action: str, job: dict, receipt: TxReceipt) -> None:
        self.events.insert(
            0,
            {
                "contract": self.contract_id,
                "ledger": receipt.ledger,
                "ledger_close_at": "2026-12-20T00:00:00+00:00",
                "tx_hash": receipt.tx_hash,
                "event_id": f"{receipt.ledger}-00000000",
                "action": action,
                "job_id": job["id"],
                "client": job["client"],
                "agent": job["agent"],
                "token": job["token"],
                "amount": job["amount"],
                "amount_xlm": job["amount_xlm"],
                "status": job["status"],
                "proof_hash": job["proof_hash"],
                "timestamp": self.now,
            },
        )

    def _require_job(self, job_id: int) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise _err(6, "get_job")
        return job

    def _refresh_stats_xlm(self):
        self.stats["total_volume_xlm"] = stroops_to_xlm_str(self.stats["total_volume"])
        self.stats["total_released_xlm"] = stroops_to_xlm_str(self.stats["total_released"])

    # ---------------------------------------------------------------- reads
    def latest_ledger_close_time(self) -> int:
        return self.now

    def get_arbiter(self) -> str:
        return self.arbiter_public

    def job_count(self) -> int:
        return len(self.jobs)

    def list_jobs(self, start: int = 1, limit: int = 50) -> list[dict]:
        ids = sorted(self.jobs)
        selected = [copy.deepcopy(self.jobs[i]) for i in ids if i >= start][:limit]
        return selected

    def get_job(self, job_id: int) -> dict:
        return copy.deepcopy(self._require_job(job_id))

    def get_stats(self) -> dict:
        self._refresh_stats_xlm()
        return dict(self.stats)

    def get_events(self, start_ledger=None, limit: int = 50) -> list[dict]:
        return list(self.events[:limit])

    def account_xlm_balance(self, public_key: str) -> str:
        return "9999.0000000"

    def contract_locked_stroops(self) -> int:
        return sum(j["amount"] for j in self.jobs.values() if j["status"] in ("Open", "Delivered", "Disputed"))

    # --------------------------------------------------------------- writes
    def create_job(self, client, agent_public, token_contract, amount_stroops, spec, deadline, review_window):
        if amount_stroops <= 0:
            raise _err(1, "create_job")
        if deadline <= self.now:
            raise _err(2, "create_job")
        if review_window <= 0:
            raise _err(3, "create_job")
        if agent_public == client.public_key:
            raise _err(4, "create_job")
        job_id = self._next_id
        self._next_id += 1
        job = {
            "id": job_id,
            "client": client.public_key,
            "agent": agent_public,
            "token": token_contract,
            "amount": int(amount_stroops),
            "amount_xlm": stroops_to_xlm_str(amount_stroops),
            "spec_hash": commitment(spec).hex(),
            "proof_hash": ZERO,
            "dispute_hash": ZERO,
            "deadline": deadline,
            "review_window": review_window,
            "created_at": self.now,
            "delivered_at": 0,
            "status": "Open",
        }
        self.jobs[job_id] = job
        self.stats["total_jobs"] += 1
        self.stats["total_volume"] += int(amount_stroops)
        receipt = self._receipt("create_job", job_id)
        self._event("created", job, receipt)
        self.calls.append(("create_job", job_id, client.public_key, int(amount_stroops), deadline, review_window))
        return job_id, receipt

    def submit_delivery(self, agent, job_id, proof):
        job = self._require_job(job_id)
        if job["agent"] != agent.public_key:
            raise _err(7, "submit_delivery")
        if job["status"] != "Open":
            raise _err(8, "submit_delivery")
        if self.now > job["deadline"]:
            raise _err(9, "submit_delivery")
        job["proof_hash"] = commitment(proof).hex()
        job["delivered_at"] = self.now
        job["status"] = "Delivered"
        receipt = self._receipt("submit_delivery")
        self._event("delivered", job, receipt)
        self.calls.append(("submit_delivery", job_id, agent.public_key))
        return receipt

    def approve(self, client, job_id):
        job = self._require_job(job_id)
        if job["client"] != client.public_key:
            raise _err(7, "approve")
        if job["status"] != "Delivered":
            raise _err(8, "approve")
        job["status"] = "Completed"
        self.stats["completed"] += 1
        self.stats["total_released"] += job["amount"]
        receipt = self._receipt("approve")
        self._event("paid", job, receipt)
        self.calls.append(("approve", job_id, client.public_key))
        return receipt

    def claim_after_review(self, signer, job_id):
        job = self._require_job(job_id)
        if job["status"] != "Delivered":
            raise _err(8, "claim_after_review")
        if self.now < job["delivered_at"] + job["review_window"]:
            raise _err(11, "claim_after_review")
        job["status"] = "Completed"
        self.stats["completed"] += 1
        self.stats["total_released"] += job["amount"]
        receipt = self._receipt("claim_after_review")
        self._event("auto_paid", job, receipt)
        self.calls.append(("claim_after_review", job_id, signer.public_key))
        return receipt

    def dispute(self, client, job_id, reason):
        job = self._require_job(job_id)
        if job["client"] != client.public_key:
            raise _err(7, "dispute")
        if job["status"] != "Delivered":
            raise _err(8, "dispute")
        if self.now >= job["delivered_at"] + job["review_window"]:
            raise _err(12, "dispute")
        job["dispute_hash"] = commitment(reason).hex()
        job["status"] = "Disputed"
        self.stats["disputed"] += 1
        receipt = self._receipt("dispute")
        self._event("disputed", job, receipt)
        self.calls.append(("dispute", job_id, client.public_key))
        return receipt

    def resolve_dispute(self, arbiter, job_id, release_to_agent):
        job = self._require_job(job_id)
        if arbiter.public_key != self.arbiter_public:
            raise _err(13, "resolve_dispute")
        if job["status"] != "Disputed":
            raise _err(8, "resolve_dispute")
        if release_to_agent:
            job["status"] = "Completed"
            self.stats["completed"] += 1
            self.stats["total_released"] += job["amount"]
        else:
            job["status"] = "Refunded"
            self.stats["refunded"] += 1
        receipt = self._receipt("resolve_dispute")
        self._event("resolved", job, receipt)
        self.calls.append(("resolve_dispute", job_id, arbiter.public_key, release_to_agent))
        return receipt

    def refund_expired(self, signer, job_id):
        job = self._require_job(job_id)
        if job["status"] != "Open":
            raise _err(8, "refund_expired")
        if self.now <= job["deadline"]:
            raise _err(10, "refund_expired")
        job["status"] = "Refunded"
        self.stats["refunded"] += 1
        receipt = self._receipt("refund_expired")
        self._event("refunded", job, receipt)
        self.calls.append(("refund_expired", job_id, signer.public_key))
        return receipt
