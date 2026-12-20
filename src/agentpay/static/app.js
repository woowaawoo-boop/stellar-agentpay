/* AgentPay dashboard — vanilla JS, no build step. */
(() => {
  "use strict";

  const STATUS_LABEL = {
    Open: "Open",
    Delivered: "Delivered",
    Completed: "Paid",
    Refunded: "Refunded",
    Disputed: "Disputed",
  };
  const ACTION_LABEL = {
    created: "created",
    delivered: "delivered",
    paid: "paid",
    auto_paid: "auto-paid",
    disputed: "disputed",
    resolved: "resolved",
    refunded: "refunded",
  };
  const ACTION_ICON = {
    created: "＋",
    delivered: "📦",
    paid: "✓",
    auto_paid: "⚡",
    disputed: "⚠",
    resolved: "⚖",
    refunded: "↩",
  };

  let state = null;
  let fetchedAt = Date.now() / 1000;
  let dialogResolver = null;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function short(addr, head = 5, tail = 4) {
    if (!addr) return "—";
    if (addr.length <= head + tail + 1) return addr;
    return `${addr.slice(0, head)}…${addr.slice(-tail)}`;
  }

  function chainNow() {
    if (!state) return Date.now() / 1000;
    return state.chain_time + (Date.now() / 1000 - fetchedAt);
  }

  function fmtDuration(seconds) {
    const s = Math.abs(Math.round(seconds));
    if (s < 60) return `${s}s`;
    if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
    return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
  }

  function fmtTime(iso) {
    if (!iso) return "—";
    return String(iso).replace(" UTC", "").replace(/^20\d\d-/, "").slice(0, 14);
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    let data = null;
    try {
      data = await res.json();
    } catch (e) {
      data = { ok: false, error: { message: `HTTP ${res.status}` } };
    }
    if (!res.ok || data.ok === false) {
      const err = (data && data.error) || { message: `Request failed (${res.status})` };
      const ex = new Error(err.message || "Request failed");
      ex.detail = err;
      throw ex;
    }
    return data;
  }

  function toast(kind, title, body, link) {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.innerHTML = `<div class="toast-title">${esc(title)}</div><div>${body || ""}</div>` +
      (link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${esc(link)}</a>` : "");
    $("#toasts").appendChild(el);
    setTimeout(() => {
      el.style.transition = "opacity .4s";
      el.style.opacity = "0";
      setTimeout(() => el.remove(), 420);
    }, 7000);
  }

  function copyText(text, label) {
    const done = () => toast("ok", "Copied", esc(label || text));
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
    } else {
      fallbackCopy(text, done);
    }
  }
  function fallbackCopy(text, cb) {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (e) {}
    ta.remove();
    cb();
  }

  // ---------------------------------------------------------------- render
  function renderStats(data) {
    const s = data.stats || {};
    $("#stat-volume").textContent = s.total_volume_xlm ?? "0";
    $("#stat-jobs").textContent = s.total_jobs ?? 0;
    $("#stat-released").textContent = s.total_released_xlm ?? "0";
    $("#stat-completed").textContent = s.completed ?? 0;
    $("#stat-locked").textContent = data.locked_xlm ?? "0";
    $("#stat-disputed").textContent = s.disputed ?? 0;
    $("#stat-refunded").textContent = s.refunded ?? 0;
    $("#chain-time").textContent = (data.chain_time_iso || "").replace(" UTC", "");
  }

  function renderHeader(data) {
    $("#network-label").textContent = data.network === "testnet" ? "Stellar Testnet" : `Stellar ${data.network}`;
    const cid = data.contract_id || "not deployed";
    $("#contract-short").textContent = short(cid, 6, 6);
    $("#foot-contract").textContent = short(cid, 6, 6);
    $("#contract-link").href = data.contract_url || "#";
    $("#contract-chip").onclick = () => copyText(cid, "Contract ID copied");
  }

  function metaRow(label, value, extraClass = "") {
    return `<div class="meta-item"><div class="meta-label">${label}</div>
      <div class="meta-value ${extraClass}" title="${esc(value)}">${esc(value)}</div></div>`;
  }

  function renderJob(job, data, now) {
    const status = job.status;
    const specHtml = job.spec
      ? `<div class="job-spec">${esc(job.spec)}</div>`
      : `<div class="job-spec hashonly">spec commitment ${esc(job.spec_hash.slice(0, 32))}… (off-chain spec not stored locally)</div>`;

    let deadlineText;
    if (status === "Open") {
      deadlineText = job.seconds_to_deadline >= 0
        ? `in ${fmtDuration(job.seconds_to_deadline)}`
        : `expired ${fmtDuration(job.seconds_to_deadline)} ago`;
    } else {
      deadlineText = job.deadline_iso || "—";
    }
    let reviewText = "—";
    if (status === "Delivered" && job.review_ends_at) {
      reviewText = job.seconds_to_review_end > 0
        ? `open · ${fmtDuration(job.seconds_to_review_end)} left`
        : "window elapsed · claimable";
    } else if (job.review_window) {
      reviewText = `${job.review_window}s window`;
    }

    const txs = (job.txs || []).map((t) => `
      <a class="tx-chip" href="${esc(t.explorer_url)}" target="_blank" rel="noopener" title="${esc(t.function)} · ledger ${esc(t.ledger)}">
        <span class="tx-action">${esc(ACTION_LABEL[t.action] || t.action)}</span>
        <span>${esc(t.tx_hash.slice(0, 10))}…</span><span class="tx-arrow">↗</span>
      </a>`).join("");

    const btns = [];
    const id = job.id;
    if (status === "Open") {
      btns.push(`<button class="btn btn-cyan" data-action="deliver" data-job="${id}" ${job.can.deliver ? "" : "disabled"}>📦 Agent: submit delivery</button>`);
      btns.push(`<button class="btn btn-ghost" data-action="refund" data-job="${id}" ${job.can.refund ? "" : "disabled"} title="Anyone can refund the client once the deadline passes with no delivery">↩ Refund expired${job.can.refund ? "" : " (after deadline)"}</button>`);
    }
    if (status === "Delivered") {
      btns.push(`<button class="btn btn-green" data-action="approve" data-job="${id}">✓ Client: approve &amp; pay</button>`);
      btns.push(`<button class="btn btn-rose" data-action="dispute" data-job="${id}" ${job.can.dispute ? "" : "disabled"}>⚠ Dispute</button>`);
      btns.push(`<button class="btn btn-amber" data-action="claim" data-job="${id}" ${job.can.claim ? "" : "disabled"} title="Optimistic settlement: anyone can release the funds to the agent after the review window">⚡ Claim after review</button>`);
    }
    if (status === "Disputed") {
      btns.push(`<button class="btn btn-green" data-action="resolve_agent" data-job="${id}">⚖ Arbiter: release to agent</button>`);
      btns.push(`<button class="btn btn-rose" data-action="resolve_client" data-job="${id}">⚖ Arbiter: refund client</button>`);
    }
    if (!btns.length) {
      btns.push(`<span class="tx-chip" style="cursor:default">settled on-chain · see receipts above</span>`);
    }

    return `
    <article class="job-card status-${status.toLowerCase()}" data-job-card="${id}">
      <div class="job-top">
        <span class="job-id">JOB #${id}</span>
        <span class="status-pill status-${status.toLowerCase()}">${esc(STATUS_LABEL[status] || status)}</span>
        <span class="job-amount">${esc(job.amount_xlm)}<small> XLM</small></span>
      </div>
      ${specHtml}
      <div class="job-meta">
        ${metaRow("Client", short(job.client, 6, 5))}
        ${metaRow("Agent", short(job.agent, 6, 5))}
        ${metaRow("Deadline", deadlineText, status === "Open" && job.seconds_to_deadline < 300 ? "warn" : "")}
        ${metaRow("Review window", reviewText)}
        ${metaRow("Spec hash", job.spec_hash.slice(0, 18) + "…")}
        ${metaRow("Proof hash", job.proof_hash && !/^0+$/.test(job.proof_hash) ? job.proof_hash.slice(0, 18) + "…" : "not delivered")}
      </div>
      ${txs ? `<div class="job-txs">${txs}</div>` : ""}
      <div class="job-actions">${btns.join("")}</div>
    </article>`;
  }

  function renderJobs(data) {
    const wrap = $("#jobs");
    const jobs = data.jobs || [];
    if (!jobs.length) {
      wrap.innerHTML = `<div class="empty">No escrow jobs yet. Create one with the form on the right — it will lock real testnet XLM in the Soroban contract.</div>`;
      return;
    }
    const now = chainNow();
    wrap.innerHTML = jobs.map((job) => renderJob(job, data, now)).join("");
  }

  function renderAccounts(data) {
    const accts = data.accounts || {};
    const roleNames = { client: "Client", agent: "AI agent", arbiter: "Arbiter" };
    const roleSub = { client: "locks funds · approves", agent: "delivers work · claims", arbiter: "resolves disputes" };
    const order = ["client", "agent", "arbiter"];
    $("#accounts").innerHTML = order.filter((r) => accts[r]).map((role) => {
      const a = accts[role];
      return `<div class="account-row acct-${role}" data-copy="${esc(a.public_key)}" title="Click to copy address">
        <div class="account-avatar">${roleNames[role].slice(0, 1)}</div>
        <div class="account-body">
          <div class="account-role">${esc(roleNames[role])} <span>${esc(roleSub[role])}</span></div>
          <div class="account-addr">${esc(a.public_key)}</div>
        </div>
        <div class="account-bal">${esc(Number(a.balance_xlm).toLocaleString(undefined, { maximumFractionDigits: 2 }))} XLM</div>
      </div>`;
    }).join("");
    $$(".account-row").forEach((row) => row.addEventListener("click", () => copyText(row.dataset.copy, "Address copied")));
  }

  function renderEvents(data) {
    const wrap = $("#events");
    const events = data.events || [];
    if (!events.length) {
      wrap.innerHTML = `<div class="panel-hint" style="margin:0">No events indexed yet.${data.events_error ? " (" + esc(data.events_error) + ")" : ""}</div>`;
      return;
    }
    wrap.innerHTML = events.map((ev) => {
      const action = ev.action || "event";
      const label = ACTION_LABEL[action] || action;
      return `<a class="event-row" href="${esc(data.contract_url.replace("/contract/", "/tx/"))}${ev.tx_hash}" target="_blank" rel="noopener" title="tx ${esc(ev.tx_hash)}">
        <span class="event-icon ev-${esc(action)}">${ACTION_ICON[action] || "•"}</span>
        <span class="event-main">
          <span class="event-title">Job #${ev.job_id} <span>${esc(label)}</span></span>
          <span class="event-sub">${esc(ev.tx_hash)}</span>
        </span>
        <span class="event-amt">${esc(ev.amount_xlm)} XLM</span>
      </a>`;
    }).join("");
  }

  function applyState(data) {
    state = data;
    fetchedAt = Date.now() / 1000;
    renderHeader(data);
    renderStats(data);
    renderJobs(data);
    renderAccounts(data);
    renderEvents(data);
  }

  async function refresh(showError = false) {
    try {
      const data = await api("/api/state");
      applyState(data);
    } catch (err) {
      if (showError) toast("error", "Refresh failed", esc(err.message));
    }
  }

  // --------------------------------------------------------------- actions
  function askNote({ title, hint, placeholder, okLabel }) {
    const dialog = $("#note-dialog");
    $("#dialog-title").textContent = title;
    $("#dialog-hint").textContent = hint || "";
    $("#dialog-text").value = "";
    $("#dialog-text").placeholder = placeholder || "";
    $("#dialog-ok").textContent = okLabel || "Confirm";
    return new Promise((resolve) => {
      dialogResolver = resolve;
      dialog.showModal();
      $("#dialog-text").focus();
    });
  }
  $("#note-dialog").addEventListener("close", () => {
    if (!dialogResolver) return;
    const ok = $("#note-dialog").returnValue === "ok";
    dialogResolver(ok ? $("#dialog-text").value : null);
    dialogResolver = null;
  });

  async function runAction(btn, request) {
    const original = btn.innerHTML;
    btn.classList.add("busy");
    btn.disabled = true;
    try {
      const result = await request();
      const tx = result.tx || {};
      await refresh();
      toast("ok", `${(ACTION_LABEL[result.action] || result.action || "Done").toUpperCase()}${result.job_id ? " · job #" + result.job_id : ""}`,
        result.job ? `status: <strong>${esc(STATUS_LABEL[result.job.status] || result.job.status)}</strong>` : "",
        tx.explorer_url);
    } catch (err) {
      toast("error", "Transaction rejected", esc(err.message));
      await refresh();
    } finally {
      btn.classList.remove("busy");
      btn.disabled = false;
      btn.innerHTML = original;
      if (state) renderJobs(state);
    }
  }

  document.addEventListener("click", async (event) => {
    const btn = event.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const jobId = Number(btn.dataset.job);
    const base = `/api/jobs/${jobId}`;

    if (action === "deliver") {
      const note = await askNote({
        title: `Job #${jobId} — submit delivery`,
        hint: "The demo agent signs this transaction. The note is hashed (SHA-256) and stored on-chain as the deliverable commitment.",
        placeholder: "e.g. Delivered: translated_reviews_en.json (120 sentences, glossary applied)",
        okLabel: "Submit delivery",
      });
      if (note === null) return;
      runAction(btn, () => api(`${base}/deliver`, { method: "POST", body: JSON.stringify({ note }) }));
    } else if (action === "dispute") {
      const reason = await askNote({
        title: `Job #${jobId} — open a dispute`,
        hint: "Disputes must be opened inside the review window. The neutral arbiter decides where the escrowed XLM goes.",
        placeholder: "e.g. Output misses 12 of the 120 sentences",
        okLabel: "Open dispute",
      });
      if (reason === null) return;
      runAction(btn, () => api(`${base}/dispute`, { method: "POST", body: JSON.stringify({ reason }) }));
    } else if (action === "approve") {
      runAction(btn, () => api(`${base}/approve`, { method: "POST", body: "{}" }));
    } else if (action === "claim") {
      runAction(btn, () => api(`${base}/claim`, { method: "POST", body: "{}" }));
    } else if (action === "refund") {
      runAction(btn, () => api(`${base}/refund`, { method: "POST", body: "{}" }));
    } else if (action === "resolve_agent" || action === "resolve_client") {
      runAction(btn, () => api(`${base}/resolve`, {
        method: "POST",
        body: JSON.stringify({ release_to_agent: action === "resolve_agent" }),
      }));
    }
  });

  $("#create-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const msg = $("#create-msg");
    const btn = $("#create-btn");
    msg.textContent = "";
    msg.className = "form-msg";
    const payload = {
      spec: $("#f-spec").value.trim(),
      amount_xlm: $("#f-amount").value,
      deadline_minutes: Number($("#f-deadline").value),
      review_seconds: Number($("#f-review").value),
    };
    if (!payload.spec) {
      msg.textContent = "Please describe the task.";
      msg.classList.add("error");
      return;
    }
    btn.classList.add("busy");
    btn.disabled = true;
    try {
      const result = await api("/api/jobs", { method: "POST", body: JSON.stringify(payload) });
      $("#f-spec").value = "";
      msg.textContent = `Escrow job #${result.job_id} created — funds locked on-chain.`;
      msg.classList.add("ok");
      toast("ok", `JOB #${result.job_id} CREATED`, `Locked <strong>${esc(payload.amount_xlm)} XLM</strong> in escrow`, result.tx.explorer_url);
      await refresh();
    } catch (err) {
      msg.textContent = err.message;
      msg.classList.add("error");
      toast("error", "Could not create job", esc(err.message));
    } finally {
      btn.classList.remove("busy");
      btn.disabled = false;
    }
  });

  $("#refresh-btn").addEventListener("click", async () => {
    const b = $("#refresh-btn");
    b.classList.add("spin");
    await refresh(true);
    setTimeout(() => b.classList.remove("spin"), 350);
  });

  // boot
  refresh(true).catch(() => {});
  setInterval(() => { if (!document.hidden) refresh(false); }, 10000);
  // local countdown tick without hitting the network
  setInterval(() => { if (state) renderJobs(state); }, 1000);
})();
