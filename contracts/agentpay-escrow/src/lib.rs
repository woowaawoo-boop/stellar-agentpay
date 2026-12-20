#![no_std]
//! AgentPay — optimistic micro-escrow for AI-agent work on Stellar.
//!
//! A client locks a token amount for an agent against a task commitment
//! (`spec_hash`). The agent delivers by posting a `proof_hash` before the
//! deadline. From there the settlement is *optimistic*:
//!
//! * the client can approve immediately  -> agent is paid,
//! * if the client does nothing, anyone can release the funds to the agent once
//!   the review window has elapsed,
//! * if the client disputes inside the review window, a neutral arbiter decides,
//! * if the agent never delivers before the deadline, anyone can refund the client.
//!
//! Every state transition emits a `("job", <action>)` contract event carrying the
//! full receipt (job id, parties, amount, proof hash, status, ledger time), so
//! indexers and dashboards can reconstruct the entire history from chain data.

use soroban_sdk::{
    contract, contracterror, contractevent, contractimpl, contracttype, symbol_short, token,
    Address, BytesN, Env, Symbol, Vec,
};

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

/// ~1 day of ledgers (5 second close time).
const DAY_IN_LEDGERS: u32 = 17_280;
/// Extend stored entries so they outlive a month-long job.
const BUMP_AMOUNT: u32 = 30 * DAY_IN_LEDGERS;
const LIFETIME_THRESHOLD: u32 = DAY_IN_LEDGERS;

/// Upper bound for the client review window (30 days, seconds).
pub const MAX_REVIEW_WINDOW: u64 = 30 * 24 * 60 * 60;

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

#[contracterror]
#[derive(Copy, Clone, Debug, Eq, PartialEq, PartialOrd, Ord)]
#[repr(u32)]
pub enum Error {
    InvalidAmount = 1,
    InvalidDeadline = 2,
    InvalidReviewWindow = 3,
    InvalidParties = 4,
    InvalidProof = 5,
    JobNotFound = 6,
    NotJobParty = 7,
    InvalidState = 8,
    DeadlinePassed = 9,
    DeadlineNotPassed = 10,
    ReviewWindowActive = 11,
    ReviewWindowClosed = 12,
    NotArbiter = 13,
}

