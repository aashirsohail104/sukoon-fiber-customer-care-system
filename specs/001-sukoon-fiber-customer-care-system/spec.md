# Feature Specification — Sukoon Fiber Customer Care System (SFCCS)

**Feature branch:** `001-sukoon-fiber-customer-care-system`  
**Status:** Approved for implementation after Phase 0 commit  
**Date:** 2026-12-15  
**Source of truth for behavior:** this document, interpreted under `.specify/memory/constitution.md`.

## 1. Purpose and Users

Sukoon Fiber is a fictional internet service provider serving Karachi, Lahore, and Islamabad. SFCCS is an AI-assisted customer-care and complaint-management application.

**Primary user:** an authenticated Sukoon Fiber customer using a browser chat or terminal demo.

**Secondary user:** a Sukoon Fiber staff approver who reviews and approves or rejects a proposed bill credit in the terminal demonstration.

**Business problems solved:**

1. Repeated messages about the same fault must not create duplicate unresolved tickets.
2. Customers must be able to check their own complaint status without staff help.
3. Bill credits must be consistent, auditable, and impossible without explicit human approval.

The product principle is: **"One fault. One ticket per customer and category. No money without a human."**

## 2. Scope

### In scope

- A terminal-runnable backend with deterministic tools, a LangGraph StateGraph, Gemini-based triage and specialist agents, and PostgreSQL persistence.
- A FastAPI + React/Vite browser interface with synthetic phone-number identification, server-side session cookies, progressive SSE streaming, and a custom premium dark theme. (User override, 2026-12-15: the original Chainlit UI was replaced by FastAPI `src/sukoon/api.py` + React `frontend/`; all backend, security, and approval requirements are preserved.)
- A Python repository layer over Neon PostgreSQL with schema, seed, counts, and verification scripts.
- Automated tests and terminal demonstrations for critical business behavior.

### Out of scope

- Real payment processing, refunds through banks/wallets, or invoice mutation.
- Real technician dispatch or field-visit booking; only visit-window messaging is produced.
- Real customer data, real CNIC/phone/email data, or production authentication (OTP/SSO).
- An approval-button UI in the web frontend; credit approval is a terminal/staff workflow for this MVP, and the web UI only displays a pending-approval notice.
- Chainlit (removed by user override), Vertex AI, OpenAI models, or any non-Gemini LLM provider.
- General-purpose assistant capabilities (homework, essays, cricket scores, jokes, coding help, news, etc.).

## 3. Glossary

| Term | Meaning |
|---|---|
| DeskContext | Trusted per-invocation runtime context containing `customer_id` and `channel`. |
| Active outage | An `outages` row with `status = 'active'`. |
| Unresolved ticket | A `tickets` row with `status <> 'resolved'`. |
| Ticket reuse | Returning the customer's existing unresolved ticket for the same category instead of inserting a new row. |
| Fault request | A complaint about internet availability or speed (`no_internet`, `slow_speed`). |
| Billing request | A billing complaint or bill-credit request (`billing`). |
| Visit window | Technician availability: 09:00–21:00 Asia/Karachi. |
| HITL | Human-in-the-loop approval before a sensitive tool executes. |
| PII | Email addresses and CNIC numbers in customer text. |

## 4. Functional Requirements

Requirement identifiers are stable references for `plan.md`, `tasks.md`, code, and tests.

### FR-001 — Configuration and secrets

- The application reads configuration from environment variables, optionally loaded from a local `.env` file.
- Required variables: `DATABASE_URL`, `GEMINI_API_KEY`, `MODEL`.
- Optional observability variables: `LANGSMITH_API_KEY`, `LANGSMITH_TRACING`, `LANGSMITH_PROJECT`.
- Optional demo variables: `DEMO_APPROVER_NAME`, `APP_TIMEZONE`, `GEMINI_TIMEOUT_SECONDS`, `GEMINI_MAX_RETRIES`.
- `.env` is ignored by Git; `.env.example` contains no real credentials.
- Startup fails with a clear, secret-free message if a required variable is missing.
- The direct Neon connection string is used for both application queries and LangGraph checkpointing; embedded query parameters are preserved.

