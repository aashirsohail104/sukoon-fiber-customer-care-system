import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiChatRequests, apiLogout, apiNewChat, streamChat } from "./api.js";
import {
  AlertIcon,
  ArrowRightIcon,
  BrandMark,
  CheckIcon,
  ClockIcon,
  LockIcon,
  LogoutIcon,
  PlusIcon,
  ReceiptIcon,
  SendIcon,
  ShieldCheckIcon,
  SpeedIcon,
  TicketIcon,
  WifiOffIcon,
} from "./icons.jsx";

const PENDING_APPROVAL_TEXT =
  "Your credit request has been sent to a Sukoon Fiber staff member for approval. " +
  "No credit has been issued yet: a staff member must approve it before any credit is recorded.";

const PHASE_LABELS = {
  understanding: "Understanding your request",
  checking_service: "Checking your service status",
  writing_reply: "Writing a reply",
};

const HEALTH_LABEL = {
  online: "Service online",
  offline: "Service unreachable",
  checking: "Connecting…",
};

const SUGGESTIONS = [
  {
    label: "Internet is down",
    hint: "Report an outage or open a ticket",
    message: "My internet is down.",
    Icon: WifiOffIcon,
  },
  {
    label: "Slow connection",
    hint: "Tell us about slow speeds",
    message: "My internet speed is very slow, especially in the evening.",
    Icon: SpeedIcon,
  },
  {
    label: "Billing or credit",
    hint: "Ask about a charge or a credit",
    message: "I have a question about my bill.",
    Icon: ReceiptIcon,
  },
  {
    label: "Ticket status",
    hint: "See updates on your open tickets",
    message: "What is the status of my tickets?",
    Icon: TicketIcon,
  },
];

let messageSequence = 0;
function nextMessageId() {
  messageSequence += 1;
  return `msg-${Date.now().toString(36)}-${messageSequence}`;
}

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

function AssistantAvatar() {
  return (
    <span className="assistant-avatar" aria-hidden="true">
      <BrandMark size={27} />
    </span>
  );
}

function MessageRow({ message }) {
  if (message.role === "pending") {
    return (
      <div className="message-row assistant">
        <AssistantAvatar />
        <div className="pending-card" role="status">
          <div className="pending-head">
            <span className="pending-icon" aria-hidden="true">
              <ClockIcon size={17} />
            </span>
            <span>Staff approval required</span>
          </div>
          <p>{message.text}</p>
          <p className="pending-foot">No credit is recorded until a staff member approves it.</p>
        </div>
      </div>
    );
  }
  if (message.role === "user") {
    return (
      <div className="message-row user">
        <div className="bubble user-bubble">{message.text}</div>
      </div>
    );
  }
  return (
    <div className="message-row assistant">
      <AssistantAvatar />
      <div className={`bubble assistant-bubble${message.tone === "error" ? " error-bubble" : ""}`}>
        <p className="bubble-text">{message.text}</p>
        {message.note ? <p className="bubble-note">{message.note}</p> : null}
      </div>
    </div>
  );
}

