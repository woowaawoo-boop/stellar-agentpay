#![cfg(test)]

use super::*;
use soroban_sdk::{
    testutils::{Address as _, Ledger as _},
    Env,
};

const T0: u64 = 1_800_000_000;
const AMOUNT: i128 = 1_000_0000; // 1.0 XLM in stroops (7 decimals)
const DEADLINE_OFFSET: u64 = 3_600; // 1 hour
const REVIEW_WINDOW: u64 = 600; // 10 minutes

struct Setup {
    env: Env,
    client: Address,
    agent: Address,
    arbiter: Address,
    token: Address,
    contract: Address,
    escrow: AgentPayEscrowClient<'static>,
}

fn hash(env: &Env, byte: u8) -> BytesN<32> {
    BytesN::from_array(env, &[byte; 32])
}

fn setup() -> Setup {
    let env = Env::default();
    env.mock_all_auths();
    env.ledger().set_timestamp(T0);

    let admin = Address::generate(&env);
    let client = Address::generate(&env);
    let agent = Address::generate(&env);
    let arbiter = Address::generate(&env);

    let sac = env.register_stellar_asset_contract_v2(admin.clone());
    let token = sac.address();
    token::StellarAssetClient::new(&env, &token).mint(&client, &100_000_000);

    let contract = env.register(AgentPayEscrow, (&arbiter,));
    let escrow = AgentPayEscrowClient::new(&env, &contract);

    Setup {
        env,
        client,
        agent,
        arbiter,
        token,
        contract,
        escrow,
    }
}

impl Setup {
    fn token_client(&self) -> token::TokenClient<'_> {
        token::Client::new(&self.env, &self.token)
    }

    fn create(&self) -> u64 {
        self.escrow.create_job(
            &self.client,
            &self.agent,
            &self.token,
            &AMOUNT,
            &hash(&self.env, 0x11),
            &(self.env.ledger().timestamp() + DEADLINE_OFFSET),
            &REVIEW_WINDOW,
        )
    }

    fn deliver(&self, job_id: u64) {
        self.escrow
            .submit_delivery(&self.agent, &job_id, &hash(&self.env, 0xaa));
    }
}

#[test]
fn constructor_seeds_state() {
    let s = setup();
    assert_eq!(s.escrow.get_arbiter(), s.arbiter);
    assert_eq!(s.escrow.job_count(), 0);
    let stats = s.escrow.get_stats();
    assert_eq!(stats.total_jobs, 0);
    assert_eq!(stats.total_volume, 0);
}

#[test]
fn create_job_locks_funds_and_stores_job() {
    let s = setup();
    let before = s.token_client().balance(&s.client);

    let id = s.create();

    assert_eq!(id, 1);
    assert_eq!(s.escrow.job_count(), 1);
    assert_eq!(s.token_client().balance(&s.client), before - AMOUNT);
    assert_eq!(s.token_client().balance(&s.contract), AMOUNT);

    let job = s.escrow.get_job(&id);
    assert_eq!(job.id, 1);
    assert_eq!(job.client, s.client);
    assert_eq!(job.agent, s.agent);
    assert_eq!(job.amount, AMOUNT);
    assert_eq!(job.deadline, T0 + DEADLINE_OFFSET);
    assert_eq!(job.review_window, REVIEW_WINDOW);
    assert_eq!(job.created_at, T0);
    assert_eq!(job.status, JobStatus::Open);
    assert_eq!(job.proof_hash, zero_hash(&s.env));

    let stats = s.escrow.get_stats();
    assert_eq!(stats.total_jobs, 1);
    assert_eq!(stats.total_volume, AMOUNT);
}

