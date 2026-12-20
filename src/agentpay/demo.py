"""The scripted end-to-end Demo run on Stellar Testnet.

Runs five escrow jobs through every settlement path of the contract:

  1. happy_path_approval          client approves the delivery -> agent paid
  2. expired_refund               agent never delivers        -> client refunded after deadline
  3. optimistic_auto_release      client goes silent          -> anyone claims after review window
  4. dispute_resolved_to_agent    client disputes             -> arbiter pays the agent
  5. dispute_resolved_to_client   client disputes             -> arbiter refunds the client

and leaves three live jobs on-chain (Open, Delivered, Disputed) so the dashboard
shows every interactive state.

Every step is a real signed Soroban transaction on Stellar Testnet. The run
writes `evidence/testnet_run.json` with all tx hashes and their verified status
on Soroban RPC and Horizon.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .chain import AgentPayChain
from .config import Settings
from .keys import ROLES, load_identities
from .service import ActionResult, AgentPayService, ServiceError


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _wait_for(
    fn: Callable[[], ActionResult],
    retry_names: set[str],
    label: str,
    timeout: int = 150,
    interval: int = 4,
    verbose: bool = True,
) -> ActionResult:
    """Retry an action while the contract returns an expected 'too early' error."""
    started = time.time()
    while True:
        try:
            return fn()
        except ServiceError as exc:
            elapsed = time.time() - started
            if exc.name in retry_names and elapsed < timeout:
                if verbose:
                    print(f"      ⏳ {label}: {exc.name} — retrying in {interval}s ({int(elapsed)}s elapsed)")
                time.sleep(interval)
                continue
            raise


def run_demo(settings: Settings, out_path: Path, verbose: bool = True) -> dict[str, Any]:
    if not settings.contract_id:
        raise ServiceError("No contract deployed. Run `agentpay init` first.")
    if not settings.keys_path.exists():
        raise ServiceError("No demo keys found. Run `agentpay init` first.")

    chain = AgentPayChain(settings)
    svc = AgentPayService(settings, chain)
    deployment_file = settings.deployment_path
    deployment = json.loads(deployment_file.read_text()) if deployment_file.exists() else {}

    ident_doc = load_identities(settings.keys_path)

    def log(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    records: list[dict[str, Any]] = []
    all_tx: list[str] = []

    def record(job_rec: dict[str, Any], result: ActionResult) -> None:
        tx = result.receipt
        step = {
            "action": result.action,
            "function": tx.function,
            "tx_hash": tx.tx_hash,
            "ledger": tx.ledger,
            "explorer_url": tx.explorer_url,
            "chain_time": chain.latest_ledger_close_time(),
        }
        job_rec["steps"].append(step)
        all_tx.append(tx.tx_hash)
        log(
            f"      ✓ {result.action:<15} tx {tx.tx_hash[:16]}…  ledger {tx.ledger}\n"
            f"        {tx.explorer_url}"
        )

    def new_job(scenario: str, spec: str, amount_xlm: str, deadline_minutes: int, review_seconds: int) -> tuple[dict[str, Any], int]:
        log(f"\n▶ {scenario}: “{spec[:72]}{'…' if len(spec) > 72 else ''}”")
        result = svc.create_job(
            spec=spec,
            amount_xlm=amount_xlm,
            deadline_minutes=deadline_minutes,
            review_seconds=review_seconds,
        )
        assert result.job_id is not None
        rec = {
            "scenario": scenario,
            "job_id": result.job_id,
            "spec": spec,
            "amount_xlm": amount_xlm,
            "deadline_minutes": deadline_minutes,
            "review_window_seconds": review_seconds,
            "steps": [],
        }
        records.append(rec)
        log(f"    job #{result.job_id} created (client locks {amount_xlm} XLM)")
        record(rec, result)
        return rec, result.job_id

    def finish(rec: dict[str, Any], job_id: int) -> None:
        job = chain.get_job(job_id)
        rec.update(
            {
                "final_status": job["status"],
                "final_amount_xlm": job["amount_xlm"],
                "spec_hash": job["spec_hash"],
                "proof_hash": job["proof_hash"],
                "dispute_hash": job["dispute_hash"],
                "created_at": job["created_at"],
                "delivered_at": job["delivered_at"],
                "deadline": job["deadline"],
                "review_window": job["review_window"],
            }
        )
        log(f"    └ job #{job_id} final status: {job['status']}")

    # ------------------------------------------------------------------ job A
    rec1, j1 = new_job(
        "happy_path_approval",
        "Summarize 40 pages of a Korean court filing into a structured JSON timeline (dates, parties, claims).",
        "1.5",
        deadline_minutes=30,
        review_seconds=120,
    )
    record(rec1, svc.deliver(j1, "Delivered: filing_timeline.json — 42 events, schema v1, validated against spec"))
    record(rec1, svc.approve(j1))
    finish(rec1, j1)

    # ------------------------------------------------------------------ job B (short fuse, expires while other jobs run)
    rec2, j2 = new_job(
        "expired_refund",
        "Scrape a competitor's public pricing table (12 SKUs) into CSV, refreshed weekly.",
        "0.5",
        deadline_minutes=1,
        review_seconds=60,
    )
    log("    (job #2 has a 1-minute deadline; the agent will never deliver — we refund it after the other jobs)")

    # ------------------------------------------------------------------ job C (optimistic release)
    rec3, j3 = new_job(
        "optimistic_auto_release",
        "Translate 120 Korean product-review sentences to English using glossary-A; output JSONL with sentence ids.",
        "0.75",
        deadline_minutes=30,
        review_seconds=12,
    )
    record(rec3, svc.deliver(j3, "Delivered: reviews_en.jsonl — 120 lines, glossary-A applied, sentence ids preserved"))
    log("    client goes silent — waiting for the 12s review window, then anyone can claim")
    result = _wait_for(lambda: svc.claim(j3), {"ReviewWindowActive"}, "claim_after_review", verbose=verbose)
    record(rec3, result)
    finish(rec3, j3)

    # ------------------------------------------------------------------ job D (dispute -> agent wins)
    rec4, j4 = new_job(
        "dispute_resolved_to_agent",
        "Generate 5 hero image variants (1:1 and 16:9) for the December newsletter from the brand kit.",
        "1.25",
        deadline_minutes=30,
        review_seconds=300,
    )
    record(rec4, svc.deliver(j4, "Delivered: 5 PNG variants + 5 crops, brand palette applied, 300dpi"))
    record(rec4, svc.dispute(j4, "Client claims the palette is off-brand"))
    log("    arbiter reviews the evidence and releases the escrow to the agent")
    record(rec4, svc.resolve(j4, release_to_agent=True))
    finish(rec4, j4)

    # ------------------------------------------------------------------ job E (dispute -> client wins)
    rec5, j5 = new_job(
        "dispute_resolved_to_client",
        "Run an automated QA pass over the checkout flow and report every broken state transition.",
        "0.6",
        deadline_minutes=30,
        review_seconds=300,
    )
    record(rec5, svc.deliver(j5, "Delivered: qa_report.md — 3 findings (partial coverage)"))
    record(rec5, svc.dispute(j5, "Report covers only the cart page, not checkout or payment"))
    log("    arbiter agrees the delivery is incomplete and refunds the client")
    record(rec5, svc.resolve(j5, release_to_agent=False))
    finish(rec5, j5)

    # ------------------------------------------------------------------ job B refund (deadline has passed by now)
    log("\n▶ expired_refund: waiting for job #2's deadline, then refunding the client")
    result = _wait_for(lambda: svc.refund(j2), {"DeadlineNotPassed"}, "refund_expired", verbose=verbose)
    record(rec2, result)
    finish(rec2, j2)

    # ------------------------------------------------------- live showcase states
    # Three unfinished jobs are left on-chain so the dashboard shows every
    # interactive state (Open / Delivered / Disputed) with live action buttons.
    rec6, j6 = new_job(
        "live_open_awaiting_delivery",
        "Draft a 6-slide investor update deck from the November metrics spreadsheet.",
        "0.9",
        deadline_minutes=60,
        review_seconds=600,
    )
    finish(rec6, j6)

    rec7, j7 = new_job(
        "live_delivered_in_review",
        "Extract every invoice total from 24 PDF receipts into a CSV with vendor, date and amount.",
        "1.1",
        deadline_minutes=60,
        review_seconds=1800,
    )
    record(rec7, svc.deliver(j7, "Delivered: invoices.csv — 24 rows, vendor/date/amount columns, totals reconciled"))
    finish(rec7, j7)

    rec8, j8 = new_job(
        "live_disputed_awaiting_arbiter",
        "Build a 12-test Playwright suite for the signup → checkout happy path.",
        "1.8",
        deadline_minutes=60,
        review_seconds=1800,
    )
    record(rec8, svc.deliver(j8, "Delivered: tests/signup_checkout.spec.ts — 12 passing tests + CI workflow"))
    record(rec8, svc.dispute(j8, "6 of the 12 tests assert only page titles, not the checkout state"))
    finish(rec8, j8)

    # ------------------------------------------------------------------ evidence
    stats = chain.get_stats()
    locked = chain.contract_locked_stroops()

    log("\n🔎 Verifying every transaction on Soroban RPC + Horizon…")
    verification = []
    all_ok = True
    unique_tx = list(dict.fromkeys(all_tx))
    for tx_hash in unique_tx:
        v = chain.get_transaction(tx_hash)
        ok = v.get("rpc_status") == "SUCCESS" and v.get("horizon_successful") is True
        all_ok = all_ok and ok
        verification.append({**v, "verified": ok})

    evidence = {
        "project": "AgentPay",
        "generated_at": _now_iso(),
        "network": settings.network,
        "rpc_url": settings.rpc_url,
        "horizon_url": settings.horizon_url,
        "contract_id": settings.contract_id,
        "contract_explorer": settings.explorer_contract(),
        "wasm_hash": deployment.get("wasm_hash"),
        "token_contract": settings.token_contract_or_default(),
        "token_symbol": "XLM",
        "arbiter": chain.get_arbiter(),
        "accounts": {
            role: {
                "public_key": ident_doc[role].public_key,
                "explorer_url": settings.explorer_account(ident_doc[role].public_key),
            }
            for role in ROLES
        },
        "deployment": deployment.get("deployment", {}),
        "jobs": sorted(records, key=lambda r: r["job_id"]),
        "final_stats": stats,
        "locked_stroops_after": locked,
        "verification": {
            "checked_at": _now_iso(),
            "all_successful": all_ok,
            "transaction_count": len(verification),
            "transactions": verification,
        },
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n")
    log(f"\nVerified {len(verification)} transactions · all successful: {all_ok}")
    log(f"Final stats: {json.dumps(stats)} · locked in escrow: {locked} stroops")
    return evidence
