import { useEffect, useRef, useState } from "react";
import { ApiError, apiDemoAccounts, apiLogin } from "./api.js";
import {
  AlertIcon,
  ArrowRightIcon,
  BrandMark,
  ClockIcon,
  LockIcon,
  PhoneIcon,
  ShieldCheckIcon,
  TicketIcon,
} from "./icons.jsx";

const HEALTH_LABEL = {
  online: "Service online",
  offline: "Service unreachable",
  checking: "Connecting…",
};

function initialsFor(name) {
  return (
    String(name || "S")
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((part) => part.charAt(0).toUpperCase())
      .join("") || "S"
  );
}

export default function LoginView({ health, notice, onAuthenticated }) {
  const [phone, setPhone] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [demoAccounts, setDemoAccounts] = useState([]);
  const [demoState, setDemoState] = useState("loading");
  const inputRef = useRef(null);

  useEffect(() => {
    let alive = true;
    apiDemoAccounts()
      .then((data) => {
        if (!alive) return;
        setDemoAccounts(Array.isArray(data?.accounts) ? data.accounts : []);
        setDemoState("ready");
      })
      .catch(() => {
        if (alive) setDemoState("error");
      });
    return () => {
      alive = false;
    };
  }, []);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting) return;
    const value = phone.trim();
    if (!value) {
      setError("Enter the phone number registered with your Sukoon Fiber connection.");
      inputRef.current?.focus();
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      const data = await apiLogin(value);
      onAuthenticated(data);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail || "Please check your phone number and try again.");
      } else {
        setError("Please check your phone number and try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const useDemo = (account) => {
    setPhone(account.phone);
    setError("");
    inputRef.current?.focus();
  };

  const shownError = error;

  return (
    <div className="login-shell">
      <section className="login-story" aria-labelledby="login-headline">
        <div className="brand-lockup">
          <BrandMark size={38} />
          <div className="brand-copy">
            <span className="brand-name">Sukoon Fiber</span>
            <span className="brand-sub">Customer Care</span>
          </div>
        </div>

        <div className="story-main">
          <p className="eyebrow">Support, considered.</p>
          <h1 id="login-headline">
            Fiber support,
            <br />
            without the friction.
          </h1>
          <p className="story-lead">
            One fault. One ticket per customer and category. No money without a human.
            A calmer way to sort out your connection, your speed, or your bill.
          </p>

          <ul className="story-features">
            <li>
              <span className="feature-icon">
                <TicketIcon size={19} />
              </span>
              <div>
                <strong>One fault, one ticket</strong>
                <span>Open issues are reused for the same category, never duplicated.</span>
              </div>
            </li>
            <li>
              <span className="feature-icon">
                <ShieldCheckIcon size={19} />
              </span>
              <div>
                <strong>Credits need a person</strong>
                <span>Every bill credit pauses for staff approval before anything is recorded.</span>
              </div>
            </li>
            <li>
              <span className="feature-icon">
                <LockIcon size={18} />
              </span>
              <div>
                <strong>Private by design</strong>
                <span>CNIC and email details are masked before any AI reads your message.</span>
              </div>
            </li>
          </ul>
        </div>

        <div className="story-foot">
          <span className="story-foot-mark" aria-hidden="true">
            <ClockIcon size={15} />
          </span>
          <span>Real-time account checks · Technician visits 09:00–21:00 PKT</span>
        </div>
      </section>

      <section className="login-panel" aria-labelledby="verify-title">
        <div className="login-card">
          <div className="card-mobile-brand">
            <BrandMark size={32} />
            <span className="brand-name">Sukoon Fiber</span>
          </div>

          <div className="card-heading">
            <p className="eyebrow">Customer verification</p>
            <h2 id="verify-title">Welcome back.</h2>
            <p className="card-copy">
              Enter the phone number registered with your Sukoon Fiber connection to
              open a secure support session.
            </p>
          </div>

          {notice && !shownError ? (
            <div className="login-notice" role="status">
              <AlertIcon size={17} />
              <span>{notice}</span>
            </div>
          ) : null}

          <form className="login-form" onSubmit={handleSubmit} noValidate>
            <label className="field-label" htmlFor="login-phone">
              Registered phone number
            </label>
            <div className={`phone-field${shownError ? " has-error" : ""}`}>
              <span className="phone-field-icon" aria-hidden="true">
                <PhoneIcon size={18} />
              </span>
              <input
                ref={inputRef}
                id="login-phone"
                name="phone"
                type="text"
                inputMode="tel"
                autoComplete="tel"
                autoCapitalize="none"
                spellCheck="false"
                maxLength={32}
                placeholder="0300-0000101"
                value={phone}
                onChange={(event) => {
                  setPhone(event.target.value);
                  if (error) setError("");
                }}
                aria-invalid={shownError ? "true" : "false"}
                aria-describedby={shownError ? "login-error" : "login-hint"}
                disabled={submitting}
                autoFocus
              />
            </div>
            <p className="field-hint" id="login-hint">
              We look this up on our server. No AI model sees your number.
            </p>

            {shownError ? (
              <div className="login-error" id="login-error" role="alert">
                <AlertIcon size={17} />
                <span>{shownError}</span>
              </div>
            ) : null}

            <button className="primary-button login-submit" type="submit" disabled={submitting}>
              <span>{submitting ? "Verifying…" : "Continue"}</span>
              {submitting ? (
                <span className="spinner spinner-dark" aria-hidden="true" />
              ) : (
                <ArrowRightIcon size={17} />
              )}
            </button>
          </form>

          <div className="demo-block">
            <div className="demo-heading">
              <p className="section-label">Synthetic demo accounts</p>
              <span>Tap to fill the field</span>
            </div>
            <div className="demo-list">
              {demoAccounts.map((account) => {
                const displayName = account.name || account.phone;
                return (
                  <button
                    key={account.phone}
                    type="button"
                    className="demo-account"
                    onClick={() => useDemo(account)}
                    aria-label={`Use demo account ${displayName}, ${account.phone}, ${account.note}`}
                    disabled={submitting}
                  >
                    <span className="avatar avatar-sm" aria-hidden="true">
                      {initialsFor(displayName)}
                    </span>
                    <span className="demo-account-text">
                      <strong>{displayName}</strong>
                      <span>{account.note}</span>
                    </span>
                    <span className="demo-phone">{account.phone}</span>
                  </button>
                );
              })}
            </div>
            {demoState === "loading" ? (
              <p className="field-hint demo-state" role="status">
                Loading demo accounts…
              </p>
            ) : null}
            {demoState === "error" ? (
              <p className="field-hint demo-state" role="status">
                Demo account names are unavailable right now. You can still type a phone
                number above.
              </p>
            ) : null}
          </div>

          <div className="login-foot">
            <span className={`status-pill ${health}`} role="status" aria-live="polite">
              <span className={`status-dot ${health}`} aria-hidden="true" />
              {HEALTH_LABEL[health] || HEALTH_LABEL.checking}
            </span>
            <span className="login-foot-note">
              Demo login · Classroom phone verification is not production authentication.{" "}
              <a className="staff-link" href="/staff">
                Staff console
              </a>
            </span>
          </div>
        </div>
      </section>
    </div>
  );
}
