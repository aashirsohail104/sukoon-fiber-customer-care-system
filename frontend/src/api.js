/**
 * Small client for the Sukoon Fiber FastAPI backend.
 *
 * The browser never sends a customer id, approver, or thread id. Identity is
 * held in an HttpOnly session cookie issued by the server after phone lookup.
 */

export class ApiError extends Error {
  constructor(status, detail, code) {
    super(detail || "Something went wrong. Please try again.");
    this.name = "ApiError";
    this.status = status;
    this.detail = detail || "";
    this.code = code || "";
  }
}

const FALLBACK_BY_STATUS = {
  401: "Please verify your registered phone number to continue.",
  422: "Please enter a valid 10-digit Pakistani mobile number.",
  503: "Our system is busy. Please try again in a minute.",
};

async function toApiError(response) {
  let detail = "";
  let code = "";
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") {
      detail = body.detail;
    } else if (Array.isArray(body?.detail)) {
      // Pydantic validation errors: keep the message generic and friendly.
      detail = FALLBACK_BY_STATUS[422] || "";
    }
    if (typeof body?.code === "string") code = body.code;
  } catch {
    // Non-JSON error body: use a safe fallback below.
  }
  return new ApiError(
    response.status,
    detail || FALLBACK_BY_STATUS[response.status] || FALLBACK_BY_STATUS[503],
    code,
  );
}

async function requestJson(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      credentials: "same-origin",
      ...options,
    });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    throw new ApiError(0, "We could not reach the support service. Check your connection and try again.");
  }
  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return null;
  return response.json();
}

const JSON_HEADERS = { "Content-Type": "application/json" };

export function apiHealth(signal) {
  return requestJson("/api/health", { method: "GET", signal });
}

export function apiDemoAccounts() {
  return requestJson("/api/demo/accounts", { method: "GET" });
}

export function apiLogin(phone) {
  return requestJson("/api/auth/login", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ phone }),
  });
}

export function apiSession() {
  return requestJson("/api/auth/session", { method: "GET" });
}

export function apiLogout() {
  return requestJson("/api/auth/logout", { method: "POST" });
}

export function apiNewChat() {
  return requestJson("/api/chat/new", { method: "POST" });
}

export function apiChatRequests() {
  return requestJson("/api/chat/requests", { method: "GET" });
}

// -- staff approval console (separate HttpOnly cookie namespace) ------------

export function apiStaffLogin(accessCode) {
  return requestJson("/api/staff/login", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ access_code: accessCode }),
  });
}

export function apiStaffSession() {
  return requestJson("/api/staff/session", { method: "GET" });
}

export function apiStaffLogout() {
  return requestJson("/api/staff/logout", { method: "POST" });
}

export function apiStaffApprovals() {
  return requestJson("/api/staff/approvals", { method: "GET" });
}

export function apiStaffDecision(approvalId, decision) {
  return requestJson(`/api/staff/approvals/${encodeURIComponent(approvalId)}/decision`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ decision }),
  });
}

/**
 * POST a chat message and dispatch each server-sent JSON event to onEvent.
 * Resolves when the SSE stream ends. Tool calls and internal state are never
 * sent by the backend; only customer-facing events arrive here.
 */
export async function streamChat(message, { signal, onEvent }) {
  let response;
  try {
    response = await fetch("/api/chat", {
      method: "POST",
      credentials: "same-origin",
      headers: { ...JSON_HEADERS, Accept: "text/event-stream" },
      body: JSON.stringify({ message }),
      signal,
    });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    throw new ApiError(0, "We could not reach the support service. Check your connection and try again.");
  }
  if (!response.ok) throw await toApiError(response);
  if (!response.body) {
    throw new ApiError(0, "Streaming is not supported in this browser.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const consumeFrame = (frame) => {
    for (const line of frame.split("\n")) {
      if (!line.startsWith("data:")) continue;
      const data = line.slice(5).trim();
      if (!data) continue;
      let event;
      try {
        event = JSON.parse(data);
      } catch {
        continue;
      }
      if (event && typeof event === "object" && typeof event.type === "string") {
        onEvent(event);
      }
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      consumeFrame(frame);
      boundary = buffer.indexOf("\n\n");
    }
  }
  buffer += decoder.decode();
  if (buffer.trim()) consumeFrame(buffer.replace(/\r\n/g, "\n"));
}
