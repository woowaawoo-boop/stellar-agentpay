# DoraHacks Submission — Stellar Hacks: Full Orbit

> Copy-paste ready for DoraHacks. Repository published at `https://github.com/woowaawoo-boop/stellar-agentpay` (public).
> Suggested DoraHacks categories/tags: **AI Agents · Payments · Soroban · DeFi · Stellar**

---

## Project name

**AgentPay — Optimistic Micro-Escrow for AI-Agent Work on Stellar**

## One-line description (tagline)

Hire an AI agent without trusting it: Soroban escrow locks XLM against a task commitment, pays the agent automatically after a review window, and lets a neutral arbiter settle disputes.

## GitHub repository

`https://github.com/woowaawoo-boop/stellar-agentpay`

## Live demo / contract

* **Stellar Testnet contract:** `CAAXEP5O72PMC6OSHMC6JFCW4XPMB2KFU6QAUJGEOC2CX3JKY6TEAGRU`
  https://stellar.expert/explorer/testnet/contract/CAAXEP5O72PMC6OSHMC6JFCW4XPMB2KFU6QAUJGEOC2CX3JKY6TEAGRU
* **Dashboard (run locally with `agentpay serve`):** Flask web app reading live contract state, with a clickable full lifecycle. Screenshot in the repo: `demo-screenshot.png`.
* **Demo video:** optional / not included — the 2.5-minute `agentpay demo` command reproduces every transaction shown below.

---

## Detailed description

### The problem

AI agents now have wallets: x402 and MPP payments went live on Stellar, and agents are being paid per API call. But agent *work* is not an API call. When a buyer hires an agent for a small task — translate 120 sentences, extract invoices, generate 5 images, scrape a pricing table — two risks remain unsolved:

* **The buyer's risk:** paying up front and getting an incomplete or off-spec deliverable.
* **The agent's risk:** delivering the work and never getting paid because the client vanished or "forgot" to approve.

For $0.50–$5 jobs, chargebacks, invoices and human arbitration cost more than the job itself. That is exactly the gap a micro-escrow with *optimistic* settlement fills.

### What AgentPay does

AgentPay is a compact Soroban contract (`agentpay-escrow`, 13 exported functions) plus a Python client, CLI and live dashboard that implement the full escrow lifecycle for machine-to-machine work:

1. **Create** — the client locks XLM (any SAC token works) against a SHA-256 commitment of the task spec and sets a delivery deadline and a review window.
2. **Deliver** — the agent posts a SHA-256 commitment of the deliverable before the deadline.
3. **Settle optimistically** — the client can approve immediately to pay the agent. If the client does nothing, **anyone** (the agent, a keeper, a cron job) can release the escrowed funds to the agent once the review window elapses. No deadlock, no support ticket.
4. **Dispute** — inside the review window the client can freeze settlement and hand the decision to a neutral arbiter, who releases to the agent or refunds the client.
5. **Refund** — if the agent never delivers before the deadline, anyone can return the funds to the client.
6. **Receipts** — every transition emits a structured `("job", <action>)` contract event carrying job id, parties, amount, status, proof hash and ledger timestamp, so the whole history is reconstructable from chain data.

The dashboard reads everything from the chain (`get_stats`, `list_jobs`, `get_events`, SAC balance) and signs testnet transactions with locally generated demo keys, so a judge can click through every state without installing a wallet. The CLI reproduces an 8-job scenario end-to-end in one command.

### What is working (all verified on Stellar Testnet)

