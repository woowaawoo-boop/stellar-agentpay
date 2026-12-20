# AgentPay Escrow — Contract Reference

Source: [`contracts/agentpay-escrow/src/lib.rs`](../contracts/agentpay-escrow/src/lib.rs) · Tests: [`src/test.rs`](../contracts/agentpay-escrow/src/test.rs)
SDK: `soroban-sdk = "30.1.0"` · Rust edition 2021 · wasm target `wasm32v1-none` · built with `stellar contract build` (stellar-cli 30.x, spec shaking on)

**Deployed testnet instance:** `CAAXEP5O72PMC6OSHMC6JFCW4XPMB2KFU6QAUJGEOC2CX3JKY6TEAGRU`
**WASM hash:** `738dd23613cca96cd878e24735163890fe1d431dfbb728f15b151f49540d2506` (13,393 bytes optimized; original 15,392)
**Exported functions (13):** `__constructor`, `create_job`, `submit_delivery`, `approve`, `claim_after_review`, `dispute`, `resolve_dispute`, `refund_expired`, `get_job`, `get_stats`, `get_arbiter`, `job_count`, `list_jobs`

## State machine

| Status | Meaning | Allowed next transitions |
|---|---|---|
| `Open` (0) | Funded, awaiting delivery | `submit_delivery` → `Delivered` (agent, `now <= deadline`); `refund_expired` → `Refunded` (anyone, `now > deadline`) |
| `Delivered` (1) | Proof submitted, client review window running | `approve` → `Completed` (client, any time); `dispute` → `Disputed` (client, `now < delivered_at + review_window`); `claim_after_review` → `Completed` (anyone, `now >= delivered_at + review_window`) |
| `Disputed` (4) | Escrow frozen for arbitration | `resolve_dispute(true)` → `Completed`; `resolve_dispute(false)` → `Refunded` (arbiter only) |
| `Completed` (2) | Paid to the agent | terminal |
| `Refunded` (3) | Returned to the client | terminal |

The client can approve **after** the original deadline as long as the job is `Delivered` and not disputed; the agent delivered in time so the funds remain theirs unless a valid dispute says otherwise.

## Types

```rust
pub enum JobStatus { Open = 0, Delivered = 1, Completed = 2, Refunded = 3, Disputed = 4 }

pub struct Job {
    pub id: u64,
    pub client: Address,
    pub agent: Address,
    pub token: Address,              // Stellar Asset Contract address (e.g. native XLM SAC)
    pub amount: i128,                // stroops (1 XLM = 10_000_000)
    pub spec_hash: BytesN<32>,       // SHA-256 of the task specification (off-chain text)
    pub proof_hash: BytesN<32>,      // SHA-256 of the deliverable proof (zero before delivery)
    pub dispute_hash: BytesN<32>,    // SHA-256 of the dispute reason (zero if none)
    pub deadline: u64,               // unix seconds; agent must deliver by this ledger time
    pub review_window: u64,          // seconds after delivery during which the client may approve/dispute
    pub created_at: u64,
    pub delivered_at: u64,           // 0 until delivered
    pub status: JobStatus,
}

pub struct Stats {
    pub total_jobs: u64, pub completed: u64, pub refunded: u64, pub disputed: u64,
    pub total_volume: i128, pub total_released: i128,
}
```

### Storage layout

| Key | Storage | Value |
|---|---|---|
| `DataKey::Arbiter` | instance | `Address` |
| `DataKey::NextJobId` | instance | `u64` (starts at 1) |
| `DataKey::Stats` | instance | `Stats` |
| `DataKey::Job(u64)` | persistent | `Job` |

TTL: instance and every touched job entry are extended with threshold 17,280 ledgers (~1 day) and extend-to 518,400 ledgers (~30 days) on each interaction.

## Entry points

### `__constructor(env, arbiter: Address)`
Sets the arbiter and seeds `NextJobId = 1` and zeroed stats. Called atomically by the deploy transaction (`create_contract` with constructor args).

### `create_job(env, client, agent, token, amount, spec_hash, deadline, review_window) -> Result<u64, Error>`
* Auth: `client.require_auth()`.
* Validations (in order): `amount > 0` (`InvalidAmount`), `deadline > now` (`InvalidDeadline`), `0 < review_window <= 30 days` (`InvalidReviewWindow`), `spec_hash != 0` (`InvalidProof`), `client != agent != arbiter != client` (`InvalidParties`).
* Effects: increments `NextJobId`, stores `Job { status: Open, ... }`, updates `Stats.total_jobs` / `total_volume`.
* Interaction: `token.transfer(client → contract, amount)`.
* Event: `("job", "created")`.

### `submit_delivery(env, agent, job_id, proof_hash) -> Result<(), Error>`
* Auth: `agent.require_auth()`; must equal `job.agent` (`NotJobParty`).
* Requires `status == Open` (`InvalidState`), `now <= deadline` (`DeadlinePassed`), `proof_hash != 0` (`InvalidProof`).
* Effects: stores `proof_hash`, `delivered_at = now`, `status = Delivered`.
* Event: `("job", "delivered")`.

### `approve(env, client, job_id) -> Result<(), Error>`
* Auth: `client.require_auth()`; must equal `job.client` (`NotJobParty`). Requires `status == Delivered` (`InvalidState`).
* Effects: `status = Completed`, stats `completed += 1`, `total_released += amount`.
* Interaction: `token.transfer(contract → agent, amount)`.
* Event: `("job", "paid")`.

