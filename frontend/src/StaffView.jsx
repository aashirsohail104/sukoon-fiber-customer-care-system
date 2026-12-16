import { useCallback, useEffect, useRef, useState } from "react";
import "./staff.css";
import {
  ApiError,
  apiHealth,
  apiStaffApprovals,
  apiStaffDecision,
  apiStaffLogin,
  apiStaffLogout,
  apiStaffSession,
} from "./api.js";
import {
  AlertIcon,
  BrandMark,
  CheckIcon,
  ClockIcon,
  LockIcon,
  ShieldCheckIcon,
} from "./icons.jsx";

const HEALTH_LABEL = {
  checking: "Checking service",
  online: "Service online",
  offline: "Service unreachable",
};

function formatMoney(amount) {
  if (typeof amount !== "number" || Number.isNaN(amount)) return "—";
  return `PKR ${amount.toLocaleString("en-PK")}`;
}

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function StaffLogin({ onAuthenticated }) {
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const inputRef = useRef(null);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!code.trim() || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      const data = await apiStaffLogin(code.trim());
      setCode("");
      onAuthenticated(data.staff);
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.detail || "Staff sign-in failed. Please try again."
          : "Staff sign-in failed. Please try again.";
      setError(message);
      inputRef.current?.focus();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="login-shell staff-shell">
      <section className="login-panel staff-panel" aria-labelledby="staff-login-title">
        <div className="login-card staff-card">
          <div className="card-mobile-brand">
            <BrandMark size={32} />
            <span className="brand-name">Sukoon Fiber</span>
          </div>
          <div className="card-heading">
            <p className="eyebrow">Staff approval console</p>
            <h2 id="staff-login-title">Review credit requests.</h2>
            <p className="card-copy">
              Sign in with the staff access code to approve or reject proposed bill
              credits. Customer and staff sessions are separate.
            </p>
          </div>

          {error ? (
            <div className="login-error" role="alert">
              <AlertIcon size={17} />
              <span>{error}</span>
            </div>
          ) : null}

          <form className="login-form" onSubmit={handleSubmit} noValidate>
            <label className="field-label" htmlFor="staff-code">
              Staff access code
            </label>
            <div className={`phone-field${error ? " has-error" : ""}`}>
              <span className="phone-field-icon" aria-hidden="true">
                <LockIcon size={18} />
              </span>
              <input
                ref={inputRef}
                id="staff-code"
                name="access-code"
                type="password"
                autoComplete="current-password"
                maxLength={200}
                placeholder="Enter staff access code"
                value={code}
                onChange={(event) => {
                  setCode(event.target.value);
                  if (error) setError("");
                }}
                aria-invalid={error ? "true" : "false"}
                disabled={submitting}
                autoFocus
              />
            </div>
            <p className="field-hint">
              Approver identity is recorded from this authenticated staff session, never
              from customer input or model output.
            </p>
            <button
              className="primary-button login-submit"
              type="submit"
              disabled={submitting || !code.trim()}
            >
              <span>{submitting ? "Signing in…" : "Open approval console"}</span>
              {submitting ? <span className="spinner spinner-dark" aria-hidden="true" /> : null}
            </button>
          </form>

          <div className="login-foot">
            <a className="staff-back-link" href="/">
              Customer chat
            </a>
            <span className="login-foot-note">
              Staff-only area. Credit requests write to the customer&apos;s ticket only after
              approval.
            </span>
          </div>
        </div>
      </section>
    </div>
  );
}

function ApprovalCard({ item, busy, onDecision }) {
  const isPending = item.status === "pending";
  return (
    <article className={`staff-approval-card${isPending ? "" : " is-decided"}`}>
      <div className="staff-approval-head">
        <div>
          <p className="eyebrow">{item.tool_name || "issue_credit"}</p>
          <h3>
            {item.customer_name || "Customer"}
            <span className="staff-ticket-pill">Ticket #{item.ticket_id ?? "—"}</span>
          </h3>
        </div>
        <span className={`staff-status staff-status-${item.status}`}>{item.status}</span>
      </div>

      <div className="staff-amount-row">
        <span>Proposed credit</span>
        <strong>{formatMoney(item.amount)}</strong>
      </div>

      {item.description ? <p className="staff-description">{item.description}</p> : null}

      <div className="staff-meta">
        <span>Requested {formatTime(item.created_at)}</span>
        {item.decided_by ? (
          <span>
            {item.status === "approved" ? "Approved" : "Decided"} by {item.decided_by}
            {item.decided_at ? ` · ${formatTime(item.decided_at)}` : ""}
          </span>
        ) : null}
      </div>

      {item.result_message ? (
        <p className="staff-result">
          <CheckIcon size={15} />
          <span>{item.result_message}</span>
        </p>
      ) : null}

      {isPending ? (
        <div className="staff-actions">
          <button
            type="button"
            className="primary-button staff-approve"
            onClick={() => onDecision(item.id, "approve")}
            disabled={busy}
          >
            {busy ? "Working…" : "Approve credit"}
          </button>
          <button
            type="button"
            className="secondary-button staff-reject"
            onClick={() => onDecision(item.id, "reject")}
            disabled={busy}
          >
            Reject
          </button>
        </div>
      ) : null}
    </article>
  );
}