* **Contract deployed** with constructor-configured arbiter: `CAAXEP5O72PMC6OSHMC6JFCW4XPMB2KFU6QAUJGEOC2CX3JKY6TEAGRU` (WASM hash `738dd236…2506`, 13,393 bytes, Soroban Protocol 30, soroban-sdk 30.1.0, built with `stellar contract build`).
* **Every settlement path executed on-chain** — 24 transactions, all `SUCCESS` on Soroban RPC and Horizon, recorded in `evidence/testnet_run.json`:
  * Happy path (approve → agent paid): job #1, 1.5 XLM
  * Optimistic auto-release after a 12 s review window: job #3, 0.75 XLM
  * Expired job refunded to client: job #2, 0.5 XLM
  * Dispute resolved for the agent: job #4, 1.25 XLM
  * Dispute resolved for the client: job #5, 0.6 XLM
  * Three live states left on-chain for inspection: Open (#6), Delivered (#7), Disputed (#8)
* **Final on-chain stats:** 8 jobs · 3 completed · 2 refunded · 3 disputes · 8.4 XLM total volume · 3.5 XLM released · 3.8 XLM locked in escrow (exactly the sum of the three live jobs).
* **Dashboard** (Flask + vanilla JS, no build step): stats, job cards for every state, countdowns, per-job tx receipts with Stellar Expert links, event feed, demo accounts, create-job form and one-click lifecycle actions.
* **CLI:** `agentpay init` (generate testnet keys, Friendbot funding, deploy), `agentpay demo` (8-job scenario), `agentpay serve` (dashboard), `agentpay verify` (re-verify every tx via RPC + Horizon), `agentpay status`, `agentpay accounts`.
* **Tests:** 39 offline Python tests (service layer + HTTP API + SCVal/event decoding against an in-memory chain that mirrors the contract's state machine), 3 opt-in live integration tests against the recorded testnet evidence, and 21 Rust unit tests in the contract crate using soroban-sdk testutils.

### Verified testnet transactions

| Step | Job | Tx hash |
|---|---|---|
| Upload WASM | — | `ce7d7a950d9f66fb0de7dc15a024aa0a624d2048a7765adaa07eb3de4469f4b2` |
| Deploy (constructor: arbiter) | — | `4fa228c65754113a4d1c036e4aa11425cc63358aaad1f4f9d644701ecc434670` |
| create_job | #1 | `9c6ae05a8b2ab8ccd7055743d4f80bebd542ca7b74df4350242e9cdb5209bfc0` |
| submit_delivery | #1 | `01bfed8c6b9f82d80d2824a3834ca1778d73831373aab24429fee112fd958d17` |
| approve → paid | #1 | `01fa0e4c8fd084afda82fd9865579ecd6f8f58c3abf9f7b35eb7968b2b3c83c5` |
| create_job | #3 | `fa45fb9e2f822366c2657da88fa990e87158c573949c1f514da2a13d10946a35` |
| submit_delivery | #3 | `d2d1fcc87fb5ebaf0666a784da76610b05b8ebf9d71abd25dbdf53d28b070215` |
| claim_after_review → auto_paid | #3 | `de2ae7f046bba16ef27e44fae3ffa437bf841f74b2e8fbb1b3d62756855fecd3` |
| create_job | #2 | `be69346e48c28715034ce88abde3a9f4cb085dae9efd7db505da9941f1dd4531` |
| refund_expired | #2 | `81fc417c79a89ef5b02c9f35bb8921adb94820cc35c89ddd3472c6014e10fbd9` |
| create_job | #4 | `528f18b97cae925cbbffe2bff407312e80fbd062570dd5755844c8fb4eedea4a` |
| submit_delivery | #4 | `c14d214998a6c17bee2bf63d0f1c9d80ab83a89871ea04047a79ed7f3d834c00` |
| dispute | #4 | `da5cc7fa5b31403768309f6e56a268e673325c17c555ff65ef618e3d73f08c63` |
| resolve_dispute(release=true) | #4 | `06b8395d5127c27eafa09dfc084b5b5f7a644759c64d6a76f0866c6d13878252` |
| create_job | #5 | `512859012644455fa7406fb4c875f64d5e08db3eadf4309f55d3a281d3452825` |
| submit_delivery | #5 | `988d85be7a70f8a7c61b48f45db955136f332d1a92fbbcf71f8c580f1d5eb93f` |
| dispute | #5 | `27748958bc5ec877f6349dd5c93ce4e637e843f0aef8fef0738aa5e67752556a` |
| resolve_dispute(release=false) | #5 | `cbd1d9687a96239a233aa2a8ba208a83136b9153f2d430a17baac3d82814e265` |
| create_job (live Open) | #6 | `455b64c63dd9844da41b4b8d65ad269399a7fdaa60915a97744cfe101600e7c4` |
| create_job (live Delivered) | #7 | `7944828474bacada5d6dfe8ef53c1370242168e5b7136bda4caa61840ce379c1` |
| submit_delivery | #7 | `7579291fc2bbce3c6ed6f0dfec2cc3bd90b3821d263fd3d8ab5a64f1d1872105` |
| create_job (live Disputed) | #8 | `a35847c808a1bcac89095f882f11d8ee67915a1f66fa03728496fd3f56ee64fc` |
| submit_delivery | #8 | `b512c6d2de4b52522e2cbaafab42bef997de2c2c697a5b97b1988bfcbb7237f4` |
| dispute | #8 | `3b73d1f16bd939c4afb5d6ebf7d6c4fd6e96899f6028e8632bc2866a0382fb1d` |

Look up any hash at `https://stellar.expert/explorer/testnet/tx/<hash>`, or re-verify the entire set yourself:

```bash
agentpay verify --write
# 24 transactions checked · all successful: True
```

### How it is built

* **Contract:** Rust / `soroban-sdk 30.1.0`, deployed WASM 13.3 KB. Storage: instance keys for arbiter, next job id and stats; persistent `Job(id)` entries bumped to a 30-day TTL. Checks-effects-interactions on every transfer, `require_auth()` on every party action plus explicit role checks; error enum with 13 specific codes. 21 unit tests with `soroban-env-host` testutils.
* **Client/app:** Python 3 (`stellar-sdk 17`, Flask). Reads use transaction simulation; writes use `AssembledTransaction` (simulate → assemble → sign → submit → poll). Contract errors are decoded from `Error(Contract, #N)` into human-readable messages. Base fee paid in XLM; amounts are handled in stroops with `Decimal` parsing.
* **Why Soroban:** the optimistic release, dispute freeze and timeout refund must be enforced by the same code that holds the funds, and must be observable by any keeper. Soroban events with topics give a cheap, indexable receipt log. Classic Stellar primitives (claimable balances) cannot express the delivered → review → dispute state machine with a neutral arbiter.

### Honest scope and limitations

* **Arbiter is a single key** in this MVP (configured in the constructor). In production it would be a multisig or a decentralized dispute panel. The contract interface does not change for that upgrade.
* **Off-chain text.** Specs, deliverable notes and dispute reasons are stored by the app; the chain stores only their SHA-256 commitments. Losing the off-chain notes loses readability, not funds.
* **Demo keys are testnet-only**, generated locally into `var/demo-keys.json` (git-ignored, `chmod 600`); nothing secret is in the repository.
* **No fees, no up-front payment, no mainnet deployment** yet — deliberately out of scope for a testnet MVP.
* Soroban transactions cannot carry Stellar memos, so receipts are contract events + tx hashes rather than memos.

### What's next

1. Wire real x402 / MPP agent clients so an agent can automatically create, deliver and claim jobs from its own wallet.
2. Multisig / optimistic-oracle arbiter module; reputation counters per agent address derived from settled job events.
3. Mainnet deployment with USDC/EURC and a hosted dashboard + indexer.
4. Optional: "milestone" jobs with multiple review windows for larger tasks.

---

## How to run (summary)

```bash
# 1. build contract (needs Rust >= 1.84 + wasm32v1-none + stellar-cli v30+)
cd contracts/agentpay-escrow && stellar contract build && cd ../..

# 2. install app
pip install -e ".[dev]"

# 3. deploy your own testnet instance (keys + Friendbot + WASM upload + create)
agentpay init

# 4. run the full 8-job testnet scenario (~2.5 min, real txs) and write evidence
agentpay demo

# 5. open the dashboard at http://127.0.0.1:5000
agentpay serve
```

Full instructions, contract API and design notes are in `README.md`, `docs/CONTRACT.md` and `docs/ARCHITECTURE.md`.

---

## Korean checklist for submission (성필 님용)

1. (완료) GitHub에 public 저장소 `woowaawoo-boop/stellar-agentpay`를 만들고 이 폴더(`documents/stellar-hacks-full-orbit/`) 내용을 올렸습니다. (`var/`, `target/`, `.env`는 `.gitignore`로 제외되어 있습니다.)
2. (완료) 저장소 주소를 `https://github.com/woowaawoo-boop/stellar-agentpay`로 확정했습니다.
3. (남은 일) DoraHacks `Submit Build`에서 프로젝트명·한 줄 소개·상세 설명을 붙여넣고, GitHub 링크와 Contract ID(`CAAXEP5O…TEAGRU`) 및 대표 TX 해시를 입력합니다.