### `claim_after_review(env, job_id) -> Result<(), Error>`
* No auth: anyone may trigger optimistic settlement (agent, keeper, cron).
* Requires `status == Delivered` (`InvalidState`) and `now >= delivered_at + review_window` (`ReviewWindowActive`).
* Effects/stats/interaction identical to `approve`, funds always go to `job.agent`.
* Event: `("job", "auto_paid")`.

### `dispute(env, client, job_id, reason_hash) -> Result<(), Error>`
* Auth: `client.require_auth()`; must equal `job.client`.
* Requires `status == Delivered` (`InvalidState`), `now < delivered_at + review_window` (`ReviewWindowClosed`), `reason_hash != 0` (`InvalidProof`).
* Effects: stores `dispute_hash`, `status = Disputed`, stats `disputed += 1`.
* Event: `("job", "disputed")`.

### `resolve_dispute(env, arbiter, job_id, release_to_agent: bool) -> Result<(), Error>`
* Auth: `arbiter.require_auth()`; must equal stored `Arbiter` (`NotArbiter`). Requires `status == Disputed` (`InvalidState`).
* `release_to_agent = true`: `status = Completed`, stats `completed += 1`, `total_released += amount`, transfer to agent.
* `release_to_agent = false`: `status = Refunded`, stats `refunded += 1`, transfer to client.
* Event: `("job", "resolved")`.

### `refund_expired(env, job_id) -> Result<(), Error>`
* No auth: anyone may trigger; funds always go to `job.client`.
* Requires `status == Open` (`InvalidState`) and `now > deadline` (`DeadlineNotPassed`).
* Effects: `status = Refunded`, stats `refunded += 1`, transfer to client.
* Event: `("job", "refunded")`.

### Views
* `get_job(job_id) -> Result<Job, Error>` (`JobNotFound`)
* `get_stats() -> Stats`
* `get_arbiter() -> Address`
* `job_count() -> u64`
* `list_jobs(start: u64, limit: u64) -> Vec<Job>` — ids are 1-based; `limit` capped at 50; missing ids are skipped.

## Errors

| Code | Name | When |
|---:|---|---|
| 1 | `InvalidAmount` | `amount <= 0` |
| 2 | `InvalidDeadline` | `deadline <= now` |
| 3 | `InvalidReviewWindow` | `review_window == 0` or `> 2,592,000` |
| 4 | `InvalidParties` | client == agent, or either equals the arbiter |
| 5 | `InvalidProof` | zero `spec_hash`, `proof_hash` or `reason_hash` |
| 6 | `JobNotFound` | unknown job id |
| 7 | `NotJobParty` | signer is not the job's client/agent for this action |
| 8 | `InvalidState` | wrong status for the action |
| 9 | `DeadlinePassed` | delivery submitted after deadline |
| 10 | `DeadlineNotPassed` | refund attempted before or at the deadline |
| 11 | `ReviewWindowActive` | optimistic claim attempted too early |
| 12 | `ReviewWindowClosed` | dispute attempted after the review window |
| 13 | `NotArbiter` | `resolve_dispute` signer is not the arbiter |

The Python client maps these codes to plain-English messages (`src/agentpay/scvals.py: ERROR_NAMES`, `ERROR_MESSAGES`).

## Events

Every transition publishes one `#[contractevent]` value:

* **Topics:** `("job", <action>)` where action ∈ `created | delivered | paid | auto_paid | disputed | resolved | refunded` (SCVal symbols; filterable with `getEvents` topic matcher `[base64("job"), "*"]`).
* **Data (map):**

| Field | Type | Notes |
|---|---|---|
| `job_id` | u64 | |
| `client`, `agent` | Address | |
| `token` | Address | SAC contract |
| `amount` | i128 | stroops |
| `status` | JobStatus (u32) | status **after** the transition |
| `proof_hash` | BytesN<32> | deliverable commitment at event time |
| `timestamp` | u64 | ledger timestamp |

`resolve_dispute` emits `resolved` and the data's `status` distinguishes `Completed` (2) vs `Refunded` (3); the Python normalizer exposes it as `status: "Completed" | "Refunded"`.

## Invariants & security properties

1. **Single payout.** Each job transitions out of a payable state exactly once; double `approve`, double claim or pay-then-refund are impossible (`InvalidState`).
2. **Checks-effects-interactions.** Status, stats and job data are written before `token.transfer`, so a malicious token contract cannot re-enter into a second payout.
3. **Fund routing is fixed.** The recipient of every transfer is derived from stored job fields, never from a caller-supplied address.
4. **Escrow solvency.** Contract SAC balance equals the sum of amounts of jobs in `Open`, `Delivered`, `Disputed` (asserted in the demo: 3.8 XLM locked for jobs 0.9 + 1.1 + 1.8 XLM, and at the end of the settlement jobs 0 locked).
5. **Deadline / window boundaries.** Delivery is allowed on the deadline second (`now == deadline`); refund requires `now > deadline`; claim is allowed at `now == delivered_at + review_window`; dispute requires `now < delivered_at + review_window`. No gap and no overlap between dispute and optimistic release.
6. **Role separation.** The arbiter cannot be the client or the agent; the client cannot be the agent.

## Rust unit tests (`src/test.rs`, 21 tests)

Constructor state, job creation and fund locking, happy-path approval, approve-before-delivery, double approve, delivery after deadline, delivery on the deadline second, wrong agent, zero proof, optimistic release timing, expired refund, refund blocked after delivery, dispute→client, dispute→agent, dispute after window, arbiter-only resolution, resolve without dispute, input validation (amount/deadline/review window/parties/zero spec), unknown job errors, list pagination, and a full four-job lifecycle checking stats and balances.

Run: `cd contracts/agentpay-escrow && cargo test`