**Acceptance:** loading settings with a missing `MODEL` reports the missing name but never prints any secret value; no secret appears in `git grep`.

### FR-002 — Database connectivity, schema, and seed data

- `db.py` opens psycopg connections using `DATABASE_URL` and provides explicit connection/transaction cleanup.
- `check_db.py` proves connectivity and prints PostgreSQL server version and database name without printing credentials.
- `schema.sql` creates exactly the five application tables below plus the exact partial unique index.
- `seed.sql` is idempotent for local reset and loads **8 customers, 2 outages, 4 tickets, 6 ticket events, 0 credits**.
- `counts.py` prints those five counts from the live database.

**Application tables:**

| Table | Required columns and constraints |
|---|---|
| `customers` | `id integer generated by default as identity primary key`, `name text not null`, `phone text not null unique`, `cnic text not null unique`, `email text not null`, `area text not null`, `plan text not null`, `monthly_fee integer not null check (monthly_fee > 0)` |
| `outages` | `id integer generated by default as identity primary key`, `area text not null`, `started_at timestamptz not null default now()`, `eta timestamptz null`, `status text not null check (status in ('active','resolved'))`, `note text` |
| `tickets` | `id integer generated by default as identity (start with 1001) primary key`, `customer_id integer not null references customers(id)`, `category text not null check (category in ('no_internet','slow_speed','billing','other'))`, `status text not null default 'open' check (status in ('open','in_progress','escalated','resolved'))`, `priority text not null default 'normal' check (priority in ('normal','high'))`, `summary text not null`, `outage_id integer null references outages(id)`, `created_at timestamptz not null default now()`, `updated_at timestamptz not null default now()` |
| `ticket_events` | `id integer generated by default as identity primary key`, `ticket_id integer not null references tickets(id) on delete cascade`, `at timestamptz not null default now()`, `kind text not null`, `note text not null` |
| `credits` | `id integer generated by default as identity primary key`, `ticket_id integer not null references tickets(id)`, `customer_id integer not null references customers(id)`, `amount integer not null check (amount > 0)`, `approved_by text not null check (length(trim(approved_by)) > 0)`, `created_at timestamptz not null default now()` |

**Critical index (exact):**

```sql
CREATE UNIQUE INDEX one_open_ticket_per_category
ON tickets (customer_id, category)
WHERE status <> 'resolved';
```

**Seed records (all synthetic):**

- Customers: 1 Ayesha Khan; 2 Bilal Ahmed; 3 Sana Malik; 4 Hamza Sheikh; 5 Zainab Fatima; 6 Usman Tariq; 7 Maryam Siddiqui; 8 Ali Raza. Phones are `0300-0000101` through `0300-0000108`. CNICs use the synthetic `42101-000000N-N` pattern. Emails use `first.last@example.com`. Areas include Gulshan-e-Iqbal (customers 1 and 2), G-11 (customers 6 and 8), and other Karachi/Lahore/Islamabad areas. Plan and `monthly_fee` values are defined in `seed.sql`.
- Outage 1: area `Gulshan-e-Iqbal`, status `active`, `started_at = now() - interval '2 hours'`, `eta = now() + interval '3 hours'`.
- Outage 2: area `G-11`, status `resolved`, with historical start/ETA.
- Ticket 1001: customer 1, `no_internet`, `open`, linked to outage 1.
- Ticket 1002: customer 4, `slow_speed`, `in_progress`, no outage.
- Ticket 1003: customer 7, `billing`, `escalated`, no outage.
- Ticket 1004: customer 6, `no_internet`, `resolved`, linked to outage 2.
- Six ticket events distributed across the four tickets, with ticket 1001's initial `created` event first and a later event describing the outage link.
- No credit rows.
- After seeding explicit ticket IDs, the ticket identity sequence is set so the next generated ticket ID is 1005.

**Acceptance:** counts match exactly; inserting a second unresolved ticket for `(customer_id=1, category='no_internet')` fails with unique violation; inserting a resolved ticket for the same pair succeeds; concurrent `open_ticket` calls leave exactly one unresolved row.

### FR-003 — Gemini model initialization