#[test]
fn approve_pays_agent() {
    let s = setup();
    let id = s.create();
    let agent_before = s.token_client().balance(&s.agent);

    s.deliver(id);
    let job = s.escrow.get_job(&id);
    assert_eq!(job.status, JobStatus::Delivered);
    assert_eq!(job.proof_hash, hash(&s.env, 0xaa));
    assert_eq!(job.delivered_at, T0);

    s.escrow.approve(&s.client, &id);

    let job = s.escrow.get_job(&id);
    assert_eq!(job.status, JobStatus::Completed);
    assert_eq!(s.token_client().balance(&s.agent), agent_before + AMOUNT);
    assert_eq!(s.token_client().balance(&s.contract), 0);
    let stats = s.escrow.get_stats();
    assert_eq!(stats.completed, 1);
    assert_eq!(stats.total_released, AMOUNT);
}

#[test]
fn cannot_approve_before_delivery() {
    let s = setup();
    let id = s.create();
    let res = s.escrow.try_approve(&s.client, &id);
    assert_eq!(res, Err(Ok(Error::InvalidState)));
}

#[test]
fn cannot_double_approve() {
    let s = setup();
    let id = s.create();
    s.deliver(id);
    s.escrow.approve(&s.client, &id);
    let res = s.escrow.try_approve(&s.client, &id);
    assert_eq!(res, Err(Ok(Error::InvalidState)));
}

#[test]
fn agent_cannot_deliver_after_deadline() {
    let s = setup();
    let id = s.create();
    s.env.ledger().set_timestamp(T0 + DEADLINE_OFFSET + 1);
    let res = s
        .escrow
        .try_submit_delivery(&s.agent, &id, &hash(&s.env, 0xaa));
    assert_eq!(res, Err(Ok(Error::DeadlinePassed)));
}

#[test]
fn delivery_on_the_deadline_second_is_allowed() {
    let s = setup();
    let id = s.create();
    s.env.ledger().set_timestamp(T0 + DEADLINE_OFFSET);
    s.deliver(id);
    assert_eq!(s.escrow.get_job(&id).status, JobStatus::Delivered);
}

#[test]
fn only_the_assigned_agent_can_deliver() {
    let s = setup();
    let id = s.create();
    let stranger = Address::generate(&s.env);
    let res = s
        .escrow
        .try_submit_delivery(&stranger, &id, &hash(&s.env, 0xaa));
    assert_eq!(res, Err(Ok(Error::NotJobParty)));
}

#[test]
fn zero_proof_is_rejected() {
    let s = setup();
    let id = s.create();
    let res = s
        .escrow
        .try_submit_delivery(&s.agent, &id, &zero_hash(&s.env));
    assert_eq!(res, Err(Ok(Error::InvalidProof)));
}

#[test]
fn optimistic_release_after_review_window() {
    let s = setup();
    let id = s.create();
    s.deliver(id);
    let agent_before = s.token_client().balance(&s.agent);

    // Still inside the window -> rejected.
    s.env.ledger().set_timestamp(T0 + REVIEW_WINDOW - 1);
    let res = s.escrow.try_claim_after_review(&id);
    assert_eq!(res, Err(Ok(Error::ReviewWindowActive)));

    // Window elapsed -> anyone can trigger payout to the agent.
    s.env.ledger().set_timestamp(T0 + REVIEW_WINDOW);
    s.escrow.claim_after_review(&id);

    assert_eq!(s.escrow.get_job(&id).status, JobStatus::Completed);
    assert_eq!(s.token_client().balance(&s.agent), agent_before + AMOUNT);
    let stats = s.escrow.get_stats();
    assert_eq!(stats.completed, 1);
    assert_eq!(stats.total_released, AMOUNT);
}

#[test]
fn refund_after_deadline_when_agent_never_delivered() {
    let s = setup();
    let client_before = s.token_client().balance(&s.client);
    let id = s.create();

    // Before deadline -> not refundable.
    let res = s.escrow.try_refund_expired(&id);
    assert_eq!(res, Err(Ok(Error::DeadlineNotPassed)));

    s.env.ledger().set_timestamp(T0 + DEADLINE_OFFSET + 1);
    s.escrow.refund_expired(&id);

    let job = s.escrow.get_job(&id);
    assert_eq!(job.status, JobStatus::Refunded);
    assert_eq!(s.token_client().balance(&s.client), client_before);
    assert_eq!(s.token_client().balance(&s.contract), 0);
    let stats = s.escrow.get_stats();
    assert_eq!(stats.refunded, 1);
    assert_eq!(stats.total_released, 0);
}

