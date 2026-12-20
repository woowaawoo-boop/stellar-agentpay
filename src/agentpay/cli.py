"""AgentPay command line interface.

Commands:
  agentpay init            generate demo keys, fund via Friendbot, deploy the contract
  agentpay serve           run the web dashboard (Flask)
  agentpay status          print on-chain stats and jobs
  agentpay demo            run the full testnet scenario and write evidence/testnet_run.json
  agentpay verify          re-verify every tx hash in the evidence file via RPC + Horizon
  agentpay accounts        print demo account addresses and balances (never secrets)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .chain import AgentPayChain, ContractInvocationError
from .config import Settings, load_settings, repo_root
from .keys import (
    ROLES,
    fund_with_friendbot,
    generate_identities,
    load_identities,
    save_identities,
)
from .scvals import ERROR_MESSAGES


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def default_wasm_path() -> Path:
    return (
        repo_root()
        / "contracts"
        / "agentpay-escrow"
        / "target"
        / "wasm32v1-none"
        / "release"
        / "agentpay_escrow.wasm"
    )


def resolve_wasm_path(arg: str | None) -> Path:
    import os

    candidates = []
    if arg:
        candidates.append(Path(arg))
    if os.environ.get("AGENTPAY_WASM"):
        candidates.append(Path(os.environ["AGENTPAY_WASM"]))
    candidates.append(default_wasm_path())
    for path in candidates:
        if path.exists():
            return path
    raise SystemExit(
        "Contract wasm not found. Build it first:\n"
        "  cd contracts/agentpay-escrow && stellar contract build\n"
        "(or pass --wasm /path/to/agentpay_escrow.wasm)"
    )


# --------------------------------------------------------------------------- #
# init
# --------------------------------------------------------------------------- #
def cmd_init(args: argparse.Namespace) -> int:
    settings: Settings = load_settings()
    settings.state_dir.mkdir(parents=True, exist_ok=True)

    if settings.deployment_path.exists() and not args.force:
        data = json.loads(settings.deployment_path.read_text())
        print("AgentPay is already deployed (use --force to create a new deployment):")
        _print(data)
        return 0

    # 1. Demo identities -----------------------------------------------------
    if settings.keys_path.exists() and not args.force:
        identities = load_identities(settings.keys_path)
        print(f"Using existing demo keys from {settings.keys_path}")
    else:
        identities = generate_identities()
        save_identities(settings.keys_path, identities)
        print(f"Generated demo keys -> {settings.keys_path} (git-ignored, testnet only)")

    # 2. Friendbot funding ---------------------------------------------------
    chain = AgentPayChain(settings)
    for role in ROLES:
        ident = identities[role]
        res = fund_with_friendbot(settings.friendbot_url, ident.public_key)
        status = "already funded" if res.get("already_funded") else "funded"
        print(f"  friendbot {role:<8} {ident.public_key} ({status})")

    # 3. Deploy --------------------------------------------------------------
    wasm_path = resolve_wasm_path(args.wasm)
    wasm_bytes = wasm_path.read_bytes()
    print(f"Uploading {wasm_path.name} ({len(wasm_bytes)} bytes)…")
    wasm_hash, upload_receipt = chain.upload_wasm(wasm_bytes, identities["client"].keypair)
    print(f"  wasm hash   {wasm_hash.hex()}")
    print(f"  upload tx   {upload_receipt.explorer_url}")

    print("Instantiating contract with arbiter constructor arg…")
    contract_id, create_receipt = chain.create_contract(
        wasm_hash, identities["client"].keypair, identities["arbiter"].public_key
    )
    print(f"  contract    {contract_id}")
    print(f"  deploy tx   {create_receipt.explorer_url}")

    deployment = {
        "network": settings.network,
        "rpc_url": settings.rpc_url,
        "horizon_url": settings.horizon_url,
        "contract_id": contract_id,
        "contract_explorer": settings.explorer_contract(contract_id),
        "wasm_hash": wasm_hash.hex(),
        "token_contract": settings.native_token_contract,
        "token_symbol": "XLM",
        "arbiter": identities["arbiter"].public_key,
        "accounts": {
            role: {"public_key": identities[role].public_key}
            for role in ROLES
        },
        "deployment": {
            "upload_tx": upload_receipt.tx_hash,
            "upload_ledger": upload_receipt.ledger,
            "upload_explorer": upload_receipt.explorer_url,
            "create_tx": create_receipt.tx_hash,
            "create_ledger": create_receipt.ledger,
            "create_explorer": create_receipt.explorer_url,
        },
        "deployed_at": datetime.now(timezone.utc).isoformat(),
    }
    settings.deployment_path.write_text(json.dumps(deployment, indent=2) + "\n")
    # fresh contract -> forget off-chain notes/tx references from any earlier deployment
    settings.specs_path.write_text("{}\n")
    settings.ledger_path.write_text("[]\n")

    # sanity read
    settings.contract_id = contract_id
    chain2 = AgentPayChain(settings)
    print(f"Contract arbiter read back: {chain2.get_arbiter()}")
    print("\nDeployment recorded in", settings.deployment_path)
    print("Next: `agentpay demo` (full testnet scenario) or `agentpay serve` (dashboard).")
    return 0


# --------------------------------------------------------------------------- #
# serve / status / accounts
# --------------------------------------------------------------------------- #
def cmd_serve(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    from .web import create_app

    app = create_app(settings)
    print(f"AgentPay dashboard: http://{settings.host}:{settings.port}  (contract {settings.contract_id or 'not deployed'})")
    app.run(host=settings.host, port=settings.port, debug=False, use_reloader=False)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    settings = load_settings()
    chain = AgentPayChain(settings)
    stats = chain.get_stats()
    jobs = chain.list_jobs(1, 50)
    print(f"Network:  {settings.network}  ({settings.rpc_url})")
    print(f"Contract: {settings.contract_id}")
    print(f"Stats:    {json.dumps(stats)}")
    for job in sorted(jobs, key=lambda j: j["id"]):
        print(
            f"  job #{job['id']:<3} {job['status']:<10} {job['amount_xlm']:>7} XLM  "
            f"deadline={job['deadline']} review={job['review_window']}s proof={job['proof_hash'][:12]}…"
        )
    return 0


def cmd_accounts(args: argparse.Namespace) -> int:
    settings = load_settings()
    if not settings.keys_path.exists():
        print("No demo keys yet. Run `agentpay init`.")
        return 1
    chain = AgentPayChain(settings)
    idents = load_identities(settings.keys_path)
    for role in ROLES:
        ident = idents[role]
        print(f"{role:<8} {ident.public_key}  {chain.account_xlm_balance(ident.public_key)} XLM")
    return 0


# --------------------------------------------------------------------------- #
# verify
# --------------------------------------------------------------------------- #
def cmd_verify(args: argparse.Namespace) -> int:
    settings = load_settings()
    evidence_path = Path(args.file) if args.file else repo_root() / "evidence" / "testnet_run.json"
    if not evidence_path.exists():
        print(f"No evidence file at {evidence_path}. Run `agentpay demo` first.")
        return 1
    evidence = json.loads(evidence_path.read_text())
    if evidence.get("contract_id"):
        settings.contract_id = evidence["contract_id"]
    chain = AgentPayChain(settings)

    tx_hashes: list[str] = []
    dep = evidence.get("deployment", {})
    for key in ("upload_tx", "create_tx"):
        if dep.get(key):
            tx_hashes.append(dep[key])
    for job in evidence.get("jobs", []):
        for step in job.get("steps", []):
            if step.get("tx_hash"):
                tx_hashes.append(step["tx_hash"])
    # de-duplicate, keep order
    seen: set[str] = set()
    unique = [h for h in tx_hashes if not (h in seen or seen.add(h))]

    results = []
    all_ok = True
    for tx_hash in unique:
        v = chain.get_transaction(tx_hash)
        ok = v.get("rpc_status") == "SUCCESS" and v.get("horizon_successful") is True
        all_ok = all_ok and ok
        results.append({**v, "verified": ok})
        print(f"{'OK ' if ok else 'BAD'} {tx_hash}  rpc={v.get('rpc_status')} horizon={v.get('horizon_successful')} ledger={v.get('ledger')}")

    if args.write:
        evidence["verification"] = {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "all_successful": all_ok,
            "transaction_count": len(results),
            "transactions": results,
        }
        evidence_path.write_text(json.dumps(evidence, indent=2) + "\n")
        print(f"Wrote verification for {len(results)} transactions to {evidence_path}")

    print(f"\n{len(results)} transactions checked · all successful: {all_ok}")
    return 0 if all_ok else 2


# --------------------------------------------------------------------------- #
# demo
# --------------------------------------------------------------------------- #
def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import run_demo

    settings = load_settings()
    out = Path(args.out) if args.out else repo_root() / "evidence" / "testnet_run.json"
    print("Running the AgentPay testnet scenario (5 jobs, real transactions)…")
    evidence = run_demo(settings, out, verbose=not args.quiet)
    print("\n=== Demo complete ===")
    print(f"Contract: {evidence['contract_id']}")
    print(f"Explorer: {evidence['contract_explorer']}")
    print(f"Stats:    {json.dumps(evidence['final_stats'])}")
    print(f"Evidence: {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentpay", description="AgentPay — optimistic micro-escrow on Stellar")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Generate demo keys, fund them and deploy the contract")
    p_init.add_argument("--wasm", help="Path to agentpay_escrow.wasm")
    p_init.add_argument("--force", action="store_true", help="Regenerate keys and deploy a fresh contract")
    p_init.set_defaults(func=cmd_init)

    p_serve = sub.add_parser("serve", help="Run the web dashboard")
    p_serve.add_argument("--host")
    p_serve.add_argument("--port", type=int)
    p_serve.set_defaults(func=cmd_serve)

    p_status = sub.add_parser("status", help="Print on-chain stats and jobs")
    p_status.set_defaults(func=cmd_status)

    p_accounts = sub.add_parser("accounts", help="Print demo accounts and balances")
    p_accounts.set_defaults(func=cmd_accounts)

    p_demo = sub.add_parser("demo", help="Run the full testnet scenario and record evidence")
    p_demo.add_argument("--out", help="Evidence JSON path (default evidence/testnet_run.json)")
    p_demo.add_argument("--quiet", action="store_true")
    p_demo.set_defaults(func=cmd_demo)

    p_verify = sub.add_parser("verify", help="Verify evidence tx hashes via RPC + Horizon")
    p_verify.add_argument("--file", help="Evidence JSON path")
    p_verify.add_argument("--write", action="store_true", help="Write verification results back into the evidence file")
    p_verify.set_defaults(func=cmd_verify)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ContractInvocationError as exc:
        info = exc.info
        print(f"Contract error: {info.get('message') or exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # pragma: no cover - CLI top-level error
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