- `ChatGoogleGenerativeAI` from `langchain-google-genai` is the only chat model class used.
- The model identifier is read once from `MODEL` in the settings/model factory. No other source module hardcodes a model name.
- The configured Gemini Developer API key is passed to the integration; Vertex AI is not enabled.
- The model uses low temperature (0.2 or lower), `GEMINI_TIMEOUT_SECONDS` (default 30), and `GEMINI_MAX_RETRIES` (default 2).
- Both graph triage and specialist agents use the same configured model instance/factory.
- Structured output and tool calling use Gemini-compatible LangChain mechanisms.

**Acceptance:** unit test with patched `ChatGoogleGenerativeAI` asserts the model name, temperature, timeout, retry, and API-key wiring; a real Gemini smoke prompt is run only when a valid key exists and is otherwise reported `BLOCKED BY EXTERNAL CREDENTIAL`.

### FR-004 — Safe repository layer

- All SQL is executed through reusable repository functions using psycopg parameters.
- No SQL is built with f-strings, string concatenation, or `.format()`.
- Repository functions include: find customer by phone/id; find active outage for area; read latest unresolved tickets for customer; read one ticket with ownership; create/reuse ticket with initial event atomically; issue approved credit atomically with ownership/cap checks; read credit/ticket counts.
- Each write runs in a transaction and rolls back on any exception.
- Input validation rejects invalid ticket IDs, categories, non-positive amounts, and oversized text before SQL executes.

**Acceptance:** source scan finds no SQL string interpolation; injection payloads in phone, area, ticket ID, summary, and category cannot alter tables; forced event-insert failure leaves no orphan ticket.

### FR-005 — Runtime customer identity

- `DeskContext` contains `customer_id: int` and `channel: str = "chat"`.
- Every graph/agent invocation receives a `DeskContext` built from trusted server-side authentication.
- Tools obtain `customer_id` only through LangChain's supported `ToolRuntime` context access.
- No tool exposes `customer_id` as a model-visible argument.
- A customer ID mentioned in user text never changes runtime identity.
- Ticket ownership, reuse, and credit ownership are enforced in SQL predicates.

**Acceptance:** inspecting tool schemas shows no `customer_id` parameter; asking about "customer 7's ticket" as customer 3 does not reveal ticket 1003.

### FR-006 — Read-only tools

**`check_outage(area: str)`**

- Uses runtime identity to resolve the authenticated customer's own area; the `area` argument is accepted for the required signature but must not allow reading another customer's private data. The tool returns outage facts for the authenticated customer's registered area, noting if the requested area differs from the registered area.
- Returns the active outage for that area, including human-readable ETA when present, or a clear sentence when there is no active outage.
- Failure returns a controlled message, never raw SQL errors.

**`get_ticket_status(ticket_id: int)`**

- Requires `ticket_id` to be a positive integer.
- SQL requires both `tickets.id = %s` and `tickets.customer_id = %s` (runtime customer).
- Returns ticket status, category, summary, and the latest ticket event.
- A missing ticket and another customer's ticket both return the same polite not-found/unauthorized sentence.
- Customer 3 querying ticket 1003 gets the not-found response; customer 7 querying ticket 1003 gets real database details.

**Acceptance:** tool-level tests with runtime context prove both ownership cases and no row leakage.

### FR-007 — Customer-aware dynamic prompt and visit window

Before every triage, fault, or billing model call, the system loads fresh facts using runtime identity:

- Customer name, plan, and area (never CNIC, email, or phone in the system prompt).
- Active outage for the customer's area, including ETA if present.
- Visit availability for "today" based on an injectable clock in `Asia/Karachi`.

Visit policy:

- Technician visits are available 09:00–21:00 local time.
- Inside that window, a visit may be described as available today.
- Outside that window (before 09:00 or at/after 21:00), the prompt forbids promising a visit today and instructs that a visit can be arranged for the next morning (from 09:00).

If context loading fails, the prompt states that account context is temporarily unavailable and forbids inventing account facts; the model call may still proceed only with safe generic facts, or the node returns a safe busy message.

**Acceptance:** tests with fake clocks at 08:59, 10:00, 20:59, and 21:00 produce the correct visit instruction; captured prompts contain name/plan/area/outage but never CNIC/email/phone.

