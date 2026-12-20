# AgentPay — Architecture

## Overview

AgentPay is split into three layers that can each be used on their own:

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  Presentation            Flask dashboard (src/agentpay/web.py + templates)   │
│                          CLI (`agentpay init | demo | serve | status | ...`) │
├──────────────────────────────────────────────────────────────────────────────┤
│  Application             service.py  — validation, off-chain notes, tx index│
│                          chain.py    — stellar-sdk Soroban wrapper           │
├──────────────────────────────────────────────────────────────────────────────┤
│  Chain                   Soroban contract `agentpay-escrow` on Stellar Testnet│
│                          + native XLM SAC as settlement asset                │
└──────────────────────────────────────────────────────────────────────────────┘
```

## Components

### 1. Soroban contract (`contracts/agentpay-escrow`)
Pure on-chain state machine with 8 state-changing entry points and 5 read-only views. It holds funds, enforces the job lifecycle, and emits a structured event on every transition. See [`CONTRACT.md`](CONTRACT.md).

### 2. Chain client (`src/agentpay/chain.py`)
Wraps the low-level `stellar-sdk` Soroban APIs:

* **Reads** — builds an `InvokeHostFunction` transaction from the null source account (`GAAA…WHF`), simulates it through `sorobanServer.simulateTransaction`, and decodes the returned `SCVal` with `scval.to_native` + normalizers (`scvals.py`). No signature, no fee.
* **Writes** — `AssembledTransaction`: simulate → assemble footprint/resource fee → sign → `sendTransaction` → poll `getTransaction`. Auth entries for the invoker are covered by the transaction signature. `force=True` is used for open-access calls (`claim_after_review`, `refund_expired`) that require no `require_auth`.
* **Deploy** — `upload_contract_wasm` then `create_contract` with the arbiter as constructor argument; both return tx hashes and ledgers.
* **Events** — `getEvents` filtered by contract id and topic matcher `[symbol("job"), "*"]`, paged with the cursor; decoded to plain dicts.
* **Balances** — account XLM via Horizon, locked escrow amount via `getSACBalance(contract, native)`.

Error translation: simulation/RPC errors containing `Error(Contract, #N)` are mapped through `ERROR_NAMES` / `ERROR_MESSAGES` to `ContractInvocationError` → `ServiceError(code, name, message)`.

### 3. Application service (`src/agentpay/service.py`)
* Validates user input (spec length, XLM → stroops via `Decimal`, deadline minutes, review seconds).
* Computes `deadline = latest_ledger_close_time + minutes*60` so the deadline is aligned with the ledger clock the contract compares against (not the local clock).
* Stores off-chain data in `var/` (git-ignored):
  * `demo-keys.json` — testnet-only keypairs for `client`, `agent`, `arbiter` (`chmod 600`)
  * `job-specs.json` — plain-text specs and deliverable notes (the chain holds only their SHA-256)
  * `tx-ledger.json` — tx hashes grouped by job for the dashboard receipts
  * `deployment.json` — contract id, wasm hash, deploy tx hashes (written by `agentpay init`)
* `state()` decorates raw `list_jobs` output with spec text, ISO timestamps, countdowns against chain time, action availability flags (`can.deliver`, `can.approve`, `can.dispute`, `can.claim`, `can.refund`, `can.resolve`), per-job tx receipts and an event feed.

### 4. Web dashboard (`src/agentpay/web.py`, `templates/`, `static/`)
Single page, no build step. Polls `/api/state` every 10 s and ticks countdowns locally every second using `chain_time + elapsed`. Actions call the JSON API and show a toast with the Stellar Expert tx link. The dashboard signs with the demo keys on the server side so a judge can operate every state without installing a wallet.

JSON endpoints are listed in the [README](../README.md#json-api-used-by-the-dashboard).

### 5. CLI + demo (`src/agentpay/cli.py`, `demo.py`)
`agentpay demo` executes the scripted scenario, retrying only on the two "too early" contract errors (`ReviewWindowActive`, `DeadlineNotPassed`) with a 4 s poll until the chain clock crosses the boundary. It records every step and then verifies every tx through both Soroban RPC (`getTransaction`) and Horizon (`transactions/{hash}`), writing `evidence/testnet_run.json`.

## Transaction flow (happy path)

```
Client (server)                 Soroban RPC                       Stellar Testnet
   │  invoke create_job(args)       │                                  │
   │───────────────────────────────▶│ simulateTransaction             │
   │◀───────────────────────────────│ footprint + resource fee + auth  │
   │  sign envelope, sendTransaction│                                  │
   │───────────────────────────────▶│─────────────────────────────────▶│ ledger close (~5 s)
   │                                │  getTransaction → SUCCESS        │
   │◀───────────────────────────────│  return value: job_id, events    │
```

Writes go through the same three steps in `chain.py`; reads stop after simulation.

## Testing strategy

| Layer | Test | Network |
|---|---|---|
| Contract logic | 21 Rust unit tests (`contracts/agentpay-escrow/src/test.rs`) using `soroban-sdk` testutils (mock auth, ledger timestamp control, SAC mint) | none |
| Pure functions | `tests/test_scvals.py` — amount conversions, SCVal normalisation, event decoding, error parsing | none |
| Service | `tests/test_service.py` — validation, state decoration/action flags, every settlement path, error mapping, tx ledger | none (`FakeChain` mirrors the contract state machine) |
| HTTP API | `tests/test_api.py` — Flask test client: create/deliver/approve/dispute/resolve/claim/refund, error payloads | none |
| Live evidence | `tests/testnet_integration.py` (opt-in `AGENTPAY_RUN_TESTNET=1`) — every recorded tx is `SUCCESS` on RPC + Horizon, contract state matches the evidence | Stellar Testnet (read-only) |
| End-to-end | `agentpay demo` — 8 jobs / 22 transactions on testnet, all verified | Stellar Testnet |

## Data model (off-chain vs on-chain)

| Data | Where | Why |
|---|---|---|
| Job parties, token, amount, deadline, review window, status | On-chain (`Job`) | Trust-critical settlement logic |
| Task spec, deliverable note, dispute reason | Off-chain (`var/job-specs.json`), only SHA-256 on-chain | Keeps large/private text off-chain while binding it cryptographically (`spec_hash`, `proof_hash`, `dispute_hash`) |
| Receipts | On-chain contract events + tx hash | Verifiable by anyone, immutable |
| Demo keys | `var/demo-keys.json` (git-ignored) | Testnet-only convenience for judges |

## Failure handling

* Contract rejections surface as `400` JSON with `{message, code, name, raw}`; the UI shows a toast.
* `GET /api/state` returns `503` with a readable message if RPC is unreachable; the event feed degrades independently (`events_error`) so jobs still render.
* `claim_after_review` / `refund_expired` are designed to be retried by any keeper; the demo does exactly that on the two timing errors.
* Deployment state is idempotent: `agentpay init` reuses an existing `var/deployment.json` unless `--force` is passed; `--force` clears local specs/ledger so job ids of the new contract never collide with old notes.