#[test]
fn delivered_job_cannot_be_refunded_even_after_deadline() {
    let s = setup();
    let id = s.create();
    s.env.ledger().set_timestamp(T0 + DEADLINE_OFFSET - 10);
    s.deliver(id);
    s.env.ledger().set_timestamp(T0 + DEADLINE_OFFSET + 10);
    // Status is Delivered, not Open.
    let res = s.escrow.try_refund_expired(&id);
    assert_eq!(res, Err(Ok(Error::InvalidState)));
    // Client can still approve it after the original deadline.
    s.escrow.approve(&s.client, &id);
    assert_eq!(s.escrow.get_job(&id).status, JobStatus::Completed);
}

#[test]
fn dispute_resolved_for_client_refunds() {
    let s = setup();
    let id = s.create();
    let client_before = s.token_client().balance(&s.client);
    s.deliver(id);

    s.escrow.dispute(&s.client, &id, &hash(&s.env, 0xcc));
    let job = s.escrow.get_job(&id);
    assert_eq!(job.status, JobStatus::Disputed);
    assert_eq!(job.dispute_hash, hash(&s.env, 0xcc));
    assert_eq!(s.escrow.get_stats().disputed, 1);

    s.escrow.resolve_dispute(&s.arbiter, &id, &false);

    assert_eq!(s.escrow.get_job(&id).status, JobStatus::Refunded);
    assert_eq!(s.token_client().balance(&s.client), client_before);
    assert_eq!(s.escrow.get_stats().refunded, 1);
    assert_eq!(s.escrow.get_stats().total_released, 0);
}

#[test]
fn dispute_resolved_for_agent_pays() {
    let s = setup();
    let id = s.create();
    let agent_before = s.token_client().balance(&s.agent);
    s.deliver(id);
    s.escrow.dispute(&s.client, &id, &hash(&s.env, 0xcc));

    s.escrow.resolve_dispute(&s.arbiter, &id, &true);

    assert_eq!(s.escrow.get_job(&id).status, JobStatus::Completed);
    assert_eq!(s.token_client().balance(&s.agent), agent_before + AMOUNT);
    let stats = s.escrow.get_stats();
    assert_eq!(stats.completed, 1);
    assert_eq!(stats.total_released, AMOUNT);
}

#[test]
fn dispute_closed_after_review_window() {
    let s = setup();
    let id = s.create();
    s.deliver(id);
    s.env.ledger().set_timestamp(T0 + REVIEW_WINDOW);
    let res = s.escrow.try_dispute(&s.client, &id, &hash(&s.env, 0xcc));
    assert_eq!(res, Err(Ok(Error::ReviewWindowClosed)));
}

#[test]
fn only_arbiter_can_resolve() {
    let s = setup();
    let id = s.create();
    s.deliver(id);
    s.escrow.dispute(&s.client, &id, &hash(&s.env, 0xcc));
    let res = s.escrow.try_resolve_dispute(&s.client, &id, &true);
    assert_eq!(res, Err(Ok(Error::NotArbiter)));
}

#[test]
fn resolve_requires_a_dispute() {
    let s = setup();
    let id = s.create();
    let res = s.escrow.try_resolve_dispute(&s.arbiter, &id, &true);
    assert_eq!(res, Err(Ok(Error::InvalidState)));
}