export default function StaffView() {
  const [booting, setBooting] = useState(true);
  const [staff, setStaff] = useState(null);
  const [pending, setPending] = useState([]);
  const [recent, setRecent] = useState([]);
  const [health, setHealth] = useState("checking");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busyId, setBusyId] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  const refreshHealth = useCallback(async () => {
    try {
      await apiHealth();
      setHealth("online");
    } catch {
      setHealth("offline");
    }
  }, []);

  const loadApprovals = useCallback(async () => {
    setRefreshing(true);
    try {
      const data = await apiStaffApprovals();
      setPending(data.pending || []);
      setRecent(data.recent || []);
      setError("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setStaff(null);
      } else {
        setError("Could not load approval requests. Please try again.");
      }
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    let alive = true;
    refreshHealth();
    const timer = window.setInterval(refreshHealth, 25000);
    apiStaffSession()
      .then((data) => {
        if (alive && data?.staff) setStaff(data.staff);
      })
      .catch(() => {
        // 401 means no staff session yet: show the staff sign-in form.
      })
      .finally(() => {
        if (alive) setBooting(false);
      });
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [refreshHealth]);

  useEffect(() => {
    if (!staff) return undefined;
    loadApprovals();
    const timer = window.setInterval(loadApprovals, 6000);
    return () => window.clearInterval(timer);
  }, [staff, loadApprovals]);

  const handleAuthenticated = (staffData) => {
    setError("");
    setNotice("");
    setStaff(staffData);
  };

  const handleLogout = async () => {
    try {
      await apiStaffLogout();
    } catch {
      // Ignore logout transport errors; clear the local staff view regardless.
    }
    setStaff(null);
    setPending([]);
    setRecent([]);
    setNotice("");
    setError("");
  };

  const handleDecision = async (approvalId, decision) => {
    if (busyId) return;
    setBusyId(approvalId);
    setError("");
    setNotice("");
    try {
      const result = await apiStaffDecision(approvalId, decision);
      setNotice(
        decision === "approve"
          ? `Credit approved${result.decided_by ? ` by ${result.decided_by}` : ""}. ${result.result_message || ""}`.trim()
          : `Request rejected${result.decided_by ? ` by ${result.decided_by}` : ""}. No credit was recorded.`,
      );
      await loadApprovals();
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.detail || "The approval decision could not be saved."
          : "The approval decision could not be saved.";
      setError(message);
      if (err instanceof ApiError && err.status === 401) setStaff(null);
      else await loadApprovals();
    } finally {
      setBusyId("");
    }
  };

  if (booting) {
    return (
      <div className="boot-screen" role="status" aria-live="polite">
        <BrandMark size={46} />
        <span>Preparing the staff console…</span>
      </div>
    );
  }

  if (!staff) {
    return <StaffLogin onAuthenticated={handleAuthenticated} />;
  }

  return (
    <div className="staff-shell staff-console">
      <header className="staff-topbar">
        <div className="brand-lockup">
          <BrandMark size={34} />
          <div className="brand-copy">
            <span className="brand-name">Sukoon Fiber</span>
            <span className="brand-sub">Staff approval console</span>
          </div>
        </div>
        <div className="staff-topbar-actions">
          <span className={`status-pill ${health}`} role="status" aria-live="polite">
            <span className={`status-dot ${health}`} aria-hidden="true" />
            {HEALTH_LABEL[health] || HEALTH_LABEL.checking}
          </span>
          <span className="staff-identity">
            <ShieldCheckIcon size={15} />
            {staff.name}
          </span>
          <button type="button" className="secondary-button" onClick={handleLogout}>
            Sign out
          </button>
        </div>
      </header>

      <main className="staff-main">
        <section className="staff-hero" aria-labelledby="staff-heading">
          <div>
            <p className="eyebrow">Human-in-the-loop review</p>
            <h1 id="staff-heading">Pending credit approvals</h1>
            <p>
              A credit request stays paused until a signed-in staff member decides. Approving
              resumes the exact customer conversation thread and records your staff name as
              the approver; rejecting writes nothing.
            </p>
          </div>
          <button
            type="button"
            className="secondary-button"
            onClick={loadApprovals}
            disabled={refreshing}
          >
            {refreshing ? "Refreshing…" : "Refresh"}
          </button>
        </section>

        {notice ? (
          <div className="login-notice staff-notice" role="status">
            <CheckIcon size={17} />
            <span>{notice}</span>
          </div>
        ) : null}
        {error ? (
          <div className="login-error staff-notice" role="alert">
            <AlertIcon size={17} />
            <span>{error}</span>
          </div>
        ) : null}

        <section aria-labelledby="pending-heading">
          <div className="staff-section-head">
            <h2 id="pending-heading">Waiting for review</h2>
            <span className="staff-count">{pending.length}</span>
          </div>
          {pending.length === 0 ? (
            <div className="staff-empty">
              <span className="pending-icon" aria-hidden="true">
                <ClockIcon size={20} />
              </span>
              <div>
                <strong>No pending requests</strong>
                <span>
                  New credit requests appear here automatically as soon as a customer’s
                  conversation pauses for approval.
                </span>
              </div>
            </div>
          ) : (
            <div className="staff-grid">
              {pending.map((item) => (
                <ApprovalCard
                  key={item.id}
                  item={item}
                  busy={busyId === item.id}
                  onDecision={handleDecision}
                />
              ))}
            </div>
          )}
        </section>

        <section aria-labelledby="recent-heading" className="staff-recent">
          <div className="staff-section-head">
            <h2 id="recent-heading">Recent decisions</h2>
            <span className="staff-count">{recent.length}</span>
          </div>
          {recent.length === 0 ? (
            <p className="staff-muted">Decisions made in this server session appear here.</p>
          ) : (
            <div className="staff-grid">
              {recent.map((item) => (
                <ApprovalCard key={item.id} item={item} busy={false} onDecision={() => {}} />
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