### FR-008 — Open a ticket exactly once (critical)

`open_ticket(category: str, summary: str)`:

1. Validates `category` against `no_internet`, `slow_speed`, `billing`, `other`; validates summary non-empty and bounded.
2. Gets `customer_id` from `ToolRuntime[DeskContext]`.
3. Finds an active outage for the customer's registered area. If found, links its `outage_id` and returns its ETA as text.
4. Executes an atomic insert matching the partial unique index:
   `INSERT ... ON CONFLICT (customer_id, category) WHERE status <> 'resolved' DO NOTHING RETURNING ...`.
5. If a row is inserted, creates the first `ticket_events` row (`kind='created'`) inside the same transaction.
6. If insertion returns no row, reads and returns the existing unresolved ticket for that customer/category with `is_new=False`; no event or ticket is added.
7. Returns a typed `DeskReply` with `message`, `ticket_id`, `is_new`, and `outage_eta`.
8. Concurrent requests for the same customer/category produce exactly one new ticket and one initial event; the other caller reuses the same ticket ID.
9. Tool errors become controlled responses; no raw exception reaches the customer.

**Acceptance scenarios:**

- Customer 2 says "My internet is down." → new ticket (1005+), `outage_id=1`, ETA equals DB ETA for outage 1 in human-readable form, `is_new=True`.
- Customer 1 says "My internet is down again." → ticket 1001, `is_new=False`, no new ticket row, no new event row.
- Two concurrent requests for customer 2 / `no_internet` → one unresolved row; both results report the same ticket ID, exactly one with `is_new=True`.

### FR-009 — Persistent conversation memory

- The top-level graph uses `PostgresSaver` in synchronous terminal use and `AsyncPostgresSaver` in the FastAPI app lifespan (originally Chainlit).
- The checkpointer uses the direct `DATABASE_URL`; `setup()` runs once before graph execution.
- The checkpointer connection/lifecycle stays open for the running application and is closed explicitly at shutdown.
- Thread IDs are unique per authenticated customer conversation. In the web app they combine authenticated `customer_id` and the server-side session ID (`web:{customer_id}:{session_id}`); no two customers or sessions can share a thread ID.
- After a ticket is opened, restarting the application and asking for the previous ticket number with the same thread ID must recover the prior conversation/ticket number from checkpoint state.
- Checkpoint tables must be visible in Neon.

**Acceptance:** terminal demo and automated test verify a checkpoint exists and a post-restart invocation recalls the ticket number; API/persistence tests verify distinct thread IDs and no cross-customer context.

### FR-010 — Off-topic guardrail

- A deterministic guardrail runs before the triage model call and routes obviously unrelated messages directly to the plain Python `refuse` node, making zero Gemini calls.
- Clearly unsupported categories include cricket scores, jokes, essays, general homework, and unrelated requests (for example "write my essay", "tell me a joke", "cricket score", "what is the capital of France").
- Known service wording (internet down, slow speed, bill, ticket, outage, credit, plan, visit) must not be falsely refused.
- The plain Python `refuse` node returns a fixed polite scope-restriction message and never calls Gemini.
- Triage may also select `refuse` for ambiguous off-topic text.
- A LangChain `before_agent` guardrail middleware provides the same deterministic check at agent level as defense in depth.
- Documentation states clearly that keyword/pattern checks are a limited first layer, not a complete natural-language classifier.

**Acceptance:** off-topic request returns fixed refusal and the injected model's call counter is zero; all route scenarios get correct responses; service-related phrases pass the guardrail.

### FR-011 — PII redaction

- LangChain `PIIMiddleware` is configured on model-calling agents for email and custom CNIC detection.
- The CNIC detector uses a validated regular expression for `12345-1234567-1` (five digits, hyphen, seven digits, hyphen, one digit).
- Email detection masks addresses; CNIC detection masks the number.
- The graph also redacts user text before storing/using it in model-directed state, so triage and checkpointed messages never send raw email/CNIC to Gemini.
- Unmasked personal data is never logged.
- Test instrumentation captures the exact messages received by a fake model and asserts the raw email/CNIC strings are absent and masked forms are present.