#[contracttype]
#[derive(Copy, Clone, Debug, Eq, PartialEq)]
pub enum JobStatus {
    /// Funded and awaiting delivery.
    Open = 0,
    /// Deliverable submitted, inside the client review window.
    Delivered = 1,
    /// Paid to the agent (approval, optimistic release, or arbitration).
    Completed = 2,
    /// Returned to the client (expired job or arbitration).
    Refunded = 3,
    /// Client disputed within the review window; awaiting the arbiter.
    Disputed = 4,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Job {
    pub id: u64,
    pub client: Address,
    pub agent: Address,
    pub token: Address,
    pub amount: i128,
    /// Commitment (SHA-256) to the task specification held off-chain.
    pub spec_hash: BytesN<32>,
    /// Commitment (SHA-256) to the deliverable submitted by the agent.
    pub proof_hash: BytesN<32>,
    /// Commitment to the dispute reason supplied by the client (zero if none).
    pub dispute_hash: BytesN<32>,
    /// Unix seconds by which the agent must submit delivery.
    pub deadline: u64,
    /// Seconds the client has, after delivery, to approve or dispute.
    pub review_window: u64,
    pub created_at: u64,
    pub delivered_at: u64,
    pub status: JobStatus,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Stats {
    pub total_jobs: u64,
    pub completed: u64,
    pub refunded: u64,
    pub disputed: u64,
    pub total_volume: i128,
    pub total_released: i128,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum DataKey {
    Arbiter,
    NextJobId,
    Stats,
    Job(u64),
}

/// Payload of every contract event. Topics are `("job", <action>)`; the
/// remaining fields are published as a named data map.
#[contractevent(topics = ["job"])]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct JobEvent {
    #[topic]
    pub action: Symbol,
    pub job_id: u64,
    pub client: Address,
    pub agent: Address,
    pub token: Address,
    pub amount: i128,
    pub status: JobStatus,
    pub proof_hash: BytesN<32>,
    pub timestamp: u64,
}

fn zero_hash(env: &Env) -> BytesN<32> {
    BytesN::from_array(env, &[0u8; 32])
}

fn publish(env: &Env, action: Symbol, job: &Job) {
    JobEvent {
        action,
        job_id: job.id,
        client: job.client.clone(),
        agent: job.agent.clone(),
        token: job.token.clone(),
        amount: job.amount,
        status: job.status,
        proof_hash: job.proof_hash.clone(),
        timestamp: env.ledger().timestamp(),
    }
    .publish(env);
}

// ---------------------------------------------------------------------------
// Contract
// ---------------------------------------------------------------------------

#[contract]
pub struct AgentPayEscrow;

#[contractimpl]
impl AgentPayEscrow {
    /// Sets the neutral arbiter that resolves disputes and seeds the counters.
    /// `arbiter` must be a different account from the demo clients/agents.
    pub fn __constructor(env: Env, arbiter: Address) {
        env.storage().instance().set(&DataKey::Arbiter, &arbiter);
        env.storage().instance().set(&DataKey::NextJobId, &1u64);
        env.storage().instance().set(
            &DataKey::Stats,
            &Stats {
                total_jobs: 0,
                completed: 0,
                refunded: 0,
                disputed: 0,
                total_volume: 0,
                total_released: 0,
            },
        );
        env.storage()
            .instance()
            .extend_ttl(LIFETIME_THRESHOLD, BUMP_AMOUNT);
    }

    /// Creates a funded escrow job and returns its id.
    ///
    /// Escrows `amount` of `token` from `client` to this contract. The agent must
    /// deliver a proof before `deadline` (unix seconds). After delivery the client
    /// has `review_window` seconds to approve or dispute.
    pub fn create_job(
        env: Env,
        client: Address,
        agent: Address,
        token: Address,
        amount: i128,
        spec_hash: BytesN<32>,
        deadline: u64,
        review_window: u64,
    ) -> Result<u64, Error> {
        client.require_auth();

        if amount <= 0 {
            return Err(Error::InvalidAmount);
        }
        let now = env.ledger().timestamp();
        if deadline <= now {
            return Err(Error::InvalidDeadline);
        }
        if review_window == 0 || review_window > MAX_REVIEW_WINDOW {
            return Err(Error::InvalidReviewWindow);
        }
        if spec_hash == zero_hash(&env) {
            return Err(Error::InvalidProof);
        }

        let arbiter: Address = env.storage().instance().get(&DataKey::Arbiter).unwrap();
        if client == agent || client == arbiter || agent == arbiter {
            return Err(Error::InvalidParties);
        }

        let id: u64 = env.storage().instance().get(&DataKey::NextJobId).unwrap();
        env.storage().instance().set(&DataKey::NextJobId, &(id + 1));

        let job = Job {
            id,
            client: client.clone(),
            agent: agent.clone(),
            token: token.clone(),
            amount,
            spec_hash,
            proof_hash: zero_hash(&env),
            dispute_hash: zero_hash(&env),
            deadline,
            review_window,
            created_at: now,
            delivered_at: 0,
            status: JobStatus::Open,
        };

        // Effects before interactions: persist state, then move funds in.
        Self::save_job(&env, &job);
        Self::bump_stats(&env, |s| {
            s.total_jobs += 1;
            s.total_volume += amount;
        });

        token::TokenClient::new(&env, &token).transfer(
            &client,
            &env.current_contract_address(),
            &amount,
        );

        publish(&env, symbol_short!("created"), &job);
        Ok(id)
    }

    /// Agent submits the deliverable commitment before the deadline.
    pub fn submit_delivery(
        env: Env,
        agent: Address,
        job_id: u64,
        proof_hash: BytesN<32>,
    ) -> Result<(), Error> {
        agent.require_auth();

        let mut job = Self::load_job(&env, job_id)?;
        if job.agent != agent {
            return Err(Error::NotJobParty);
        }
        if job.status != JobStatus::Open {
            return Err(Error::InvalidState);
        }
        let now = env.ledger().timestamp();
        if now > job.deadline {
            return Err(Error::DeadlinePassed);
        }
        if proof_hash == zero_hash(&env) {
            return Err(Error::InvalidProof);
        }

        job.proof_hash = proof_hash;
        job.delivered_at = now;
        job.status = JobStatus::Delivered;
        Self::save_job(&env, &job);

        publish(&env, symbol_short!("delivered"), &job);
        Ok(())
    }

    /// Client approves a delivered job: the escrowed amount is paid to the agent.
    pub fn approve(env: Env, client: Address, job_id: u64) -> Result<(), Error> {
        client.require_auth();

        let mut job = Self::load_job(&env, job_id)?;
        if job.client != client {
            return Err(Error::NotJobParty);
        }
        if job.status != JobStatus::Delivered {
            return Err(Error::InvalidState);
        }

        job.status = JobStatus::Completed;
        Self::save_job(&env, &job);
        Self::bump_stats(&env, |s| {
            s.completed += 1;
            s.total_released += job.amount;
        });

        // Interaction last (checks-effects-interactions).
        token::TokenClient::new(&env, &job.token).transfer(
            &env.current_contract_address(),
            &job.agent,
            &job.amount,
        );

        publish(&env, symbol_short!("paid"), &job);
        Ok(())
    }

    /// Optimistic settlement: once the review window has elapsed without a
    /// client decision, anyone (the agent, a keeper, a cron job) can release
    /// the funds to the agent.
    pub fn claim_after_review(env: Env, job_id: u64) -> Result<(), Error> {
        let mut job = Self::load_job(&env, job_id)?;
        if job.status != JobStatus::Delivered {
            return Err(Error::InvalidState);
        }
        let now = env.ledger().timestamp();
        if now < job.delivered_at + job.review_window {
            return Err(Error::ReviewWindowActive);
        }

        job.status = JobStatus::Completed;
        Self::save_job(&env, &job);
        Self::bump_stats(&env, |s| {
            s.completed += 1;
            s.total_released += job.amount;
        });

        token::TokenClient::new(&env, &job.token).transfer(
            &env.current_contract_address(),
            &job.agent,
            &job.amount,
        );

        publish(&env, symbol_short!("auto_paid"), &job);
        Ok(())
    }

    /// Client disputes a delivered job inside the review window.
    pub fn dispute(
        env: Env,
        client: Address,
        job_id: u64,
        reason_hash: BytesN<32>,
    ) -> Result<(), Error> {
        client.require_auth();

        let mut job = Self::load_job(&env, job_id)?;
        if job.client != client {
            return Err(Error::NotJobParty);
        }
        if job.status != JobStatus::Delivered {
            return Err(Error::InvalidState);
        }
        let now = env.ledger().timestamp();
        if now >= job.delivered_at + job.review_window {
            return Err(Error::ReviewWindowClosed);
        }
        if reason_hash == zero_hash(&env) {
            return Err(Error::InvalidProof);
        }

        job.dispute_hash = reason_hash;
        job.status = JobStatus::Disputed;
        Self::save_job(&env, &job);
        Self::bump_stats(&env, |s| {
            s.disputed += 1;
        });

        publish(&env, symbol_short!("disputed"), &job);
        Ok(())
    }

    /// Arbiter resolves a disputed job. `release_to_agent = true` pays the
    /// agent, `false` refunds the client.
    pub fn resolve_dispute(
        env: Env,
        arbiter: Address,
        job_id: u64,
        release_to_agent: bool,
    ) -> Result<(), Error> {
        arbiter.require_auth();

        let stored_arbiter: Address = env.storage().instance().get(&DataKey::Arbiter).unwrap();
        if arbiter != stored_arbiter {
            return Err(Error::NotArbiter);
        }

        let mut job = Self::load_job(&env, job_id)?;
        if job.status != JobStatus::Disputed {
            return Err(Error::InvalidState);
        }

        let recipient;
        if release_to_agent {
            job.status = JobStatus::Completed;
            recipient = job.agent.clone();
            Self::bump_stats(&env, |s| {
                s.completed += 1;
                s.total_released += job.amount;
            });
        } else {
            job.status = JobStatus::Refunded;
            recipient = job.client.clone();
            Self::bump_stats(&env, |s| {
                s.refunded += 1;
            });
        }
        Self::save_job(&env, &job);

        token::TokenClient::new(&env, &job.token).transfer(
            &env.current_contract_address(),
            &recipient,
            &job.amount,
        );

        publish(&env, symbol_short!("resolved"), &job);
        Ok(())
    }

    /// Refunds the client when the agent never delivered before the deadline.
    /// Anyone can call this after `deadline`; the funds always go to the client.
    pub fn refund_expired(env: Env, job_id: u64) -> Result<(), Error> {
        let mut job = Self::load_job(&env, job_id)?;
        if job.status != JobStatus::Open {
            return Err(Error::InvalidState);
        }
        let now = env.ledger().timestamp();
        if now <= job.deadline {
            return Err(Error::DeadlineNotPassed);
        }

        job.status = JobStatus::Refunded;
        Self::save_job(&env, &job);
        Self::bump_stats(&env, |s| {
            s.refunded += 1;
        });

        token::TokenClient::new(&env, &job.token).transfer(
            &env.current_contract_address(),
            &job.client,
            &job.amount,
        );

        publish(&env, symbol_short!("refunded"), &job);
        Ok(())
    }

    // -----------------------------------------------------------------------
    // Read-only helpers
    // -----------------------------------------------------------------------

    pub fn get_job(env: Env, job_id: u64) -> Result<Job, Error> {
        Self::load_job(&env, job_id)
    }

    pub fn get_stats(env: Env) -> Stats {
        env.storage().instance().get(&DataKey::Stats).unwrap()
    }

    pub fn get_arbiter(env: Env) -> Address {
        env.storage().instance().get(&DataKey::Arbiter).unwrap()
    }

    /// Number of jobs ever created (ids run from 1..=job_count).
    pub fn job_count(env: Env) -> u64 {
        let next: u64 = env.storage().instance().get(&DataKey::NextJobId).unwrap();
        next - 1
    }

    /// Returns up to `limit` jobs starting at id `start` (ids that do not exist
    /// are skipped). `limit` is capped at 50.
    pub fn list_jobs(env: Env, start: u64, limit: u64) -> Vec<Job> {
        let count = Self::job_count(env.clone());
        let mut out = Vec::new(&env);
        let capped = if limit > 50 { 50 } else { limit };
        let mut id = if start == 0 { 1 } else { start };
        let end = id.saturating_add(capped);
        while id <= count && id < end {
            if let Ok(job) = Self::load_job(&env, id) {
                out.push_back(job);
            }
            id += 1;
        }
        out
    }

    // -----------------------------------------------------------------------
    // Internal storage helpers
    // -----------------------------------------------------------------------

    fn load_job(env: &Env, job_id: u64) -> Result<Job, Error> {
        let key = DataKey::Job(job_id);
        let job: Option<Job> = env.storage().persistent().get(&key);
        match job {
            Some(j) => {
                env.storage()
                    .persistent()
                    .extend_ttl(&key, LIFETIME_THRESHOLD, BUMP_AMOUNT);
                Ok(j)
            }
            None => Err(Error::JobNotFound),
        }
    }

    fn save_job(env: &Env, job: &Job) {
        let key = DataKey::Job(job.id);
        env.storage().persistent().set(&key, job);
        env.storage()
            .persistent()
            .extend_ttl(&key, LIFETIME_THRESHOLD, BUMP_AMOUNT);
        env.storage()
            .instance()
            .extend_ttl(LIFETIME_THRESHOLD, BUMP_AMOUNT);
    }

    fn bump_stats(env: &Env, f: impl FnOnce(&mut Stats)) {
        let mut stats: Stats = env.storage().instance().get(&DataKey::Stats).unwrap();
        f(&mut stats);
        env.storage().instance().set(&DataKey::Stats, &stats);
        env.storage()
            .instance()
            .extend_ttl(LIFETIME_THRESHOLD, BUMP_AMOUNT);
    }
}

#[cfg(test)]
mod test;