#[test]
fn create_validates_inputs() {
    let s = setup();
    let deadline = T0 + DEADLINE_OFFSET;
    let spec = hash(&s.env, 0x11);

    let res = s.escrow.try_create_job(
        &s.client,
        &s.agent,
        &s.token,
        &0,
        &spec,
        &deadline,
        &REVIEW_WINDOW,
    );
    assert_eq!(res, Err(Ok(Error::InvalidAmount)));

    let res = s.escrow.try_create_job(
        &s.client,
        &s.agent,
        &s.token,
        &AMOUNT,
        &spec,
        &T0,
        &REVIEW_WINDOW,
    );
    assert_eq!(res, Err(Ok(Error::InvalidDeadline)));

    let res = s.escrow.try_create_job(
        &s.client,
        &s.agent,
        &s.token,
        &AMOUNT,
        &spec,
        &deadline,
        &0,
    );
    assert_eq!(res, Err(Ok(Error::InvalidReviewWindow)));

    let res = s.escrow.try_create_job(
        &s.client,
        &s.agent,
        &s.token,
        &AMOUNT,
        &spec,
        &deadline,
        &(MAX_REVIEW_WINDOW + 1),
    );
    assert_eq!(res, Err(Ok(Error::InvalidReviewWindow)));

    let res = s.escrow.try_create_job(
        &s.client,
        &s.client,
        &s.token,
        &AMOUNT,
        &spec,
        &deadline,
        &REVIEW_WINDOW,
    );
    assert_eq!(res, Err(Ok(Error::InvalidParties)));

    let res = s.escrow.try_create_job(
        &s.client,
        &s.arbiter,
        &s.token,
        &AMOUNT,
        &spec,
        &deadline,
        &REVIEW_WINDOW,
    );
    assert_eq!(res, Err(Ok(Error::InvalidParties)));

    let res = s.escrow.try_create_job(
        &s.client,
        &s.agent,
        &s.token,
        &AMOUNT,
        &zero_hash(&s.env),
        &deadline,
        &REVIEW_WINDOW,
    );
    assert_eq!(res, Err(Ok(Error::InvalidProof)));
}

#[test]
fn unknown_job_returns_not_found() {
    let s = setup();
    let res = s.escrow.try_get_job(&99);
    assert_eq!(res, Err(Ok(Error::JobNotFound)));
    let res = s.escrow.try_approve(&s.client, &99);
    assert_eq!(res, Err(Ok(Error::JobNotFound)));
}

#[test]
fn list_jobs_paginates() {
    let s = setup();
    for _ in 0..3 {
        s.create();
    }
    let all = s.escrow.list_jobs(&1, &10);
    assert_eq!(all.len(), 3);
    assert_eq!(all.get(0).unwrap().id, 1);
    assert_eq!(all.get(2).unwrap().id, 3);

    let page = s.escrow.list_jobs(&2, &10);
    assert_eq!(page.len(), 2);
    assert_eq!(page.get(0).unwrap().id, 2);

    let none = s.escrow.list_jobs(&10, &5);
    assert_eq!(none.len(), 0);
}

#[test]
fn full_lifecycle_keeps_stats_consistent() {
    let s = setup();
    // Job 1: approve.
    let j1 = s.create();
    s.deliver(j1);
    s.escrow.approve(&s.client, &j1);
    // Job 2: optimistic release.
    let j2 = s.create();
    s.deliver(j2);
    s.env.ledger().set_timestamp(T0 + REVIEW_WINDOW);
    s.escrow.claim_after_review(&j2);
    // Job 3: expires -> refund.
    s.env.ledger().set_timestamp(T0);
    let j3 = s.create();
    s.env.ledger().set_timestamp(T0 + DEADLINE_OFFSET + 1);
    s.escrow.refund_expired(&j3);
    // Job 4: dispute -> arbiter pays agent.
    s.env.ledger().set_timestamp(T0);
    let j4 = s.create();
    s.deliver(j4);
    s.escrow.dispute(&s.client, &j4, &hash(&s.env, 0xdd));
    s.escrow.resolve_dispute(&s.arbiter, &j4, &true);

    let stats = s.escrow.get_stats();
    assert_eq!(stats.total_jobs, 4);
    assert_eq!(stats.completed, 3);
    assert_eq!(stats.refunded, 1);
    assert_eq!(stats.disputed, 1);
    assert_eq!(stats.total_volume, AMOUNT * 4);
    assert_eq!(stats.total_released, AMOUNT * 3);
    assert_eq!(s.token_client().balance(&s.contract), 0);
    assert_eq!(s.token_client().balance(&s.agent), AMOUNT * 3);
}