**Acceptance:** a message containing `ali@example.com` and `42101-1234567-1` reaches every model call masked; DB harness shows mask behavior; captured input strings contain no raw PII.

### FR-012 — Human-approved credits (critical)

`issue_credit(ticket_id: int, amount: int)`:

1. The billing agent may propose this tool call with `ticket_id` and `amount` only.
2. `HumanInTheLoopMiddleware` interrupts **before execution** with the proposed ticket ID, amount, customer context, and a clear description; the graph checkpoint preserves the paused state.
3. Staff reviews and resumes with an explicit **approve** or **reject** decision in the terminal workflow.
4. On reject: tool does not execute; no credit row; customer receives a polite message that the request needs further review.
5. On approve: tool executes and independently validates:
   - runtime `customer_id` owns `ticket_id`;
   - `amount` is a positive integer;
   - `amount <= customer's monthly_fee`.
6. If valid, repository inserts exactly one `credits` row in a transaction using the server-configured real demo approver in `approved_by`.
7. If ownership fails, the ticket is missing, amount is non-positive, or amount exceeds `monthly_fee`, the tool returns a clear rejection and inserts no row — even after human approval.
8. The model never supplies or invents `approved_by`. The customer is only told a credit was issued after the insert succeeds.
9. `approved_by` is never a model-visible tool argument.

**Terminal demonstration:**

- Customer 7 requests a PKR 1,000 credit on ticket 1003 → graph pauses; operator approves; tool inserts one row (`approved_by = DEMO_APPROVER_NAME`); final reply confirms ticket, amount, and approver.
- A second request is rejected by the operator → no credit row added; final reply says it needs further review.
- An amount above customer 7's `monthly_fee` is proposed and approved by the operator → tool rejects it, no row added; final reply does not claim success.

**Acceptance:** pytest HITL tests cover approve, reject, excessive-after-approval, non-owned ticket, non-positive amount, approver identity, no model argument for approver/customer, and exact row counts.

### FR-013 — Execution limits

- Model-calling agents use `ModelCallLimitMiddleware` (or the currently supported equivalent) with a documented run limit.
- Chosen limits: `run_limit = 6` model calls per agent invocation and `exit_behavior = "end"` so a runaway specialist stops gracefully instead of looping indefinitely. Triage performs one bounded structured call per turn.
- Limit exhaustion produces a safe fallback message, not a crash.

**Acceptance:** configuration/unit test asserts middleware parameters and a runaway tool/model test ends under the configured bound with a safe message.

### FR-014 — Safe error handling and tool middleware

- Tool exceptions are caught by `wrap_tool_call` middleware (or current supported equivalent) and returned as a safe `ToolMessage`: "Our system is busy. Please try again in a minute."
- Database and model exceptions are caught at node boundaries and converted to customer-safe responses with no stack trace, SQL, hostname, key, or connection string.
- No fabricated success is returned for failed writes; rollback is explicit.
- Invalid tool inputs return controlled validation messages.

**Acceptance:** injecting repository/model failures produces the safe message, no traceback in output, and no partial writes.

### FR-015 — LangGraph routing

The top-level graph is a `StateGraph` using `MessagesState`, a typed `DeskContext` context schema, and persistent checkpointer.

Required nodes and behavior:

- `triage`: LLM structured-output classifier. Output routes: `fault`, `billing`, `status`, `refuse`. Uses `Command(goto=...)` routing (or an equivalent supported routing pattern documented in `plan.md`). On model failure, returns safe message and ends.
- `fault`: `create_agent` specialist for no internet / slow internet, using only `check_outage` and `open_ticket`, plus dynamic prompt and outage/ticket facts.
- `billing`: `create_agent` specialist for billing complaints and credit requests, using `open_ticket`, `get_ticket_status`, and `issue_credit` with HITL, limits, PII, and tool-error middleware.
- `status`: plain Python node, no LLM call. Reads the authenticated customer's unresolved tickets directly from PostgreSQL and formats status/category/summary/latest event (or a clear no-open-tickets message).
- `refuse`: plain Python node with fixed refusal, no LLM call.
- Optional parallel checks (`check_outage`, `check_tickets`): see FR-016.

