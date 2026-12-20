"""Application service layer: turns dashboard/CLI intent into contract calls.

Keeps three pieces of local (off-chain) state next to the chain:
  * `var/demo-keys.json`    — testnet-only keypairs for client/agent/arbiter
  * `var/job-specs.json`    — plain-text task specs (the chain only stores their SHA-256)
  * `var/tx-ledger.json`    — tx hashes produced by this app, grouped by job
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from stellar_sdk import Keypair

from .chain import AgentPayChain, ContractInvocationError, TxReceipt
from .config import STROOPS_PER_XLM, Settings
from .keys import Identity, load_identities
from .scvals import commitment, stroops_to_xlm_str, xlm_to_stroops


class ServiceError(Exception):
    def __init__(self, message: str, code: int | None = None, name: str | None = None, raw: str | None = None):
        self.message = message
        self.code = code
        self.name = name
        self.raw = raw
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        return {"message": self.message, "code": self.code, "name": self.name, "raw": self.raw}


def _iso(ts: int | float | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _short(text: str | None, n: int = 12) -> str:
    if not text:
        return ""
    return text if len(text) <= n else f"{text[:4]}…{text[-4:]}"


@dataclass
class ActionResult:
    action: str
    job_id: int | None
    receipt: TxReceipt
    job: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "job_id": self.job_id,
            "tx": self.receipt.to_dict(),
            "job": self.job,
        }


class AgentPayService:
    def __init__(self, settings: Settings, chain: AgentPayChain | None = None):
        self.settings = settings
        self.chain = chain or AgentPayChain(settings)
        self._identities: dict[str, Keypair] | None = None

    # ---------------------------------------------------------------- state
    @property
    def identities(self) -> dict[str, Keypair]:
        if self._identities is None:
            if not self.settings.keys_path.exists():
                raise ServiceError(
                    "Demo keys not found. Run `agentpay init` to create and fund testnet accounts."
                )
            idents: dict[str, Identity] = load_identities(self.settings.keys_path)
            self._identities = {role: ident.keypair for role, ident in idents.items()}
        return self._identities

    def _read_json(self, path: Path, default: Any) -> Any:
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text())
        except (ValueError, OSError):
            return default

    def _write_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, default=str) + "\n")
        tmp.replace(path)

    # ------------------------------------------------------------- off-chain
    def specs(self) -> dict[str, Any]:
        return self._read_json(self.settings.specs_path, {})

    def tx_ledger(self) -> list[dict[str, Any]]:
        data = self._read_json(self.settings.ledger_path, [])
        return data if isinstance(data, list) else []

    def _record_tx(self, job_id: int | None, action: str, receipt: TxReceipt) -> dict[str, Any]:
        entry = {
            "job_id": job_id,
            "action": action,
            "function": receipt.function,
            "tx_hash": receipt.tx_hash,
            "ledger": receipt.ledger,
            "explorer_url": receipt.explorer_url,
            "recorded_at": int(time.time()),
        }
        ledger = self.tx_ledger()
        ledger.append(entry)
        self._write_json(self.settings.ledger_path, ledger)
        return entry

    def _remember_spec(self, job_id: int, spec: str, extra: dict[str, Any] | None = None) -> None:
        data = self.specs()
        data[str(job_id)] = {
            "spec": spec,
            "spec_hash": commitment(spec).hex(),
            "created_at": int(time.time()),
            **(extra or {}),
        }
        self._write_json(self.settings.specs_path, data)

    def _all_jobs(self) -> list[dict[str, Any]]:
        try:
            count = self.chain.job_count()
        except Exception:
            return []
        jobs: list[dict[str, Any]] = []
        start = 1
        while start <= count:
            page = self.chain.list_jobs(start, 50)
            if not page:
                break
            jobs.extend(page)
            start = page[-1]["id"] + 1
        return jobs

    def state(self, include_events: bool = True) -> dict[str, Any]:
        stats = self.chain.get_stats()
        jobs = self._all_jobs()
        now = self.chain.latest_ledger_close_time()
        specs = self.specs()
        ledger = self.tx_ledger()
        arbiter = self.chain.get_arbiter() if self.settings.contract_id else ""

        txs_by_job: dict[int, list[dict[str, Any]]] = {}
        for item in ledger:
            if item.get("job_id") is not None:
                txs_by_job.setdefault(int(item["job_id"]), []).append(item)

        decorated: list[dict[str, Any]] = []
        for job in sorted(jobs, key=lambda j: j["id"], reverse=True):
            jid = job["id"]
            spec_info = specs.get(str(jid), {})
            delivered_at = job["delivered_at"]
            review_ends_at = delivered_at + job["review_window"] if delivered_at else None
            status = job["status"]
            decorated.append(
                {
                    **job,
                    "spec": spec_info.get("spec"),
                    "spec_matches": bool(
                        spec_info.get("spec_hash") and spec_info["spec_hash"] == job["spec_hash"]
                    ),
                    "review_ends_at": review_ends_at,
                    "deadline_iso": _iso(job["deadline"]),
                    "created_at_iso": _iso(job["created_at"]),
                    "delivered_at_iso": _iso(delivered_at),
                    "review_ends_at_iso": _iso(review_ends_at),
                    "seconds_to_deadline": job["deadline"] - now,
                    "seconds_to_review_end": (review_ends_at - now) if review_ends_at else None,
                    "can": {
                        "deliver": status == "Open" and now <= job["deadline"],
                        "approve": status == "Delivered",
                        "dispute": status == "Delivered" and review_ends_at is not None and now < review_ends_at,
                        "claim": status == "Delivered" and review_ends_at is not None and now >= review_ends_at,
                        "refund": status == "Open" and now > job["deadline"],
                        "resolve": status == "Disputed",
                    },
                    "txs": list(reversed(txs_by_job.get(jid, []))),
                    "explorer_job_query": f"{self.settings.explorer_contract()}#events",
                }
            )

        events: list[dict[str, Any]] = []
        events_error: str | None = None
        if include_events:
            try:
                events = self.chain.get_events(limit=40)
            except Exception as exc:  # keep dashboard usable if RPC event window hiccups
                events_error = str(exc)[:200]

        accounts: dict[str, dict[str, Any]] = {}
        if self.settings.keys_path.exists():
            for role, kp in self.identities.items():
                accounts[role] = {
                    "role": role,
                    "public_key": kp.public_key,
                    "balance_xlm": self.chain.account_xlm_balance(kp.public_key),
                    "explorer_url": self.settings.explorer_account(kp.public_key),
                }

        locked = self.chain.contract_locked_stroops()
        return {
            "ok": True,
            "network": self.settings.network,
            "contract_id": self.settings.contract_id,
            "contract_url": self.settings.explorer_contract(),
            "token": {
                "contract": self.settings.token_contract_or_default(),
                "symbol": "XLM",
                "decimals": 7,
            },
            "arbiter": arbiter,
            "stats": stats,
            "locked_stroops": locked,
            "locked_xlm": stroops_to_xlm_str(locked),
            "accounts": accounts,
            "jobs": decorated,
            "events": events,
            "events_error": events_error,
            "chain_time": now,
            "chain_time_iso": _iso(now),
            "server_time": int(time.time()),
        }

    # --------------------------------------------------------------- writes
    def _require_contract(self) -> None:
        if not self.settings.contract_id:
            raise ServiceError(
                "No contract id configured. Run `agentpay init` or set AGENTPAY_CONTRACT_ID."
            )

    def _wrap_error(self, exc: ContractInvocationError) -> ServiceError:
        info = exc.info
        return ServiceError(
            info.get("message") or str(exc), info.get("code"), info.get("name"), info.get("raw")
        )

    def _signer(self, role: str) -> Keypair:
        try:
            return self.identities[role]
        except KeyError as exc:  # pragma: no cover
            raise ServiceError(f"missing demo identity for role {role!r}") from exc

    def create_job(
        self,
        spec: str,
        amount_xlm: str | float,
        deadline_minutes: int = 60,
        review_seconds: int = 60,
        agent_public: str | None = None,
    ) -> ActionResult:
        self._require_contract()
        spec = (spec or "").strip()
        if not spec:
            raise ServiceError("Describe the task (spec) before creating a job.")
        if len(spec) > 4000:
            raise ServiceError("Task spec is too long (max 4000 characters).")
        try:
            amount_stroops = xlm_to_stroops_checked(amount_xlm)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
        if deadline_minutes < 1 or deadline_minutes > 60 * 24 * 30:
            raise ServiceError("Deadline must be between 1 minute and 30 days.")
        if review_seconds < 1 or review_seconds > 30 * 24 * 3600:
            raise ServiceError("Review window must be between 1 second and 30 days.")

        now = self.chain.latest_ledger_close_time()
        deadline = now + int(deadline_minutes) * 60
        agent = self._signer("agent")
        agent_public = agent_public or agent.public_key
        client = self._signer("client")
        try:
            job_id, receipt = self.chain.create_job(
                client=client,
                agent_public=agent_public,
                token_contract=self.settings.token_contract_or_default(),
                amount_stroops=amount_stroops,
                spec=spec,
                deadline=deadline,
                review_window=int(review_seconds),
            )
        except ContractInvocationError as exc:
            raise self._wrap_error(exc) from exc
        self._remember_spec(job_id, spec, {"amount_xlm": stroops_to_xlm_str(amount_stroops)})
        self._record_tx(job_id, "created", receipt)
        return ActionResult("created", job_id, receipt, self._safe_job(job_id))

    def deliver(self, job_id: int, note: str | None = None) -> ActionResult:
        self._require_contract()
        proof_text = (note or "").strip() or f"agentpay-deliverable-job-{job_id}-{int(time.time())}"
        try:
            receipt = self.chain.submit_delivery(self._signer("agent"), int(job_id), proof_text)
        except ContractInvocationError as exc:
            raise self._wrap_error(exc) from exc
        specs = self.specs()
        entry = specs.get(str(job_id))
        if entry is not None:
            entry["proof_note"] = proof_text
            entry["proof_hash"] = commitment(proof_text).hex()
            self._write_json(self.settings.specs_path, specs)
        self._record_tx(int(job_id), "delivered", receipt)
        return ActionResult("delivered", int(job_id), receipt, self._safe_job(int(job_id)))

    def approve(self, job_id: int) -> ActionResult:
        self._require_contract()
        try:
            receipt = self.chain.approve(self._signer("client"), int(job_id))
        except ContractInvocationError as exc:
            raise self._wrap_error(exc) from exc
        self._record_tx(int(job_id), "paid", receipt)
        return ActionResult("paid", int(job_id), receipt, self._safe_job(int(job_id)))

    def dispute(self, job_id: int, reason: str | None = None) -> ActionResult:
        self._require_contract()
        reason_text = (reason or "").strip() or f"client dispute on job {job_id}"
        try:
            receipt = self.chain.dispute(self._signer("client"), int(job_id), reason_text)
        except ContractInvocationError as exc:
            raise self._wrap_error(exc) from exc
        self._record_tx(int(job_id), "disputed", receipt)
        return ActionResult("disputed", int(job_id), receipt, self._safe_job(int(job_id)))

    def resolve(self, job_id: int, release_to_agent: bool) -> ActionResult:
        self._require_contract()
        try:
            receipt = self.chain.resolve_dispute(self._signer("arbiter"), int(job_id), bool(release_to_agent))
        except ContractInvocationError as exc:
            raise self._wrap_error(exc) from exc
        action = "resolved:agent" if release_to_agent else "resolved:client"
        self._record_tx(int(job_id), action, receipt)
        return ActionResult(action, int(job_id), receipt, self._safe_job(int(job_id)))

    def claim(self, job_id: int) -> ActionResult:
        self._require_contract()
        # Anyone may trigger the optimistic release; the demo agent (a keeper) does it.
        try:
            receipt = self.chain.claim_after_review(self._signer("agent"), int(job_id))
        except ContractInvocationError as exc:
            raise self._wrap_error(exc) from exc
        self._record_tx(int(job_id), "auto_paid", receipt)
        return ActionResult("auto_paid", int(job_id), receipt, self._safe_job(int(job_id)))

    def refund(self, job_id: int) -> ActionResult:
        self._require_contract()
        try:
            receipt = self.chain.refund_expired(self._signer("agent"), int(job_id))
        except ContractInvocationError as exc:
            raise self._wrap_error(exc) from exc
        self._record_tx(int(job_id), "refunded", receipt)
        return ActionResult("refunded", int(job_id), receipt, self._safe_job(int(job_id)))

    def _safe_job(self, job_id: int) -> dict[str, Any] | None:
        try:
            return self.chain.get_job(job_id)
        except Exception:
            return None


def xlm_to_stroops_checked(value: "str | float | int") -> int:
    from .scvals import xlm_to_stroops

    return xlm_to_stroops(value)
