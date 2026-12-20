"""Thin Python client for the AgentPay Soroban contract.

Wraps stellar-sdk's low-level Soroban helpers:
  * reads  -> simulate a transaction against a null source (no signature, no fee)
  * writes -> simulate, assemble, sign and submit through Soroban RPC
  * deploy -> upload the compiled wasm and instantiate the contract
  * events -> `getEvents` feed filtered to our contract

Every state transition emits a structured `("job", <action>)` contract event
carrying the full receipt (job id, parties, amount, proof hash, status), and the
transaction hash is the verifiable on-chain reference. (Soroban transactions do
not carry transaction memos, so receipts live in contract events and storage.)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence

import requests
from stellar_sdk import (
    Account,
    Asset,
    Keypair,
    Network,
    Server,
    TransactionBuilder,
)
from stellar_sdk import scval as sscval
from stellar_sdk import xdr
from stellar_sdk.contract import AssembledTransaction
from stellar_sdk.exceptions import SorobanRpcErrorResponse
from stellar_sdk.soroban_rpc import EventFilter, EventFilterType
from stellar_sdk.soroban_server import SorobanServer

from .config import Settings
from .scvals import (
    commitment,
    decode_scval_base64,
    normalize_event,
    normalize_job,
    normalize_stats,
    parse_contract_error,
    to_address,
    to_bool,
    to_bytes32,
    to_i128,
    to_u64,
    xlm_to_stroops,
)

NULL_ACCOUNT = "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF"


class ContractInvocationError(Exception):
    """Raised when the contract (or simulation) rejects an invocation."""

    def __init__(self, info: dict[str, Any], function: str | None = None):
        self.info = info
        self.function = function
        super().__init__(info.get("message") or info.get("raw") or "contract invocation failed")


@dataclass
class TxReceipt:
    tx_hash: str
    ledger: int | None
    function: str
    result: Any
    explorer_url: str
    memo: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tx_hash": self.tx_hash,
            "ledger": self.ledger,
            "function": self.function,
            "result": self.result,
            "memo": self.memo,
            "explorer_url": self.explorer_url,
        }


class AgentPayChain:
    def __init__(self, settings: Settings, server: SorobanServer | None = None, horizon: Server | None = None):
        self.settings = settings
        self.server = server or SorobanServer(settings.rpc_url)
        self.horizon = horizon or Server(settings.horizon_url)
        self.network = Network(settings.network_passphrase)

    # ------------------------------------------------------------------ utils
    @property
    def contract_id(self) -> str:
        if not self.settings.contract_id:
            raise RuntimeError(
                "No contract id configured. Run `agentpay init` or set AGENTPAY_CONTRACT_ID."
            )
        return self.settings.contract_id

    def _builder(self, source_public: str) -> TransactionBuilder:
        return TransactionBuilder(
            source_account=Account(source_public, 0),
            network_passphrase=self.settings.network_passphrase,
            base_fee=100,
        )

    # ----------------------------------------------------------------- reads
    def _simulate_read(self, function: str, params: Sequence[xdr.SCVal] | None = None) -> xdr.SCVal:
        builder = (
            self._builder(NULL_ACCOUNT)
            .append_invoke_contract_function_op(self.contract_id, function, list(params or []))
            .set_timeout(30)
        )
        response = self.server.simulate_transaction(builder.build())
        if response.error:
            info = parse_contract_error(response.error)
            raise ContractInvocationError(info, function)
        if not response.results:
            raise RuntimeError(f"simulation returned no result for {function}")
        return decode_scval_base64(response.results[0].xdr)

    def get_arbiter(self) -> str:
        return sscval.from_address(self._simulate_read("get_arbiter")).address

    def job_count(self) -> int:
        return sscval.from_uint64(self._simulate_read("job_count"))

    def get_job(self, job_id: int) -> dict[str, Any]:
        raw = self._simulate_read("get_job", [to_u64(job_id)])
        return normalize_job(sscval.to_native(raw))

    def get_stats(self) -> dict[str, Any]:
        raw = self._simulate_read("get_stats")
        return normalize_stats(sscval.to_native(raw))

    def list_jobs(self, start: int = 1, limit: int = 50) -> list[dict[str, Any]]:
        raw = self._simulate_read("list_jobs", [to_u64(start), to_u64(limit)])
        items = sscval.to_native(raw)
        if not isinstance(items, list):
            return []
        return [normalize_job(item) for item in items]

    # ---------------------------------------------------------------- writes
    def _invoke_write(
        self,
        function: str,
        params: Sequence[xdr.SCVal],
        signer: Keypair,
        parse_result: Callable[[xdr.SCVal], Any] | None = None,
        submit_timeout: int = 90,
    ) -> TxReceipt:
        builder = self._builder(signer.public_key).append_invoke_contract_function_op(
            self.contract_id, function, list(params)
        )
        builder.set_timeout(120)

        tx: AssembledTransaction = AssembledTransaction(
            builder,
            self.server,
            signer,
            parse_result or sscval.to_native,
            submit_timeout,
        )
        try:
            tx.simulate(restore=True)
        except Exception as exc:  # SimulationFailedError & friends
            info = parse_contract_error(str(exc))
            if info.get("code") is not None or "Error(Contract" in str(exc):
                raise ContractInvocationError(info, function) from exc
            raise
        result = tx.sign_and_submit(force=True)
        meta = tx.get_transaction_response
        tx_hash = meta.transaction_hash if meta else tx.send_transaction_response.hash
        ledger = meta.ledger if meta else None
        return TxReceipt(
            tx_hash=tx_hash,
            ledger=ledger,
            function=function,
            result=result,
            memo=None,
            explorer_url=self.settings.explorer_tx(tx_hash),
        )

    def create_job(
        self,
        client: Keypair,
        agent_public: str,
        token_contract: str,
        amount_stroops: int,
        spec: str,
        deadline: int,
        review_window: int,
    ) -> tuple[int, TxReceipt]:
        spec_hash = commitment(spec)
        receipt = self._invoke_write(
            "create_job",
            [
                to_address(client.public_key),
                to_address(agent_public),
                to_address(token_contract),
                to_i128(amount_stroops),
                to_bytes32(spec_hash),
                to_u64(deadline),
                to_u64(review_window),
            ],
            signer=client,
            parse_result=lambda v: int(sscval.to_native(v)),
        )
        return int(receipt.result), receipt

    def submit_delivery(self, agent: Keypair, job_id: int, proof: str) -> TxReceipt:
        return self._invoke_write(
            "submit_delivery",
            [to_address(agent.public_key), to_u64(job_id), to_bytes32(commitment(proof))],
            signer=agent,
        )

    def approve(self, client: Keypair, job_id: int) -> TxReceipt:
        return self._invoke_write(
            "approve",
            [to_address(client.public_key), to_u64(job_id)],
            signer=client,
        )

    def claim_after_review(self, signer: Keypair, job_id: int) -> TxReceipt:
        return self._invoke_write(
            "claim_after_review",
            [to_u64(job_id)],
            signer=signer,
        )

    def dispute(self, client: Keypair, job_id: int, reason: str) -> TxReceipt:
        return self._invoke_write(
            "dispute",
            [to_address(client.public_key), to_u64(job_id), to_bytes32(commitment(reason))],
            signer=client,
        )

    def resolve_dispute(self, arbiter: Keypair, job_id: int, release_to_agent: bool) -> TxReceipt:
        outcome = "agent" if release_to_agent else "client"
        return self._invoke_write(
            "resolve_dispute",
            [to_address(arbiter.public_key), to_u64(job_id), to_bool(release_to_agent)],
            signer=arbiter,
        )

    def refund_expired(self, signer: Keypair, job_id: int) -> TxReceipt:
        return self._invoke_write(
            "refund_expired",
            [to_u64(job_id)],
            signer=signer,
        )

    # ----------------------------------------------------------------- deploy
    def upload_wasm(self, wasm_bytes: bytes, deployer: Keypair) -> tuple[bytes, TxReceipt]:
        builder = self._builder(deployer.public_key).append_upload_contract_wasm_op(wasm_bytes)
        builder.set_timeout(120)
        tx = AssembledTransaction(
            builder, self.server, deployer, lambda v: sscval.from_bytes(v), 120
        )
        tx.simulate()
        wasm_hash = tx.sign_and_submit(force=True)
        meta = tx.get_transaction_response
        tx_hash = meta.transaction_hash if meta else tx.send_transaction_response.hash
        receipt = TxReceipt(
            tx_hash=tx_hash,
            ledger=meta.ledger if meta else None,
            function="upload_contract_wasm",
            result=wasm_hash.hex(),
            explorer_url=self.settings.explorer_tx(tx_hash),
        )
        return wasm_hash, receipt

    def create_contract(self, wasm_hash: bytes, deployer: Keypair, arbiter_public: str) -> tuple[str, TxReceipt]:
        builder = self._builder(deployer.public_key).append_create_contract_op(
            wasm_hash,
            deployer.public_key,
            constructor_args=[to_address(arbiter_public)],
        )
        builder.set_timeout(120)
        tx = AssembledTransaction(
            builder,
            self.server,
            deployer,
            lambda v: sscval.from_address(v).address,
            120,
        )
        tx.simulate()
        contract_id = tx.sign_and_submit(force=True)
        meta = tx.get_transaction_response
        tx_hash = meta.transaction_hash if meta else tx.send_transaction_response.hash
        receipt = TxReceipt(
            tx_hash=tx_hash,
            ledger=meta.ledger if meta else None,
            function="create_contract",
            result=contract_id,
            explorer_url=self.settings.explorer_tx(tx_hash),
        )
        return contract_id, receipt

    # ----------------------------------------------------------- events/state
    def get_events(self, start_ledger: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Recent `("job", <action>)` contract events, newest first.

        Public testnet RPC returns an empty page when `startLedger` is far behind
        the latest ledger with few events in range, so we scan a bounded recent
        window (~11 hours at 5s ledgers) and page forward with the cursor.
        """
        latest = self.server.get_latest_ledger().sequence
        if start_ledger is None:
            start_ledger = max(1, latest - 8000)
        # Topic matchers are base64-encoded SCVals; "*" matches any topic.
        job_topic = sscval.to_symbol("job").to_xdr()
        filters = [
            EventFilter(
                event_type=EventFilterType.CONTRACT,
                contract_ids=[self.contract_id],
                topics=[[job_topic, "*"]],
            )
        ]
        collected: list[Any] = []
        cursor: str | None = None
        for _ in range(5):
            try:
                response = self.server.get_events(
                    start_ledger=None if cursor else start_ledger,
                    filters=filters,
                    cursor=cursor,
                    limit=min(limit, 100),
                )
            except SorobanRpcErrorResponse:
                # startLedger fell out of retention: retry from a tighter window
                response = self.server.get_events(
                    start_ledger=max(1, latest - 2000),
                    filters=filters,
                    limit=min(limit, 100),
                )
            new = list(response.events)
            if not new:
                break
            collected.extend(new)
            if len(collected) >= limit or not response.cursor or response.cursor == cursor:
                break
            cursor = response.cursor
        events = [normalize_event(ev) for ev in collected]
        events.sort(key=lambda e: (e["ledger"], e["event_id"]), reverse=True)
        return events[:limit]

    def latest_ledger_sequence(self) -> int:
        return self.server.get_latest_ledger().sequence

    def latest_ledger_close_time(self) -> int:
        """Ledger close time (unix seconds) — the clock the contract uses."""
        info = self.server.get_latest_ledger()
        return int(info.close_time)

    # --------------------------------------------------------------- balances
    def account_xlm_balance(self, public_key: str) -> str:
        try:
            acct = self.horizon.accounts().account_id(public_key).call()
        except Exception:
            return "0"
        for bal in acct.get("balances", []):
            if bal.get("asset_type") == "native":
                return bal.get("balance", "0")
        return "0"

    def contract_locked_stroops(self) -> int:
        """Native XLM held by the escrow contract right now (SAC balance)."""
        try:
            resp = self.server.get_sac_balance(
                self.contract_id, Asset.native(), self.settings.network_passphrase
            )
            if resp.balance_entry is None:
                return 0
            return int(resp.balance_entry.amount)
        except Exception:
            return 0

    def get_transaction(self, tx_hash: str) -> dict[str, Any]:
        """Verify a transaction through Soroban RPC and Horizon."""
        rpc = self.server.get_transaction(tx_hash)
        out: dict[str, Any] = {
            "tx_hash": tx_hash,
            "rpc_status": str(rpc.status.value if hasattr(rpc.status, "value") else rpc.status),
            "ledger": rpc.ledger,
            "explorer_url": self.settings.explorer_tx(tx_hash),
        }
        try:
            hz = self.horizon.transactions().transaction(tx_hash).call()
            out.update(
                {
                    "horizon_successful": hz.get("successful"),
                    "horizon_ledger": hz.get("ledger"),
                    "horizon_memo": (hz.get("memo") or None),
                    "horizon_memo_type": hz.get("memo_type"),
                    "horizon_source_account": hz.get("source_account"),
                    "horizon_created_at": hz.get("created_at"),
                    "horizon_fee_charged": hz.get("fee_charged"),
                }
            )
        except Exception as exc:  # Horizon may lag a few seconds behind RPC
            out["horizon_error"] = str(exc)[:200]
        return out