All node responses are appended as AI messages; customer sees a coherent final answer. Each route is independently invocable and tested. A Mermaid diagram of the compiled graph is printed by an architecture script.

**Acceptance:** tests demonstrate each of fault, billing, status, refuse routes end-to-end with a fake model where appropriate; status/refuse make zero model calls; Mermaid output contains all nodes/edges.

### FR-016 — Parallel checks before fault specialist

- After triage selects `fault`, `check_outage` and `check_tickets` execute in parallel from the same checkpoint state and both write facts using a list state field annotated with `operator.add`.
- `fault` has incoming edges from both checks and therefore starts only after both complete.
- Both checks reuse repository functions; they contain no duplicated SQL.
- Facts are tagged by turn so stale facts from earlier turns do not leak into the specialist prompt.
- If a check fails, it contributes a safe "context unavailable" fact and the workflow continues.

**Acceptance:** a test with event/timing instrumentation (or deterministic fake repository and state assertions) proves both checks execute for one turn, fault sees both current-turn facts, and stale facts are ignored.

### FR-017 — FastAPI + React interface and authentication *(override: originally Chainlit)*

- Implemented with a minimal FastAPI backend (`src/sukoon/api.py`) and a custom React + Vite single-page app (`frontend/`); Chainlit was removed by user decision on 2026-12-15.
- On login (`POST /api/auth/login`):
  1. Accept the customer's registered phone number only; extra fields such as `customer_id` are rejected with HTTP 422.
  2. Normalize and look up the phone in plain Python (repository function). No Gemini call.
  3. On match, store `customer_id`, customer display name, plan, area, and a thread ID derived from customer ID and a server-generated session ID (`web:{customer_id}:{session_id}`) in a server-side session map; the browser receives only an opaque HttpOnly `sukoon_session` cookie.
  4. On unknown/invalid number, return a fixed polite refusal (HTTP 401) and allow retry; make no model call.
- Every message invokes the graph with `DeskContext(customer_id=..., channel="web")` and the server-held thread ID.
- The FastAPI lifespan uses `AsyncPostgresSaver` (production), calls `setup()` once at startup, and closes resources on shutdown; tests inject fakes and `InMemorySaver`.
- `POST /api/chat` streams Server-Sent Events (`phase`, `token`, `pending_approval`, `error`, `done`) progressively; internal tool calls, graph updates, and raw state data never appear as customer-facing text.
- A pending credit approval pauses the web thread: the UI shows a fixed pending-approval notice, further `/api/chat` turns return that notice without invoking the graph, and `/api/chat/new` starts a fresh thread.
- Phone login is a classroom demonstration, not production authentication; README states real deployment requires verified authentication such as OTP.
- Automated API tests cover known login, unknown rejection, cross-customer isolation, thread separation, forged-field rejection, SSE filtering/ordering, pending approval, and logout.

**Acceptance:** automated API tests cover auth decisions, thread IDs, context propagation, and streamed chunk ordering; live browser verification requires real credentials and a browser session and is reported truthfully as not performed/blocked when unavailable.

### FR-018 — LangSmith observability

- When `LANGSMITH_TRACING=true` and a non-empty `LANGSMITH_API_KEY` exist, LangSmith tracing is enabled for one conversation trace including triage, specialist, and tool calls.
- When no valid key is configured, the app starts without tracing and reports the state safely (no secret values).
- `LANGSMITH_PROJECT` defaults to `sukoon-fiber-customer-care-system`.

**Acceptance:** configuration test verifies tracing env mapping; a real trace URL is recorded only if a valid key exists, otherwise `BLOCKED BY EXTERNAL CREDENTIAL`.

### FR-019 — Premium dark React frontend *(override: originally Chainlit)*

Implemented with React + Vite and hand-written CSS (`frontend/src/`), following the required frontend design skill session; Chainlit was removed by user decision.

