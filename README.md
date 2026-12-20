# AgentPay — Optimistic micro-escrow for AI-agent work on Stellar

**Stellar Hacks: Full Orbit submission** · Soroban smart contract + Python reference client, CLI and live dashboard · MIT License

![AgentPay dashboard](demo-screenshot.png)

> Hire an AI agent without trusting it — and without asking a human to babysit the payout.
> AgentPay locks XLM in a Soroban escrow against a task commitment, lets the agent post a deliverable proof before a deadline, and settles **optimistically**: the client can approve at once, or release happens automatically when the review window runs out. Disputes go to a neutral arbiter. If the agent never delivers, the client gets the money back.

---

## Live on Stellar Testnet

| Item | Value |
|---|---|
| **Network** | Stellar Testnet (Soroban, Protocol 30) |
| **Contract ID** | [`CAAXEP5O72PMC6OSHMC6JFCW4XPMB2KFU6QAUJGEOC2CX3JKY6TEAGRU`](https://stellar.expert/explorer/testnet/contract/CAAXEP5O72PMC6OSHMC6JFCW4XPMB2KFU6QAUJGEOC2CX3JKY6TEAGRU) |
| **WASM hash** | `738dd23613cca96cd878e24735163890fe1d431dfbb728f15b151f49540d2506` (13,393 bytes, 13 exported functions) |
| **Upload WASM tx** | [`ce7d7a95…f4b2`](https://stellar.expert/explorer/testnet/tx/ce7d7a950d9f66fb0de7dc15a024aa0a624d2048a7765adaa07eb3de4469f4b2) (ledger 6346877) |
| **Deploy / constructor tx** | [`4fa228c6…4670`](https://stellar.expert/explorer/testnet/tx/4fa228c65754113a4d1c036e4aa11425cc63358aaad1f4f9d644701ecc434670) (ledger 6346878) |
| **Settlement asset** | Native XLM via Stellar Asset Contract `CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC` |
| **Demo run evidence** | [`evidence/testnet_run.json`](evidence/testnet_run.json) — 8 jobs, **24 transactions, all `SUCCESS` on Soroban RPC and Horizon** |

### Verified transactions (all five settlement paths + three live states)

| Path | Job | What happened | Transaction hash (Stellar Expert testnet) |
|---|---|---|---|
| Happy path — client approves | #1 `1.5 XLM` | created → delivered → **paid** | created [`9c6ae05a…`](https://stellar.expert/explorer/testnet/tx/9c6ae05a8b2ab8ccd7055743d4f80bebd542ca7b74df4350242e9cdb5209bfc0) · delivered [`01bfed8c…`](https://stellar.expert/explorer/testnet/tx/01bfed8c6b9f82d80d2824a3834ca1778d73831373aab24429fee112fd958d17) · paid [`01fa0e4c…`](https://stellar.expert/explorer/testnet/tx/01fa0e4c8fd084afda82fd9865579ecd6f8f58c3abf9f7b35eb7968b2b3c83c5) |
| Optimistic auto-release | #3 `0.75 XLM` | client silent → delivered → **auto-paid after 12 s review window** | created [`fa45fb9e…`](https://stellar.expert/explorer/testnet/tx/fa45fb9e2f822366c2657da88fa990e87158c573949c1f514da2a13d10946a35) · delivered [`d2d1fcc8…`](https://stellar.expert/explorer/testnet/tx/d2d1fcc87fb5ebaf0666a784da76610b05b8ebf9d71abd25dbdf53d28b070215) · auto_paid [`de2ae7f0…`](https://stellar.expert/explorer/testnet/tx/de2ae7f046bba16ef27e44fae3ffa437bf841f74b2e8fbb1b3d62756855fecd3) |
| Expired job refund | #2 `0.5 XLM` | created → deadline passes with no delivery → **refunded to client** | created [`be69346e…`](https://stellar.expert/explorer/testnet/tx/be69346e48c28715034ce88abde3a9f4cb085dae9efd7db505da9941f1dd4531) · refunded [`81fc417c…`](https://stellar.expert/explorer/testnet/tx/81fc417c79a89ef5b02c9f35bb8921adb94820cc35c89ddd3472c6014e10fbd9) |
| Dispute → arbiter pays agent | #4 `1.25 XLM` | delivered → disputed → **resolved for agent** | created [`528f18b9…`](https://stellar.expert/explorer/testnet/tx/528f18b97cae925cbbffe2bff407312e80fbd062570dd5755844c8fb4eedea4a) · delivered [`c14d2149…`](https://stellar.expert/explorer/testnet/tx/c14d214998a6c17bee2bf63d0f1c9d80ab83a89871ea04047a79ed7f3d834c00) · disputed [`da5cc7fa…`](https://stellar.expert/explorer/testnet/tx/da5cc7fa5b31403768309f6e56a268e673325c17c555ff65ef618e3d73f08c63) · resolved:agent [`06b8395d…`](https://stellar.expert/explorer/testnet/tx/06b8395d5127c27eafa09dfc084b5b5f7a644759c64d6a76f0866c6d13878252) |
| Dispute → arbiter refunds client | #5 `0.6 XLM` | delivered → disputed → **resolved for client** | created [`51285901…`](https://stellar.expert/explorer/testnet/tx/512859012644455fa7406fb4c875f64d5e08db3eadf4309f55d3a281d3452825) · delivered [`988d85be…`](https://stellar.expert/explorer/testnet/tx/988d85be7a70f8a7c61b48f45db955136f332d1a92fbbcf71f8c580f1d5eb93f) · disputed [`27748958…`](https://stellar.expert/explorer/testnet/tx/27748958bc5ec877f6349dd5c93ce4e637e843f0aef8fef0738aa5e67752556a) · resolved:client [`cbd1d968…`](https://stellar.expert/explorer/testnet/tx/cbd1d9687a96239a233aa2a8ba208a83136b9153f2d430a17baac3d82814e265) |
| Live state: Open | #6 `0.9 XLM` | funded, awaiting delivery | created [`455b64c6…`](https://stellar.expert/explorer/testnet/tx/455b64c63dd9844da41b4b8d65ad269399a7fdaa60915a97744cfe101600e7c4) |
| Live state: Delivered | #7 `1.1 XLM` | delivered, inside review window | created [`79448284…`](https://stellar.expert/explorer/testnet/tx/7944828474bacada5d6dfe8ef53c1370242168e5b7136bda4caa61840ce379c1) · delivered [`7579291f…`](https://stellar.expert/explorer/testnet/tx/7579291fc2bbce3c6ed6f0dfec2cc3bd90b3821d263fd3d8ab5a64f1d1872105) |
| Live state: Disputed | #8 `1.8 XLM` | disputed, awaiting arbiter | created [`a35847c8…`](https://stellar.expert/explorer/testnet/tx/a35847c808a1bcac89095f882f11d8ee67915a1f66fa03728496fd3f56ee64fc) · delivered [`b512c6d2…`](https://stellar.expert/explorer/testnet/tx/b512c6d2de4b52522e2cbaafab42bef997de2c2c697a5b97b1988bfcbb7237f4) · disputed [`3b73d1f1…`](https://stellar.expert/explorer/testnet/tx/3b73d1f16bd939c4afb5d6ebf7d6c4fd6e96899f6028e8632bc2866a0382fb1d) |

Final on-chain stats after the demo: `total_jobs 8 · completed 3 · refunded 2 · disputed 3 · total_volume 8.4 XLM · total_released 3.5 XLM · locked in escrow 3.8 XLM` (the three live jobs #6–#8).

A full-page capture of the dashboard is in [`docs/screenshots/dashboard-full.png`](docs/screenshots/dashboard-full.png).

---

## What it does

Most "AI agent payment" demos stop at a paywall. Real agent work needs the opposite problem solved: **how does a buyer know the agent will deliver, and how does the agent know it will get paid?**

AgentPay is a small, auditable Soroban contract that implements a complete micro-escrow lifecycle for machine-to-machine work:

```
                 create_job (client locks amount, commits SHA-256(spec))
   ┌──────────┐ ───────────────────────────────────────────────▶ ┌───────────┐
   │  Client  │                                                  │   Open    │─── deadline passes, no delivery ──▶ Refunded (client)
   └──────────┘                                                  └───────────┘
          │ approve (any time)                                          │ submit_delivery(agent, SHA-256(proof)) before deadline
          ▼                                                             ▼
   ┌──────────┐ ◀──────────────────────────────────────────────── ┌───────────┐
   │ Completed│ ◀── claim_after_review (ANYONE, after review) ─── │ Delivered │
   │ (agent   │ ◀── resolve_dispute(release=true) (arbiter) ───── │           │
   │  paid)   │                                                    └───────────┘
   └──────────┘                                                          │ dispute (client, inside review window)
                                                                         ▼
                                                                   ┌───────────┐
                                                                   │ Disputed  │──▶ resolve_dispute(true)  → Completed (agent paid)
                                                                   └───────────┘──▶ resolve_dispute(false) → Refunded  (client refunded)
```

* **Commitments, not blobs.** The chain stores SHA-256 hashes of the task spec, deliverable proof and dispute reason; the documents stay off-chain.
* **Optimistic settlement.** If the client disappears, the agent is still paid once the review window ends — anyone (agent, keeper, cron) can trigger it. No deadlock, no support ticket.
* **Real dispute path.** A client can freeze settlement inside the review window; a neutral arbiter then decides.
* **Timeout protection.** An undelivered job can be refunded by anyone after the deadline; funds always go back to the client.
* **On-chain receipts.** Every transition emits a structured `("job", <action>)` contract event containing the job id, parties, amount, status, proof hash and ledger timestamp, so any indexer can rebuild the full history from chain data alone.
* **Any SAC token.** The settlement asset is a parameter of each job — the demo uses native XLM, but any Stellar Asset Contract (USDC, EURC, USDT0…) works unchanged.

## Who it is for

* **Agent builders and operators** selling small tasks (translation, scraping, image generation, QA, data extraction) who want to receive payment per job without invoices or manual payment chasing.
* **Teams and solo operators already using x402 / MPP-style agent payments** who need a trust layer around the *work itself*, not just an HTTP paywall — escrow for outcomes.
* **Marketplaces and orchestration platforms** that run third-party agents and need a neutral settlement primitive with a dispute arbiter they can point at their own multisig.

## Architecture

```
contracts/agentpay-escrow/   Rust Soroban contract (soroban-sdk 30.1) + unit tests
src/agentpay/
  chain.py                   stellar-sdk 17 wrapper: reads (simulate), writes (simulate→sign→submit), deploy, events
  service.py                 application layer: validation, off-chain notes, tx ledger, state decoration
  web.py                     Flask dashboard + JSON API
  templates/ static/         single-page dashboard (vanilla JS, no build step)
  cli.py                     `agentpay init | demo | serve | status | verify | accounts`
  demo.py                    scripted 8-job Testnet scenario → evidence/testnet_run.json
tests/                       39 offline unit tests (pytest) + opt-in live testnet integration test
evidence/testnet_run.json    recorded run: contract id, 24 tx hashes + RPC/Horizon verification
docs/                        CONTRACT.md (contract reference), ARCHITECTURE.md (system design)
```

More detail: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/CONTRACT.md`](docs/CONTRACT.md).

## How to run

### Prerequisites

* Rust ≥ 1.84 with the `wasm32v1-none` target and **stellar-cli v30+** (`stellar contract build` is required by soroban-sdk 30 to produce the shaken spec).
  ```bash
  rustup target add wasm32v1-none
  cargo install --locked stellar-cli --features opt   # or download a release binary
  ```
* Python 3.10+ (tested on 3.12). No Node.js needed.

### 1. Build the contract

```bash
cd contracts/agentpay-escrow
stellar contract build
cd ../..
# -> contracts/agentpay-escrow/target/wasm32v1-none/release/agentpay_escrow.wasm
```

### 2. Install the Python app

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

### 3. Deploy your own instance on Stellar Testnet (takes ~20 s)

```bash
agentpay init
```

This generates three **testnet-only** demo keypairs (client, agent, arbiter) into `var/demo-keys.json` (git-ignored, `chmod 600`), funds them with Friendbot, uploads the WASM, instantiates the contract with the arbiter as constructor argument, and writes `var/deployment.json`. No secrets are needed or stored in the repo.

> Prefer the already-deployed instance? Copy `var/deployment.json` from the demo environment or run `export AGENTPAY_CONTRACT_ID=CAAXEP5O…` — reads work without keys; writes need the corresponding signer keys.

### 4. Run the full testnet scenario (≈ 2.5 min, real transactions)

```bash
agentpay demo
```

Runs 8 jobs through every path (approve, optimistic claim, expired refund, dispute→agent, dispute→client, plus live Open / Delivered / Disputed states) and writes `evidence/testnet_run.json` with every tx hash verified on Soroban RPC + Horizon.

### 5. Start the dashboard

```bash
agentpay serve            # http://127.0.0.1:5000
```

The dashboard reads everything from chain state (`get_stats`, `list_jobs`, `get_events`, SAC balance) and lets you click through the whole lifecycle with the demo keys: create a job, submit a delivery, approve, dispute, resolve, claim, refund. Every action returns a Stellar Expert link.

### 6. Verify

```bash
agentpay verify --write           # re-check every tx hash in evidence/testnet_run.json via RPC + Horizon
pytest                            # 39 fast unit tests (in-memory fake chain mirroring the contract)
AGENTPAY_RUN_TESTNET=1 pytest     # + 3 live integration tests against the recorded testnet evidence
cd contracts/agentpay-escrow && cargo test   # 21 Rust unit tests against soroban-sdk testutils
```

## Contract API (summary)

| Function | Auth | Description |
|---|---|---|
| `__constructor(arbiter)` | — | Sets the dispute arbiter, seeds counters. |
| `create_job(client, agent, token, amount, spec_hash, deadline, review_window) -> u64` | client | Transfers `amount` of `token` into escrow; stores the job; emits `created`. |
| `submit_delivery(agent, job_id, proof_hash)` | agent | Before deadline, binds the deliverable proof; emits `delivered`. |
| `approve(client, job_id)` | client | Pays the agent immediately; emits `paid`. |
| `claim_after_review(job_id)` | none | After `delivered_at + review_window` anyone can pay the agent; emits `auto_paid`. |
| `dispute(client, job_id, reason_hash)` | client | Inside the review window, freezes settlement for arbitration; emits `disputed`. |
| `resolve_dispute(arbiter, job_id, release_to_agent)` | arbiter | Pays the agent or refunds the client; emits `resolved`. |
| `refund_expired(job_id)` | none | After the deadline on an undelivered job, returns funds to the client; emits `refunded`. |
| `get_job`, `get_stats`, `get_arbiter`, `job_count`, `list_jobs` | — | Read-only views. |

Full reference including storage layout, errors (1–13), events and invariants: [`docs/CONTRACT.md`](docs/CONTRACT.md).

### JSON API (used by the dashboard)

| Method & path | Body | Result |
|---|---|---|
| `GET /api/state` | — | stats, jobs (with spec text, countdowns, action flags, tx links), events, accounts, locked balance |
| `POST /api/jobs` | `{spec, amount_xlm, deadline_minutes, review_seconds}` | creates job → `{job_id, tx, job}` |
| `POST /api/jobs/:id/deliver` | `{note}` | agent submits `SHA-256(note)` |
| `POST /api/jobs/:id/approve` | `{}` | client pays agent |
| `POST /api/jobs/:id/dispute` | `{reason}` | client opens dispute |
| `POST /api/jobs/:id/resolve` | `{release_to_agent}` | arbiter decides |
| `POST /api/jobs/:id/claim` | `{}` | anyone triggers optimistic release |
| `POST /api/jobs/:id/refund` | `{}` | anyone refunds an expired job |

Contract errors are mapped to readable messages (e.g. `ReviewWindowActive`: “The client review window is still open.”).

## Design decisions & security notes

* **Checks-effects-interactions**: job status and stats are persisted before any token transfer; all state-changing functions with open access (`claim_after_review`, `refund_expired`) can only send funds to the predetermined counterparty.
* **Authorization**: `require_auth()` on every party action, plus explicit role checks (`NotJobParty`, `NotArbiter`). Arbiter cannot be the client or agent; client cannot be the agent.
* **Storage TTL**: instance and job entries are bumped on every touch (30-day bump), so month-long jobs stay live.
* **Input validation**: non-zero amount, future deadline, review window 1 s–30 days, non-zero hash commitments, distinct parties.
* **Replay / double-settlement**: each transition checks `status`, so a job pays out at most once.
* **What is *not* trustless (honest scope)**: dispute resolution is a single arbiter key. That is the intended design for a hackathon MVP; a production deployment would point `arbiter` at a multisig or a commit-reveal jury contract. The task text, deliverable note and dispute reason are stored off-chain (only hashes on-chain) — losing them loses readability of the commitment, not the funds. Demo keys live in `var/` and are testnet-only.
* **Platform note**: Soroban transactions cannot carry Stellar memos, so the "receipt" is the structured contract event + transaction hash (contract event data includes the proof hash and ledger timestamp).

## License

MIT — see [`LICENSE`](LICENSE).
