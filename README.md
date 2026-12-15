# Sukoon Fiber Customer Care System

> **One fault. One ticket per customer and category. No money without a human.**

An AI-assisted customer care desk for a fictional fiber ISP, built with **Python + LangChain + LangGraph + Gemini Developer API + Neon PostgreSQL**, exposed through a minimal **FastAPI** API and a custom premium near-black **React + Vite** interface.

> **Implementation override (user decision, 2026-12-15):** the original specification named Chainlit as the browser UI. Chainlit was removed and replaced by FastAPI (`src/sukoon/api.py`) + React/Vite (`frontend/`) while preserving all business logic, database security, customer authorization, PII guardrails, and human credit approval. Credentials were later supplied from `.venv/.ENV` and migrated to the gitignored project-root `.env`; Gemini and PostgreSQL were live-verified, while **Neon cloud** and **LangSmith** remain unverified/blocked (see [Verification status](#verification-status)).

---

## Verification status (2026-12-15, live local verification completed)

Live credentials were supplied from a stray `.venv/.ENV` key (migrated into the gitignored project-root `.env` and the stray copy removed). No Neon `DATABASE_URL` was provided, so a **local PostgreSQL 16.2** instance (embedded `pgserver`, dev-only dependency, data in `.localdb/pgdata`) was started and verified; **Neon cloud connectivity remains unverified**. `gemini-4-hydrogen` returned `503 UNAVAILABLE (high demand)` during live testing, so `.env` uses the working model `gemini-3.1-flash-lite`.

| Check | Result | Evidence |
|---|---|---|
| Backend test suite (offline + live DB + live Gemini enabled) | **PASS** | `pytest -q` → **88 passed, 0 skipped** |
| Live PostgreSQL connectivity, schema, seed counts | **PASS (local PostgreSQL 16.2)** | `check_db.py`, `init_db.py`, `counts.py`: customers 8, outages 2, tickets 4, ticket_events 6, credits 0; `partial_unique_index=EXACT` |
| Partial unique index behavior (live) | **PASS** | Duplicate unresolved customer 1 / `no_internet` insert → `UniqueViolation`; resolved duplicate allowed |
| Checkpoint tables (live) | **PASS** | `checkpoints, checkpoint_blobs, checkpoint_writes` present; external checkpointer restart test passed |
| Live Gemini call | **PASS** | `verify_integrations.py`: live response from `model=gemini-3.1-flash-lite`; external Gemini test passed |
| Live FastAPI + built SPA on localhost | **PASS** | `http://127.0.0.1:8000`: `/api/health` ok; `/` + JS/CSS/favicon 200; unknown phone 401; forged `customer_id` 422 |
| TinyFish MCP installation and connectivity | **PASS** | Installed with `opencode mcp add tinyfish --global --url https://agent.tinyfish.ai/mcp`; `opencode mcp list` → `✓ tinyfish connected`; MCP `search` + `fetch_content` returned TinyFish docs; `get_wallet` reachable |
| Browser-driven E2E via TinyFish MCP remote browser | **PASS** | Served the local app to TinyFish's browser through a temporary HTTPS tunnel (localtunnel; closed after tests; database re-seeded afterwards). **Login/UI:** heading "Fiber support, without the friction.", "Service online" pill, unknown phone `0300-9999999` showed the exact server refusal. **Customer 1 (`0300-0000101`):** signed in as Ayesha Khan / Sukoon Home 25 / Gulshan-e-Iqbal; status question returned unresolved tickets including #1001; "Tell me a joke" returned the exact off-topic refusal. **Customer 2 (`0300-0000102`):** Bilal Ahmed / Sukoon Home 50 / Gulshan-e-Iqbal; "My internet is down." → assistant reply opened **ticket #1009** linked to the active Gulshan-e-Iqbal outage with ETA and next-morning technician note (DB confirmed ticket #1009, customer 2, `no_internet`, `outage_id=1`; SSE `/api/chat` 200 in access log). **Customer 7 (`0300-0000107`):** Maryam Siddiqui / Sukoon Home 30 / Clifton; credit request showed "Staff approval required" card + "Waiting for staff approval" bar, composer disabled, no success claim; DB `credits = 0` |
| Live fault flow (real Gemini + real PostgreSQL) | **PASS** | Customer 2 "My internet is down." (HTTP/SSE probe) → new ticket linked to active outage; counts 8/2/5/7/0; 16 SSE events, tokens exactly equal `done.message`, no tool/internal leakage |
| Live reuse, status, off-topic (real Gemini + DB) | **PASS** | Customer 1 "My internet is down again." → reuses #1001, counts unchanged; status shortcut replied in 0.1 s mentioning #1001; "Tell me a joke" in 0.0 s returned the exact fixed refusal |
| Live pending credit approval (web) | **PASS** | Customer 7 credit request → `phase,pending_approval,done` only, `done.pending_approval=true`, credits 0; follow-up returned pending notice instantly with no new rows; `/api/chat/new` reset; logout → 401 |
| Live HITL credit persistence (real PostgreSQL) | **PASS** | Approve 1,000 → exactly 1 row (`ticket_id=1003, customer_id=7, amount=1000, approved_by='Ops Lead Zara'`); reject 500 → no row; approve 5,000 → tool rejects, no row |
| LangSmith tracing | **BLOCKED BY EXTERNAL CREDENTIAL** | `LANGSMITH_API_KEY` is empty and `LANGSMITH_TRACING=false` |
| Neon cloud PostgreSQL | **BLOCKED BY EXTERNAL CREDENTIAL** | No Neon `DATABASE_URL` supplied; local PostgreSQL 16.2 used instead |
| Human visual / responsive design review | **NOT PERFORMED** | Browser-driven flows were exercised by TinyFish MCP (remote Chromium), but a person has not manually reviewed layout/responsive breakpoints |
| Mermaid + offline credit demo scripts | **PASS** | `graph_mermaid.py` exit 0 (35 lines); `demo_credit.py` exit 0 (approve/reject/excessive checks true) |

The database was re-seeded to the pristine 8/2/4/6/0 state after live verification (including after the TinyFish browser runs), the temporary tunnel was closed, and the live server was left running at `http://127.0.0.1:8000`.

**TinyFish MCP note:** TinyFish's browser runs remotely and cannot reach `127.0.0.1`, so browser E2E used a temporary public localtunnel URL to the local server, and the tunnel was shut down after testing. The MCP entry itself is stored in OpenCode's global config (`~/.config/opencode/opencode.json`), not in this repository.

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

> **Current workspace note:** credentials live in the project-root `.env` (gitignored, never committed). The earlier key stored in `.venv/.ENV` was migrated into `.env` and the stray copy removed. `DATABASE_URL` currently points to a local embedded PostgreSQL 16 server (`scripts/local_db.py`); replace it with your Neon direct URL (with `sslmode`/`channel_binding` params) to use Neon. Active model is `gemini-3.1-flash-lite` because `gemini-4-hydrogen` returned 503 high-demand during live checks.

### Local PostgreSQL fallback (dev-only)

If no Neon URL is available, start the embedded PostgreSQL 16 server and initialise the schema:

```powershell
uv run python scripts/local_db.py --write-env   # starts pgserver, ensures `sukoon` DB, updates DATABASE_URL in .env
uv run python scripts/init_db.py
uv run python scripts/counts.py
```

Data is stored in `.localdb/pgdata` (gitignored). `pgserver` is a dev-only dependency; production should use Neon.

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
uv run uvicorn sukoon.api:app --host 127.0.0.1 --port 8000 --loop sukoon.api:selector_loop_factory
```

> **Windows note:** `--loop sukoon.api:selector_loop_factory` selects a `SelectorEventLoop`, which psycopg's async checkpointer requires; uvicorn's default Windows loop (`ProactorEventLoop`) fails at startup. The factory works on Linux/macOS too.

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

Current result: **88 passed, 0 skipped** — includes the live external tests against the configured local PostgreSQL and live Gemini (`gemini-3.1-flash-lite`). Without credentials those three tests skip with `BLOCKED BY EXTERNAL CREDENTIAL: <missing variable>` (verified earlier: 85 passed, 3 skipped). No test makes an unintentional network call.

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
- Live verification currently ran against local embedded PostgreSQL 16.2 and Gemini `gemini-3.1-flash-lite` (because `gemini-4-hydrogen` was returning 503 high demand); Neon cloud and LangSmith were not verified. A real-browser visual/responsive check was not performed.
- `frontend/dist` is generated by the build (gitignored); run `npm run build` before serving the UI from FastAPI.
- Web sessions are process-local and currently have no server-side expiry/eviction (the 12-hour cookie max-age is client-side); a single-worker deployment is assumed. The read-only reviewer also noted two non-blocking edge cases around an aborted pending-approval stream and "New conversation" waiting on an in-flight stream — recorded in `specs/001-sukoon-fiber-customer-care-system/tasks.md` under Review Follow-ups. No critical or high severity findings were reported.