- Apple-inspired premium near-black interface.
- Background `#050506`; main surfaces `#0d0d0f`/`#101114`; elevated surfaces subtly lighter (`#141416`/`#1c1c20`); hairline low-contrast borders; soft-white primary text (`#f5f5f7`); muted grey secondary text (`#a1a1a6`/`#86868b`).
- Apple-style system font stack with fallbacks; no bundled proprietary fonts.
- Fully custom CSS design tokens, components, and responsive layout — no Chainlit theme files.
- Branded split login and chat workspace: product story, verified phone form, one-tap synthetic demo accounts, account sidebar, welcome quick topics, distinguishable user/assistant bubbles, refined auto-growing composer, typing/phase indicator, amber pending-approval card, error banners, responsive mobile/desktop layouts.
- Subtle entrance/hover/focus/loading transitions; `prefers-reduced-motion: reduce` disables non-essential motion.
- No heavy gradients, random floating objects, 3D effects, glowing gimmicks, generic AI imagery, or motion that interferes with chat.
- Backend behavior is not altered for cosmetics.

**Acceptance:** production build succeeds and the built SPA is served by FastAPI (verified with injected fakes); CSS rules include tokens, reduced-motion and responsive breakpoints. Visual browser inspection is reported as not performed unless a browser session was actually run.

### FR-020 — Documentation and architecture output

- `README.md` covers overview, business problem, stack, architecture diagram, installation, Neon setup, Gemini setup, env vars, schema, agent architecture, LangGraph routing, tools/runtime context, deduplication, human approval, PII, persistence, React/FastAPI frontend, terminal tests, launch instructions, verification status, and known limitations.
- `tasks.md` mirrors real progress.
- A script prints the Mermaid diagram of the compiled graph.
- Provider docs/model identifier are verified against current official sources before implementation.

**Acceptance:** README sections present; scripts run; task statuses agree with test evidence.

### FR-021 — Specification gate and OpenCode agents

- Four Phase 0 artifacts exist and agree: `.specify/memory/constitution.md`, `spec.md`, `plan.md`, `tasks.md`.
- Custom OpenCode V2 agent files exist at `.opencode/agents/sukoon-builder.md` (primary orchestrator) and `.opencode/agents/sukoon-reviewer.md` (read-only subagent with edit/shell permissions denied where appropriate).
- Agent frontmatter follows the current OpenCode V2 format and does not modify the user's global config.
- Specification artifacts are committed before implementation source files, in a commit separate from implementation.
- Existing unrelated files and git changes are preserved.

**Acceptance:** git history shows spec commit before source commit; agent files parse/have valid V2 frontmatter; reviewer has no edit permissions.

## 5. Non-Functional Requirements

| ID | Requirement |
|---|---|
| NFR-001 Security | Parameterized SQL, server-side identity, no secrets in source/logs, safe errors, PII redaction, explicit ownership checks. |
| NFR-002 Privacy | Synthetic data only; masked PII to models; no raw PII logging. |
| NFR-003 Reliability | Atomic ticket/credit transactions, DB unique index, rollback tests, bounded model loops, controlled failures. |
| NFR-004 Maintainability | Clear modules: config, db, repositories, tools, prompts, graph, guardrails, app; small functions; typed models; no dead abstractions. |
| NFR-005 Performance | Ticket creation atomic in one round trip plus event insert; status and outage nodes avoid LLM calls; triage single structured call; parallel checks where enabled. |
| NFR-006 Accessibility | Sufficient dark-theme contrast, visible focus states, semantic controls, reduced-motion support, mobile responsiveness. |
| NFR-007 Testability | Injectable clock, model factory, repository, and checkpointer options; tests do not require external credentials for deterministic logic. |
| NFR-008 Truthfulness | PASS/FAIL/BLOCKED reported per test; external integrations verified only with real successful requests. |

## 6. Test Evidence Policy

Every deterministic requirement is covered by pytest (unit/integration with fakes or a real Neon database when available). Tests needing `GEMINI_API_KEY`, `DATABASE_URL`, or `LANGSMITH_API_KEY` are classified:

- **PASS** — executed successfully against the real external service.
- **FAIL** — executed and failed.
- **BLOCKED BY EXTERNAL CREDENTIAL** — not executed because the required credential/service is absent or invalid.

Deterministic fake-model tests prove graph logic and middleware behavior but do not count as verification of live Gemini or live Neon integration.