function formatDecisionTime(value) {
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

function RequestRow({ request }) {
  if (request.status === "pending") {
    return (
      <div className="message-row assistant">
        <AssistantAvatar />
        <div className="pending-card" role="status">
          <div className="pending-head">
            <span className="pending-icon" aria-hidden="true">
              <ClockIcon size={17} />
            </span>
            <span>Staff approval required</span>
          </div>
          <p>{PENDING_APPROVAL_TEXT}</p>
          <p className="pending-foot">No credit is recorded until a staff member approves it.</p>
        </div>
      </div>
    );
  }

  const rejected = request.status === "rejected";
  const failed = request.status === "error";
  const approved = request.status === "approved";
  const label = rejected
    ? "Credit request rejected"
    : approved
      ? "Credit request approved"
      : "Credit request update";
  const fallback = rejected
    ? "A staff member rejected this credit request. No credit was issued."
    : approved
      ? "Your credit request was approved by a staff member."
      : "Your credit request could not be completed. No credit was issued.";
  const detail = request.result_message || fallback;
  const foot = [];
  if (rejected || failed) foot.push("No credit was recorded.");
  if (request.decided_by) foot.push(`Reviewed by ${request.decided_by}.`);
  const decidedTime = formatDecisionTime(request.decided_at);
  if (decidedTime) foot.push(decidedTime);

  return (
    <div className="message-row assistant">
      <AssistantAvatar />
      <div
        className={`pending-card request-decision ${rejected || failed ? "request-rejected" : approved ? "request-approved" : ""}`}
        role="status"
      >
        <div className="pending-head">
          <span className="pending-icon" aria-hidden="true">
            {rejected || failed ? <AlertIcon size={17} /> : <CheckIcon size={17} />}
          </span>
          <span>{label}</span>
        </div>
        <p>{detail}</p>
        {foot.length ? <p className="pending-foot">{foot.join(" ")}</p> : null}
      </div>
    </div>
  );
}

function Welcome({ firstName, disabled, onSend }) {
  return (
    <section className="welcome" aria-labelledby="welcome-title">
      <div className="welcome-mark" aria-hidden="true">
        <BrandMark size={46} />
      </div>
      <p className="eyebrow">Sukoon Fiber support</p>
      <h1 id="welcome-title">Hello, {firstName}.</h1>
      <p className="welcome-copy">
        Tell us what&apos;s happening with your fiber connection or your bill. We&apos;ll
        check your account, open or reuse a ticket, and keep you updated.
      </p>
      <p className="welcome-principle">
        <LockIcon size={14} />
        <span>No credit is issued without a staff member&apos;s approval.</span>
      </p>

      <div className="suggestions" role="group" aria-label="Suggested messages">
        {SUGGESTIONS.map(({ label, hint, message, Icon }) => (
          <button
            key={label}
            type="button"
            className="suggestion"
            onClick={() => onSend(message)}
            disabled={disabled}
          >
            <span className="suggestion-icon" aria-hidden="true">
              <Icon size={18} />
            </span>
            <span className="suggestion-text">
              <strong>{label}</strong>
              <span>{hint}</span>
            </span>
            <ArrowRightIcon size={16} className="suggestion-arrow" />
          </button>
        ))}
      </div>
    </section>
  );
}

function PendingNotice({ onNewChat, resetting }) {
  return (
    <div className="approval-bar" role="status">
      <span className="approval-bar-icon" aria-hidden="true">
        <ClockIcon size={19} />
      </span>
      <div className="approval-bar-text">
        <strong>Waiting for staff approval</strong>
        <span>
          A credit request is paused for a Sukoon Fiber staff member. This conversation
          can continue once they review it.
        </span>
      </div>
      <button
        type="button"
        className="secondary-button"
        onClick={onNewChat}
        disabled={resetting}
      >
        {resetting ? "Starting…" : "New conversation"}
      </button>
    </div>
  );
}

export default function ChatView({ customer, health, onSignedOut, onSessionExpired }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [streaming, setStreaming] = useState(null);
  const [pendingApproval, setPendingApproval] = useState(false);
  const [requests, setRequests] = useState([]);
  const [resetting, setResetting] = useState(false);
  const [banner, setBanner] = useState("");

  const scrollRef = useRef(null);
  const textareaRef = useRef(null);
  const abortRef = useRef(null);

  const firstName = customer.name.trim().split(/\s+/)[0] || customer.name;
  const initials = initialsFor(customer.name);
  const canSend = !busy && !pendingApproval && input.trim().length > 0;
  const historyRequests = requests.filter(
    (item) => !item.in_current_session && item.status !== "pending",
  );
  const sessionRequests = requests.filter((item) => item.in_current_session);

  const syncRequests = useCallback(async () => {
    try {
      const data = await apiChatRequests();
      const list = Array.isArray(data?.requests) ? data.requests : [];
      setRequests(list);
      setPendingApproval(
        list.some((item) => item.status === "pending" && item.in_current_session),
      );
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onSessionExpired();
      }
    }
  }, [onSessionExpired]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  // Keep the customer's own request status in sync with staff decisions. Polls
  // pause while a chat turn is streaming and resume as soon as it ends.
  useEffect(() => {
    if (busy) return undefined;
    syncRequests();
    const timer = window.setInterval(syncRequests, 5000);
    return () => window.clearInterval(timer);
  }, [busy, syncRequests]);

  // Auto-grow the composer up to a comfortable height.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 164)}px`;
  }, [input]);

  // Keep the newest message in view.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    el.scrollTo({ top: el.scrollHeight, behavior: reduce ? "auto" : "smooth" });
  }, [messages.length, requests.length]);

  // Follow streamed text when the reader is already near the bottom.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || !streaming) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (distance < 220) el.scrollTop = el.scrollHeight;
  }, [streaming?.text, streaming?.phase, streaming]);

  const send = async (rawText) => {
    const text = String(rawText || "").trim();
    if (!text || busy || pendingApproval) return;

    setBanner("");
    setInput("");
    setBusy(true);
    setStreaming({ text: "", phase: "" });

    const userMessage = { id: nextMessageId(), role: "user", text };
    setMessages((previous) => [...previous, userMessage]);

    const controller = new AbortController();
    abortRef.current = controller;

    let accumulated = "";
    let doneEvent = null;
    let pendingText = null;
    let errorText = null;
    let sawError = false;
    let sessionEnded = false;

    try {
      await streamChat(text, {
        signal: controller.signal,
        onEvent: (event) => {
          if (event.type === "phase") {
            setStreaming((current) => (current ? { ...current, phase: event.phase || "" } : current));
          } else if (event.type === "token") {
            accumulated += typeof event.text === "string" ? event.text : "";
            const nextText = accumulated;
            setStreaming((current) => (current ? { ...current, text: nextText } : current));
          } else if (event.type === "pending_approval") {
            pendingText = event.message || "Waiting for staff approval.";
          } else if (event.type === "error") {
            sawError = true;
            errorText = event.message || "Our system is busy. Please try again in a minute.";
            if (event.code === "session_ended") sessionEnded = true;
          } else if (event.type === "done") {
            doneEvent = event;
          }
        },
      });

      if (abortRef.current !== controller) return;
      if (sessionEnded) {
        onSessionExpired();
        return;
      }

      const donePending = Boolean(doneEvent && doneEvent.pending_approval);
      if (pendingText || donePending) {
        setPendingApproval(true);
        syncRequests();
      } else {
        const finalText = String((doneEvent && doneEvent.message) || accumulated || "").trim();
        setMessages((previous) => [
          ...previous,
          {
            id: nextMessageId(),
            role: "assistant",
            text:
              finalText ||
              errorText ||
              "Our system is busy. Please try again in a minute.",
            tone: sawError || !finalText ? "error" : undefined,
          },
        ]);
      }
    } catch (err) {
      if (err?.name === "AbortError" || abortRef.current !== controller) return;
      if (err instanceof ApiError && err.status === 401) {
        onSessionExpired();
        return;
      }
      const message =
        err instanceof ApiError
          ? err.message
          : "We could not reach Sukoon Fiber support. Check your connection and try again.";
      if (accumulated.trim()) {
        setMessages((previous) => [
          ...previous,
          {
            id: nextMessageId(),
            role: "assistant",
            text: accumulated.trim(),
            tone: "error",
            note: message,
          },
        ]);
      } else {
        setMessages((previous) => [
          ...previous,
          { id: nextMessageId(), role: "assistant", text: message, tone: "error" },
        ]);
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
        setStreaming(null);
        setBusy(false);
        window.setTimeout(() => textareaRef.current?.focus(), 0);
      }
    }
  };

  const handleNewChat = async () => {
    if (busy || resetting) return;
    setResetting(true);
    setBanner("");
    try {
      await apiNewChat();
      setMessages([]);
      setPendingApproval(false);
      setRequests([]);
      setStreaming(null);
      setInput("");
      syncRequests();
      window.setTimeout(() => textareaRef.current?.focus(), 0);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onSessionExpired();
        return;
      }
      setBanner(
        err instanceof ApiError
          ? err.message
          : "We could not start a new conversation. Please try again.",
      );
    } finally {
      setResetting(false);
    }
  };

  const handleLogout = async () => {
    abortRef.current?.abort();
    abortRef.current = null;
    try {
      await apiLogout();
    } catch {
      // The local session is cleared even if the server cannot be reached.
    }
    onSignedOut();
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    if (canSend) send(input);
  };

  const handleKeyDown = (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (canSend) send(input);
    }
  };

  const phaseLabel = streaming?.phase
    ? PHASE_LABELS[streaming.phase] || "Working on your request"
    : "Thinking";

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Account and conversation controls">
        <div className="sidebar-top">
          <div className="brand-lockup">
            <BrandMark size={34} />
            <div className="brand-copy">
              <span className="brand-name">Sukoon Fiber</span>
              <span className="brand-sub">Customer Care</span>
            </div>
          </div>
          <button
            type="button"
            className="new-chat-button"
            onClick={handleNewChat}
            disabled={busy || resetting}
          >
            <PlusIcon size={16} />
            <span>{resetting ? "Starting…" : "New conversation"}</span>
          </button>
        </div>

        <div className="sidebar-section">
          <p className="section-label">Signed in</p>
          <div className="account-card">
            <span className="avatar" aria-hidden="true">
              {initials}
            </span>
            <div className="account-text">
              <strong>{customer.name}</strong>
              <span>{customer.plan}</span>
              <span>{customer.area}</span>
            </div>
            <span className="verified-badge" title="Verified session" aria-label="Verified session">
              <ShieldCheckIcon size={16} />
            </span>
          </div>
        </div>

        <div className="sidebar-section sidebar-promise">
          <p className="section-label">How we help</p>
          <ul className="promise-list">
            <li>
              <span className="promise-icon" aria-hidden="true">
                <TicketIcon size={17} />
              </span>
              <div>
                <strong>One fault, one ticket</strong>
                <span>Open issues are reused for the same category.</span>
              </div>
            </li>
            <li>
              <span className="promise-icon" aria-hidden="true">
                <ShieldCheckIcon size={17} />
              </span>
              <div>
                <strong>No money without a human</strong>
                <span>Credits pause for staff approval every time.</span>
              </div>
            </li>
            <li>
              <span className="promise-icon" aria-hidden="true">
                <LockIcon size={15} />
              </span>
              <div>
                <strong>Private by default</strong>
                <span>CNIC and email are masked from AI.</span>
              </div>
            </li>
          </ul>
        </div>

        <div className="sidebar-foot">
          <button type="button" className="ghost-button" onClick={handleLogout}>
            <LogoutIcon size={17} />
            <span>Sign out</span>
          </button>
        </div>
      </aside>

      <div className="chat-column">
        <header className="mobile-bar">
          <div className="brand-lockup brand-lockup-mobile">
            <BrandMark size={29} />
            <span className="brand-name">Sukoon Fiber</span>
          </div>
          <div className="mobile-actions">
            <button
              type="button"
              className="icon-button"
              onClick={handleNewChat}
              disabled={busy || resetting}
              aria-label="New conversation"
              title="New conversation"
            >
              <PlusIcon size={19} />
            </button>
            <button
              type="button"
              className="icon-button"
              onClick={handleLogout}
              aria-label="Sign out"
              title="Sign out"
            >
              <LogoutIcon size={19} />
            </button>
          </div>
        </header>
        <div className="mobile-context">
          <span className="avatar avatar-sm" aria-hidden="true">
            {initials}
          </span>
          <span className="mobile-context-name">{customer.name}</span>
          <span className="mobile-context-meta">
            {customer.plan} · {customer.area}
          </span>
          <span
            className={`status-dot ${health}`}
            role="status"
            aria-label={HEALTH_LABEL[health] || HEALTH_LABEL.checking}
            title={HEALTH_LABEL[health] || HEALTH_LABEL.checking}
          />
        </div>

        <header className="chat-topbar">
          <div className="topbar-copy">
            <span className="topbar-title">Customer care</span>
            <span className="topbar-sub">
              {customer.plan} <span aria-hidden="true">·</span> {customer.area}
            </span>
          </div>
          <span className={`status-pill ${health}`} role="status" aria-live="polite">
            <span className={`status-dot ${health}`} aria-hidden="true" />
            {HEALTH_LABEL[health] || HEALTH_LABEL.checking}
          </span>
        </header>

        <div className="chat-scroll" ref={scrollRef}>
          <div className="chat-stream" role="log" aria-live="polite" aria-label="Conversation with Sukoon Fiber support">
            {messages.length === 0 && !streaming ? (
              <Welcome firstName={firstName} disabled={busy} onSend={send} />
            ) : null}

            {historyRequests.map((request) => (
              <RequestRow key={request.id} request={request} />
            ))}

            {messages.map((message) => (
              <MessageRow key={message.id} message={message} />
            ))}

            {sessionRequests.map((request) => (
              <RequestRow key={request.id} request={request} />
            ))}

            {streaming ? (
              <div className="message-row assistant">
                <AssistantAvatar />
                <div className="bubble assistant-bubble streaming-bubble">
                  {streaming.text ? (
                    <p className="bubble-text">
                      {streaming.text}
                      <span className="stream-caret" aria-hidden="true" />
                    </p>
                  ) : (
                    <div className="thinking" role="status">
                      <span className="thinking-dots" aria-hidden="true">
                        <i />
                        <i />
                        <i />
                      </span>
                      <span>{phaseLabel}</span>
                    </div>
                  )}
                  {streaming.text && streaming.phase && streaming.phase !== "writing_reply" ? (
                    <p className="stream-phase">{phaseLabel}…</p>
                  ) : null}
                </div>
              </div>
            ) : null}
          </div>
        </div>

        <div className="composer-region">
          {banner ? (
            <div className="inline-banner" role="alert">
              <AlertIcon size={17} />
              <span>{banner}</span>
            </div>
          ) : null}

          {pendingApproval ? (
            <PendingNotice onNewChat={handleNewChat} resetting={resetting} />
          ) : null}

          <form className="composer" onSubmit={handleSubmit}>
            <div className={`composer-shell${busy || pendingApproval ? " is-disabled" : ""}`}>
              <label className="sr-only" htmlFor="composer-input">
                Message Sukoon Fiber support
              </label>
              <textarea
                ref={textareaRef}
                id="composer-input"
                name="message"
                rows={1}
                maxLength={4000}
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={
                  pendingApproval
                    ? "Waiting for staff approval…"
                    : busy
                      ? "Sukoon Fiber is replying…"
                      : "Message Sukoon Fiber…"
                }
                disabled={busy || pendingApproval}
                autoComplete="off"
              />
              <button
                type="submit"
                className="send-button"
                aria-label="Send message"
                title="Send message"
                disabled={!canSend}
              >
                <SendIcon size={18} />
              </button>
            </div>
            <div className="composer-meta">
              <span>
                Enter to send <span aria-hidden="true">·</span> Shift + Enter for a new line
                {input.length > 3500 ? ` · ${input.length}/4000` : ""}
              </span>
              <span className="composer-trust">
                <LockIcon size={12} />
                Credits always need staff approval
              </span>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
}
