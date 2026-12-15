# Sukoon Fiber Customer Care System

> **One fault. One ticket per customer and category. No money without a human.**

An AI-assisted customer care desk for a fictional fiber ISP, built with **Python + LangChain + LangGraph + Gemini Developer API + Neon PostgreSQL**, exposed through a minimal **FastAPI** API and a custom premium near-black **React + Vite** interface.

> **Implementation override (user decision, 2026-12-15):** the original specification named Chainlit as the browser UI. Chainlit was removed and replaced by FastAPI (`src/sukoon/api.py`) + React/Vite (`frontend/`) while preserving all business logic, database security, customer authorization, PII guardrails, and human credit approval. Provider credentials were not available during delivery, so live Neon/Gemini/LangSmith calls remain **BLOCKED BY EXTERNAL CREDENTIAL** (see [Verification status](#verification-status)).

---

## Verification status (2026-12-15)

| Check | Result | Evidence |
|---|---|---|
| Backend offline test suite (fake model/repo, `InMemorySaver`) | **PASS** | `85 passed, 3 skipped` (`pytest -q`) |
| Live Neon DB + checkpointer tests | **BLOCKED BY EXTERNAL CREDENTIAL** | `DATABASE_URL` not configured; skipped with the required reason |
| Live Gemini test | **BLOCKED BY EXTERNAL CREDENTIAL** | `GEMINI_API_KEY` / `MODEL` not configured; skipped with the required reason |
| LangSmith tracing | **BLOCKED BY EXTERNAL CREDENTIAL** | `LANGSMITH_API_KEY` not configured (`scripts/verify_integrations.py`) |
| Mermaid graph validation (`scripts/graph_mermaid.py`) | **PASS** | Exit 0, all ingress/triage/check/fault/status/refuse/billing nodes and edges |
| Offline credit HITL demo (`scripts/demo_credit.py`) | **PASS** | Approve 1,000 → 1 row with server approver; reject 500 → no row; approve 5,000 → tool rejects, no row |
| React production build (`npm run build` in `frontend/`) | **PASS** | `dist/index.html`, CSS + JS bundles emitted |
| Built SPA served by FastAPI (injected fakes) | **PASS** | `/` + `/assets/*.js` + `/favicon.svg` 200; login cookie; live SSE fault turn created ticket 1005 (8/2/5/7/0); new-chat + logout verified |
| Real browser visual / manual responsive check | **NOT PERFORMED** | No browser session was run; responsive CSS and reduced-motion rules exist but are not visually verified |
| Live end-to-end backend (`uvicorn sukoon.api:app`) | **BLOCKED BY EXTERNAL CREDENTIAL** | No `.env` exists in the project root and required variables are absent from the process environment |

No live integration or browser behavior is claimed beyond the evidence above.

---

## Stack

| Layer | Technology |
|---|---|
| Runtime | Python 3.12 (uv), Node 24 + npm (frontend build) |
| Orchestration | LangGraph `StateGraph` (`MessagesState`), LangChain `create_agent`, `langchain-core` middleware |
| LLM | Gemini Developer API via `langchain-google-genai` `ChatGoogleGenerativeAI`; model ID from `MODEL` (`.env.example`: `gemini-4-hydrogen`); `vertexai=False`; no OpenAI, no Vertex AI |
| Database | Neon PostgreSQL via `psycopg` 3 (parameterized SQL only, SQL isolated in repository layer) |
| Persistence | `PostgresSaver` (sync terminal) / `AsyncPostgresSaver` (FastAPI lifespan, `setup()` once) |
| API | FastAPI + uvicorn; server-side opaque session cookie; SSE chat stream |
| Frontend | React 19 + Vite 8, hand-written CSS (near-black Apple-inspired design, system fonts, responsive, reduced-motion support), zero UI framework |
| Removed | Chainlit (dependency and `.chainlit/` state removed) |
| Tests | pytest + pytest-asyncio, deterministic fakes + external-credential-gated integration tests |

---

## Business rules enforced in code

1. **Exactly-once open ticket per customer and category.** `sql/schema.sql` defines
   `one_open_ticket_per_category ON tickets (customer_id, category) WHERE status <> 'resolved';`
   Ticket creation is one atomic parameterized statement:
   `INSERT ... ON CONFLICT (customer_id, category) WHERE status <> 'resolved' DO NOTHING RETURNING ...`.
   On conflict the existing unresolved row is read; the ticket and its initial `ticket_events` row commit in the same transaction. Re-submitting reuses the open ticket (customer 1 → ticket 1001; customer 2 → new ticket 1005 linked to the Gulshan-e-Iqbal outage + ETA).
2. **No money without a human.** `issue_credit(ticket_id, amount)` is paused **before execution** by `HumanInTheLoopMiddleware`.
   - Before approval: no credit row exists and the customer is not told the credit succeeded.
   - Reject: no row; reply asks for further review.
   - Approve: the tool runs with the **server-configured** approver identity (`DEMO_APPROVER_NAME`, default `Demo Staff Approver`) and writes exactly one row.
   - Excessive amount even after approval: the tool re-validates ownership and the monthly-fee cap and refuses; no row is written.
   - The model never supplies `customer_id` or `approved_by`; those are injected via `DeskContext`/`ToolRuntime` and server closures.
3. **Ownership in SQL.** Ticket reads/updates include `customer_id = %s`; a customer cannot read or credit another customer's ticket (customer 7 cannot act on ticket 1001; customer 3 cannot read ticket 1003).
4. **PII masking before any model sees text.** `PIIMiddleware` masks emails and CNIC numbers at ingress; triage also redacts defensively. Captured-model-input tests prove raw email/CNIC never reach the model or checkpointed state.
5. **Guardrails.** Deterministic off-topic refusal and clear ticket-status shortcut in plain Python with **zero model calls**; tool/DB errors and model-call-limit exhaustion become safe customer messages (`Our system is busy. Please try again in a minute.`), never raw tracebacks or internal diagnostics.
6. **Dynamic, non-PII prompt context.** Triage/fault/billing prompts include name, plan, area, active outage, and visit availability (Asia/Karachi, 09:00–21:00; outside hours never promises today/next morning) — never CNIC, email, or phone.
7. **Flow:** ingress (PII + shortcuts) → `triage` (structured route) → parallel `check_outage` + `check_tickets` (fan-in facts) → `fault` agent (`check_outage`, `open_ticket`), or `billing` agent (`open_ticket`, `get_ticket_status`, `issue_credit` + HITL); plain `status` and `refuse` nodes.
8. **Persistence.** Checkpoints are stored per customer conversation thread (`web:{customer_id}:{session_id}`, terminal `terminal:{customer_id}:{session_id}`); a fresh session never shares a thread.

---

## Architecture

```text
React + Vite SPA (frontend/)
   │  fetch /api/* (same-origin cookie, SSE)
   ▼
FastAPI (src/sukoon/api.py)
   │  phone lookup (plain Python, no LLM) → HttpOnly session cookie
   │  POST /api/chat → SSE events: phase | token | pending_approval | error | done
   ▼
stream_chat_turn (src/sukoon/chat.py) — filters phases/tokens, hides tool calls & internal state
   ▼
LangGraph StateGraph (src/sukoon/graph.py)  ◄──►  PostgresSaver / InMemorySaver
   ingress → triage → (check_outage ∥ check_tickets) → fault
                 ├──────────────────────────────────► billing (HITL)
                 ├──────────────────────────────────► status (plain Python)
                 └──────────────────────────────────► refuse (plain Python)
   ▼
Tools (ToolRuntime, DeskContext) → SukoonRepository → Neon PostgreSQL
```

Backend module map (`src/sukoon/`):

| Module | Responsibility |
|---|---|
| `config.py` | Pydantic settings (`SecretStr`), validation, Gemini model factory, LangSmith config, `ConfigError` with variable names only |
| `clock.py`, `prompts.py` | Injectable clock/timezone, visit-window rules, dynamic snapshot + current-turn facts |
| `guardrails.py`, `middleware.py`, `auth.py` | Fixed messages, off-topic matcher, CNIC/email masking, agent middleware stack, phone auth/thread IDs |
| `models.py`, `db.py`, `repository.py` | Domain models, direct URL connection, parameterized SQL repository |
| `tools.py`, `agents.py`, `graph.py` | 4 runtime-bound tools, triage/fault/billing agents, top-level graph and routing |
| `checkpointer.py`, `demo.py`, `fakes.py` | Saver lifecycle, terminal HITL demo, deterministic fakes |
| `chat.py`, `api.py` | Stream filter, FastAPI app factory, sessions, SSE, static SPA serving |

SQL: `sql/schema.sql`, `sql/seed.sql` (synthetic seed: 8 customers, 2 outages, 4 tickets, 6 ticket events, 0 credits; phones `0300-0000101`–`0300-0000108`; open no-internet ticket 1001 for customer 1; billing ticket 1003 for customer 7; active Gulshan-e-Iqbal outage with ETA `now() + interval '3 hours'`; resolved G-11 outage).

---

## Setup

### 1. Environment

```powershell
# from D:\SUKOON FIRBE PROJECT
Copy-Item .env.example .env
# edit .env: DATABASE_URL, GEMINI_API_KEY, MODEL (never commit .env)
uv sync
```

Required variables: `DATABASE_URL`, `GEMINI_API_KEY`, `MODEL`. Optional: `LANGSMITH_API_KEY`, `LANGSMITH_TRACING`, `LANGSMITH_PROJECT`, `DEMO_APPROVER_NAME`, `APP_TIMEZONE`, `GEMINI_TIMEOUT_SECONDS`, `GEMINI_MAX_RETRIES`, `MODEL_CALL_RUN_LIMIT`.

> **Current workspace note:** `.env` is absent and none of these variables are present in the process environment. `.env` is gitignored; the app fails fast with a `ConfigError` naming only missing variables.

### 2. Database (Neon)

```powershell
uv run python scripts/check_db.py     # connectivity check, no secrets printed
uv run python scripts/init_db.py      # applies schema.sql + seed.sql in one transaction
uv run python scripts/counts.py       # expects customers 8, outages 2, tickets 4, ticket_events 6, credits 0
```

The schema and seed are idempotent-friendly for a fresh database; `init_db.py` also advances ticket/event identity sequences past seeded IDs.

### 3. Run the app

Backend (production mode needs `.env`):

```powershell
uv run uvicorn sukoon.api:app --host 127.0.0.1 --port 8000
```

Frontend:

```powershell
cd frontend
npm install
npm run dev        # Vite dev server on :5173, proxies /api → http://127.0.0.1:8000
# or production build served by FastAPI:
npm run build      # emits frontend/dist (index.html + assets/)
```

With `frontend/dist` built, FastAPI serves the SPA at `/` and `/assets/*`; API routes remain under `/api/*` and docs at `/docs`. The frontend build pins the Windows rolldown native binding in `optionalDependencies` (`@rolldown/binding-win32-x64-msvc`); other platforms resolve their own binding automatically.

### 4. Terminal demo and scripts

```powershell
uv run python -m sukoon.demo          # terminal chat + HITL approve/reject (needs .env)
uv run python scripts/demo_credit.py  # offline fake-model credit demonstration
uv run python scripts/graph_mermaid.py
uv run python scripts/verify_integrations.py
```

### 5. Tests

```powershell
uv run pytest -q
```

Current result: **85 passed, 3 skipped** — the three skips are the external-credential tests, each reporting `BLOCKED BY EXTERNAL CREDENTIAL: <missing variable>` (`DATABASE_URL` ×2, `GEMINI_API_KEY/MODEL`). No test makes a network call.

---

## API summary

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Service health/version |
| `POST /api/auth/login` `{ "phone": "..." }` | Server-side phone lookup; sets HttpOnly `sukoon_session` cookie; unknown number → 401 with fixed refusal and zero model calls; extra fields rejected (422) |
| `GET /api/auth/session` | Current verified customer (id, name, area, plan) or 401 |
| `POST /api/auth/logout` | Invalidates session and clears cookie |
| `POST /api/chat/new` | Starts a fresh conversation thread for the same verified customer (also clears pending-approval state) |
| `POST /api/chat` `{ "message": "..." }` | SSE stream of `phase`, `token`, `pending_approval`, `error`, `done` events; browser-supplied `customer_id`/extra fields rejected with 422 |

When a credit request is paused for staff approval, the web session shows a pending-approval notice and refuses further graph turns on that thread until the customer starts a new conversation. Web customers cannot approve credits; approval happens only in the terminal/staff workflow.

## Frontend

Single-page React app (`frontend/src/`):

- `LoginView.jsx` — Apple-inspired split login: product story, verified phone-number form, three one-tap synthetic demo accounts (`0300-0000101`, `0300-0000102`, `0300-0000107`), live service-status pill.
- `ChatView.jsx` — support workspace with account sidebar (customer, plan, area), new conversation, sign out; empty-state quick topics; streaming assistant bubble with phase labels; pending-approval card and disabled composer while awaiting staff; error banners; auto-growing composer; responsive mobile header/context bar.
- `api.js` — same-origin fetch client, SSE frame parser over `ReadableStream`, safe error mapping.
- `styles.css` — deep-black (`#050506`) palette, graphite surfaces, hairline borders, SF-style system typography, restrained motion, `prefers-reduced-motion` support, breakpoints at 1080/920/640/560/380 px.

Design provenance: the required frontend design skill (`ui-ux-pro-max`) was loaded and queried for a premium dark support-chat direction before any UI code was written; the implementation follows its dark-mode, contrast, spacing, typography, and motion guidance with a fully custom CSS layer.

## Known limitations

- Phone-number "login" is classroom-grade identification, not production authentication (no OTP/SSO).
- Credit approval is intentionally terminal/staff-only; the web UI displays a pending-approval notice without approve/reject buttons. The default approver name is a demonstration identity (`DEMO_APPROVER_NAME`).
- Keyword-based deterministic guardrails (off-topic matcher, status shortcut) are intentionally simple and may defer ambiguous messages to the model.
- Live Neon, Gemini, LangSmith, and real-browser visual verification require credentials and a browser session, and were not possible in this environment.
- `frontend/dist` is generated by the build (gitignored); run `npm run build` before serving the UI from FastAPI.
- Web sessions are process-local and currently have no server-side expiry/eviction (the 12-hour cookie max-age is client-side); a single-worker deployment is assumed. The read-only reviewer also noted two non-blocking edge cases around an aborted pending-approval stream and "New conversation" waiting on an in-flight stream — recorded in `specs/001-sukoon-fiber-customer-care-system/tasks.md` under Review Follow-ups. No critical or high severity findings were reported.
