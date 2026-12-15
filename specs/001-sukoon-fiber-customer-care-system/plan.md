# Implementation Plan — Sukoon Fiber Customer Care System

**Feature:** `001-sukoon-fiber-customer-care-system`  
**Companion documents:** `.specify/memory/constitution.md`, `spec.md`, `tasks.md`  
**Goal:** a small, explicit, testable LangChain + LangGraph application whose facts and money always live in PostgreSQL.

> **Implementation override (user decision, 2026-12-15):** Chainlit was removed and replaced by a minimal **FastAPI** backend (`src/sukoon/api.py`, `src/sukoon/chat.py`, serving SSE + the built SPA) and a custom **React + Vite** frontend (`frontend/`). Sections below that mention Chainlit, `app.py`, `public/theme.json`, `public/styles.css`, `chainlit_app.py`, or `public/` are the historical design and are superseded by this override. The actual layout is:
>
> ```text
> src/sukoon/api.py          # FastAPI app factory, cookie sessions, SSE chat, SPA serving
> src/sukoon/chat.py         # streaming filter + phase/token/pending_approval/error/done SSE events
> src/sukoon/fakes.py        # FakeChatModel, FakeRepository, FixedClock for deterministic tests
> frontend/                  # React 19 + Vite 8 app (index.html, vite.config.js, src/*, dist/ after build)
> tests/                     # 12 focused test modules (85 offline tests + 3 credential-gated integration tests)
> ```
>
> Identity is server-side via `web:{customer_id}:{session_id}` threads and an HttpOnly `sukoon_session` cookie. The browser sends only `{ "phone" }` on login and `{ "message" }` on chat; forged `customer_id` fields are rejected with 422. The web UI never approves credits: a paused interrupt produces a pending-approval notice and the web session refuses further graph turns until `/api/chat/new` starts a fresh thread. Credit approval remains terminal/staff-only.

## 1. Architecture at a Glance

```mermaid
flowchart LR
    subgraph Client["Customer surfaces"]
        CLI["Terminal demo<br/>phone lookup + HITL review"]
        WEB["FastAPI API + React/Vite SPA<br/>cookie session + SSE"]
    end

    subgraph App["Application layer"]
        AUTH["Server-side identity<br/>DeskContext(customer_id, channel)"]
        GRAPH["LangGraph StateGraph<br/>checkpointer"]
        GUARD["Deterministic guardrail<br/>off-topic + PII redaction"]
    end

    subgraph Brain["LangChain + Gemini"]
        TRIAGE["triage<br/>structured routing"]
        FAULT["fault specialist<br/>create_agent + DeskReply"]
        BILLING["billing specialist<br/>create_agent + HITL"]
        STATUS["status<br/>plain Python"]
        REFUSE["refuse<br/>plain Python"]
    end

    subgraph Data["Neon PostgreSQL — source of truth"]
        APP_TABLES["customers · outages · tickets<br/>ticket_events · credits"]
        CKPT["LangGraph checkpoint tables"]
    end

    GEMINI["Gemini Developer API"]
    LANGSMITH["LangSmith (optional)"]

    CLI --> AUTH
    WEB --> AUTH
    AUTH --> GUARD --> GRAPH
    GRAPH --> TRIAGE
    GRAPH --> FAULT
    GRAPH --> BILLING
    GRAPH --> STATUS
    GRAPH --> REFUSE
    TRIAGE --> GEMINI
    FAULT --> GEMINI
    BILLING --> GEMINI
    FAULT --> APP_TABLES
    BILLING --> APP_TABLES
    STATUS --> APP_TABLES
    GRAPH --> CKPT
    GRAPH -. traces .-> LANGSMITH
```

**Separation of concerns**

| Layer | Owns | Never does |
|---|---|---|
| PostgreSQL | Identity, ownership, outages, tickets, events, credits, checkpoints, deduplication invariant | Trust the model for facts |
| Repository | Parameterized SQL, transactions, typed records | Build prompts, call models, format customer prose beyond safe messages |
| Tools | Validate inputs, read runtime `customer_id`, call repository, return typed/controlled results | Accept `customer_id`/`approved_by` from the model |
| Prompts | Explain role, facts, policy, and available tools | Contain secrets or invent account data |
| LangGraph | Routing, state, persistence, parallel checks, guardrail entry | Put SQL in nodes directly |
| Gemini | Understand text, classify intent, choose tools, phrase replies | Authorize access, set prices/fees, issue money |
| FastAPI + React SPA *(override; originally Chainlit)* | Phone lookup endpoint, opaque HttpOnly session cookie, server-held session/thread ownership, SSE streaming filter, SPA static serving, React presentation/branding | Query SQL directly or trust a client-supplied customer ID |

## 2. Technology Choices

| Concern | Choice | Notes |
|---|---|---|
| Language/tooling | Python 3.12, `uv` | `pyproject.toml` + `uv.lock`; src layout package `sukoon`. |
| LLM | `langchain-google-genai` → `ChatGoogleGenerativeAI` | Gemini Developer API only; model from `MODEL`; no OpenAI/Vertex. |
| Orchestration | `langchain` v1 `create_agent`, middleware; `langgraph` `StateGraph` | Version-locked after inspecting compatible installed APIs. |
| Models/schemas | Pydantic v2 | `DeskContext`, `DeskReply`, `TriageDecision`, repository records. |
| Database driver | `psycopg` v3 (`psycopg[binary]`, `dict_row`) | Parameterized queries; direct Neon URL; TLS parameters preserved. |
| Checkpointing | `langgraph-checkpoint-postgres` (`PostgresSaver`, `AsyncPostgresSaver`) | Synchronous saver for terminal/tests; async saver in the FastAPI lifespan (originally Chainlit); `setup()` once. |
| Browser UI | FastAPI + React 19 + Vite 8, custom CSS *(override; originally Chainlit)* | `frontend/dist` built by Vite and served by FastAPI; no UI framework or CSS library. |
| Observability | LangSmith | Enabled only with valid key + tracing flag. |
| Testing | `pytest`, `pytest-asyncio` | Fake model/repository/clock for deterministic tests; real-service tests gated by env. |

Dependency versions will be resolved with `uv` from current package indexes, then API signatures used by the implementation will be verified against the installed source and official docs before coding. The chosen `MODEL` value in `.env.example` will be a currently documented stable Gemini model, not a deprecated/preview identifier.

## 3. Repository Layout

```text
.
├── .env.example                 # names + safe placeholders only
├── .gitignore                   # .env, .venv, caches, node_modules, frontend/dist
├── .opencode/agents/            # sukoon-builder.md, sukoon-reviewer.md
├── .specify/memory/constitution.md
├── specs/001-sukoon-fiber-customer-care-system/{spec,plan,tasks}.md
├── pyproject.toml / uv.lock
├── src/sukoon/                  # actual modules: config, clock, models, db, repository,
│                                # guardrails, auth, prompts, middleware, tools, agents,
│                                # graph, checkpointer, demo, fakes, chat, api
├── frontend/                    # actual UI: package.json, vite.config.js, index.html,
│                                # public/favicon.svg, src/{main,App,LoginView,ChatView,icons,api,styles}, dist/ (built)
├── scripts/                     # check_db, init_db, counts, graph_mermaid, verify_integrations, demo_credit
├── sql/schema.sql, sql/seed.sql
├── tests/                       # conftest + 12 test modules (see actual names in tests/)
└── README.md
```

*Historical Chainlit layout (superseded): `app.py`, `public/theme.json`, `public/styles.css`, `public/logo.svg`, `src/sukoon/chainlit_app.py`, `tests/test_chainlit_app.py` — none of these exist in the delivered tree.*

The exact file list may be simplified during implementation, but the layer boundaries remain.

## 4. Configuration and Startup

`config.py` defines Pydantic `Settings`:

| Field | Env var | Secret | Default |
|---|---|---|---|
| `database_url` | `DATABASE_URL` | yes | required |
| `gemini_api_key` | `GEMINI_API_KEY` | yes | required |
| `model` | `MODEL` | no | required |
| `langsmith_api_key` | `LANGSMITH_API_KEY` | yes | `None` |
| `langsmith_tracing` | `LANGSMITH_TRACING` | no | `false` |
| `langsmith_project` | `LANGSMITH_PROJECT` | no | `sukoon-fiber-customer-care-system` |
| `demo_approver_name` | `DEMO_APPROVER_NAME` | no | `Demo Staff Approver` |
| `app_timezone` | `APP_TIMEZONE` | no | `Asia/Karachi` |
| `gemini_timeout_seconds` | `GEMINI_TIMEOUT_SECONDS` | no | `30.0` |
| `gemini_max_retries` | `GEMINI_MAX_RETRIES` | no | `2` |
| `model_call_run_limit` | `MODEL_CALL_RUN_LIMIT` | no | `6` |

- `SecretStr` prevents accidental printing of keys/URLs.
- Validation errors list only variable names and reasons.
- `configure_tracing(settings)` sets LangSmith environment variables only when tracing is truthy and a key exists; returns an enum/status for logs.
- Model factory `build_chat_model(settings)` is the single place `ChatGoogleGenerativeAI(...)` is constructed. It passes the model name, API key, temperature `0.2`, timeout, retries, and disables Vertex-specific configuration.
- `MODEL` is cached/loaded once per process by the settings/factory layer; tests may inject a fake model factory.

## 5. Database Design and Boundaries

### 5.1 Tables and constraints

`schema.sql` implements FR-002 exactly:

- `customers`, `outages`, `tickets`, `ticket_events`, `credits` with check constraints, FKs, uniqueness on phone and CNIC, and identity columns.
- `tickets.id` identity starts at 1001.
- Supporting indexes: `tickets (customer_id, status)`, `tickets (outage_id)`, `ticket_events (ticket_id, at DESC, id DESC)`, `outages (area, status)`, `credits (ticket_id)`, `credits (customer_id)`. Supporting indexes do not replace the required partial unique index.
- The exact required unique index is included verbatim.

### 5.2 Seed lifecycle

- `schema.sql` begins with `DROP TABLE IF EXISTS credits, ticket_events, tickets, outages, customers CASCADE;` so the demo database can be rebuilt deterministically. It does **not** drop LangGraph checkpoint tables.
- `seed.sql` uses explicit IDs for customers and tickets, `now()`-relative timestamps, and then calls `setval(pg_get_serial_sequence('tickets','id'), (SELECT max(id) FROM tickets))` so the next identity is 1005.
- `scripts/init_db.py` executes both SQL files through psycopg on one connection inside a transaction (or clearly separated steps), then runs counts. SQL files are executed as trusted DDL/DML from the repository, not user input.
- A destructive reset is appropriate only for the synthetic demo database; README warns before running it.

### 5.3 Repository API (`repository.py`)

`SukoonRepository` receives a connection factory (default `db.connect`) so tests can inject fakes or a test database.

| Method | SQL behavior |
|---|---|
| `find_customer_by_phone(phone)` | Parameterized `WHERE phone = %s`; returns `Customer | None`. |
| `get_customer(customer_id)` | Parameterized by id; used for dynamic prompt and validation. |
| `find_active_outage(area)` | `WHERE area = %s AND status = 'active' ORDER BY started_at DESC, id DESC LIMIT 1`; returns `Outage | None`. |
| `list_unresolved_tickets(customer_id)` | Joins latest event per ticket; filters `t.customer_id = %s AND t.status <> 'resolved'`; ordered by `updated_at DESC, id DESC`. |
| `get_ticket_for_customer(customer_id, ticket_id)` | `WHERE t.id = %s AND t.customer_id = %s`; joins latest event; returns view or `None`. Never queries by ID alone. |
| `open_or_reuse_ticket(customer_id, category, summary)` | One transaction: resolve customer area/fee, find active outage, `INSERT ... ON CONFLICT (customer_id, category) WHERE status <> 'resolved' DO NOTHING RETURNING ...`; on insert add `ticket_events(kind='created')`; otherwise `SELECT` existing unresolved ticket; commit; return `TicketOpenResult`. |
| `issue_credit(customer_id, ticket_id, amount, approved_by)` | One transaction: lock/verify owned ticket and fetch `monthly_fee` via join; validate `amount > 0`, `amount <= monthly_fee`, non-empty approver; insert `credits`; return `CreditResult`. Even though tools pre-validate, the repository repeats critical checks inside the transaction. |
| `count_rows()` | Five separate static `SELECT count(*)` statements for customers, outages, tickets, ticket_events, credits. |
| `checkpoint_status` helpers (tests) | Static queries for checkpoint table existence/row counts are kept in database tests, not production logic. |

**Atomic ticket SQL detail**

```sql
INSERT INTO tickets (customer_id, category, status, priority, summary, outage_id)
VALUES (%s, %s, 'open', %s, %s, %s)
ON CONFLICT (customer_id, category) WHERE status <> 'resolved'
DO NOTHING
RETURNING id, customer_id, category, status, priority, summary, outage_id, created_at
```

- The `ON CONFLICT` inference clause includes the same `WHERE status <> 'resolved'` predicate as the partial unique index. PostgreSQL serializes conflicting concurrent inserts: one commits, the other does nothing and then selects the committed row under `READ COMMITTED`.
- Priority is `'high'` for `no_internet` with an active outage, otherwise `'normal'`.
- The initial event note is generated from validated category/summary/outage facts, not raw customer PII. The summary passed to DB is already the masked text from graph ingress; direct tool callers should pass safe summaries. No event is added when reusing.
- Injected failure between ticket insert and event insert must roll back both (tested via repository wrapper or a DB trigger/test hook).

**Credit invariant inside repository**

```text
BEGIN
  SELECT t.id, c.monthly_fee, c.area
    FROM tickets t JOIN customers c ON c.id = t.customer_id
   WHERE t.id = %s AND t.customer_id = %s
   FOR UPDATE OF t
  if no row -> reject not_found_or_unauthorized
  if amount <= 0 -> reject invalid_amount
  if amount > monthly_fee -> reject exceeds_monthly_fee
  if approved_by blank -> reject approval_required
  INSERT INTO credits (...) RETURNING ...
COMMIT
```

This lock prevents a concurrent fee change from bypassing the cap during insertion.

### 5.4 Connection management

- `db.connect(database_url, **kwargs)` wraps `psycopg.connect(..., connect_timeout=10, row_factory=dict_row)`.
- Connection context manager always closes the connection in `finally`; transactions use `with conn.transaction():` so exceptions roll back automatically.
- Chainlit and terminal use short-lived connections per repository call; Neon handles this.
- LangGraph checkpointing uses its own long-lived saver/pool connection, initialized once and closed on application shutdown.

## 6. Domain Models and Schemas

```python
class DeskContext(BaseModel):          # trusted runtime context, not model-visible arguments
    customer_id: int = Field(gt=0)
    channel: str = "chat"

class DeskReply(BaseModel):            # structured output from fault specialist
    message: str
    ticket_id: int | None = None
    is_new: bool = False
    outage_eta: str | None = None

class TriageDecision(BaseModel):
    route: Literal["fault", "billing", "status", "refuse"]
    reason: str = Field(max_length=200)  # internal, never shown

class TicketOpenResult(BaseModel):
    ticket_id: int
    is_new: bool
    category: str
    status: str
    summary: str
    outage_id: int | None
    outage_eta: datetime | None
    customer_area: str
    monthly_fee: int
```

Repository record models use `ConfigDict(extra="ignore")` where appropriate to map `dict_row` results. Tool-facing returns are either concise human strings (read-only tools) or a serialized typed result (`open_ticket` returns `DeskReply`). `TriageDecision` is produced via `model.with_structured_output(TriageDecision)`. Fault agent uses LangChain structured output with `DeskReply` (`ToolStrategy` for Gemini-compatible tool calling, or the installed version's supported equivalent). Billing agent returns normal assistant text so final replies stream naturally.

`DeskReply` usage: `open_ticket` returns a `DeskReply`-based result (message + ticket metadata) and the fault specialist is configured with `response_format=DeskReply`; the node reads `result["structured_response"]` and appends an `AIMessage(content=reply.message)`. If structured output fails after the model-call limit, the node falls back to a safe message (never a fabricated ticket).

## 7. Runtime Context and Tools

- All tools are created by `build_tools(repository, approver_name)` and close over repository/approver, never over customer identity.
- Each tool has a `runtime: ToolRuntime[DeskContext]` parameter supplied by LangChain/LangGraph, not by the LLM. Tool schemas visible to Gemini include only business parameters (`area`, `ticket_id`, `category`, `summary`, `amount`).
- `create_agent(..., context_schema=DeskContext)` and graph invocations receive `context=DeskContext(customer_id=..., channel=...)`.
- Tests inspect `tool.args_schema`/tool schema JSON to confirm `customer_id` and `approved_by` are absent.

### Tool contracts

| Tool | Model-visible args | Reads from runtime/closure | Returns | Errors |
|---|---|---|---|---|
| `check_outage` | `area: str` | `customer_id` → customer's registered area | Human-readable active outage sentence with ETA, or no-active-outage sentence. If requested area differs, states it checked the registered area. | Safe busy sentence. |
| `get_ticket_status` | `ticket_id: int` | `customer_id` | Status, category, summary, latest event; or identical polite not-found/unauthorized sentence for missing/foreign tickets. | Safe busy sentence. |
| `open_ticket` | `category: Literal[...]`, `summary: str` | `customer_id`; server approver not needed | Typed result (JSON-serializable `DeskReply` fields) with ticket ID, `is_new`, outage ETA. | Controlled validation/busy response; never stack trace. |
| `issue_credit` | `ticket_id: int`, `amount: int` | `customer_id`; `approved_by` from server config closure | Success sentence after committed insert, or clear rejection/needs-review sentence. | Safe busy sentence. |

`check_outage` deliberately scopes to the authenticated customer's registered area so a model-chosen area string cannot be used to probe another account's context. Outage data by area is not sensitive, but the safer scope also keeps the specialist aligned with dynamic prompt facts.

### Tool error middleware

A `ToolErrorMiddleware`/`wrap_tool_call` handler wraps every tool invocation in `try/except Exception`:

- Logs only a sanitized error type and tool name (no arguments with PII, no SQL, no secrets).
- Returns `ToolMessage(content=SAFE_TOOL_ERROR, tool_call_id=call_id, name=tool_name, status="error")` (using installed API's supported construction), allowing the agent to continue and tell the customer the system is busy.
- Domain rejections (e.g., exceeds monthly fee) are normal controlled tool results, not exceptions.

## 8. Dynamic Prompt and Visit Window

`prompts.py` builds prompts per call from fresh DB facts:

```
You are the <role> specialist for Sukoon Fiber Customer Care System.
Product principle: One fault. One ticket per customer and category. No money without a human.

CURRENT CUSTOMER CONTEXT (trusted; never ask for or reveal CNIC, email, or phone):
- Name: ...
- Plan: ...
- Area: ...
- Active outage: ... (ETA: ... / none)
- Technician visit availability: ...

ROLE RULES: ...
```

- `build_customer_snapshot(repo, customer_id, clock)` loads customer + active outage and computes visit availability.
- Visit window uses `clock.now().astimezone(ZoneInfo("Asia/Karachi"))`:
  - `09:00 <= local_time < 21:00` → "Technicians are available today until 9:00 PM. A visit may be arranged today if needed."
  - otherwise → "Technicians are unavailable now. Never promise a visit today; say a visit can be arranged for the next morning from 9:00 AM."
- The snapshot includes only name, plan, area, outage ETA/status, and availability. It excludes CNIC, email, phone.
- Triage prompt includes concise snapshot + allowed routes and triage rules (fault, billing, status, refuse). Triage may be called with a masked user message only.
- Fault prompt includes current-turn outage/ticket facts from parallel checks and rules: use `open_ticket` for ticket creation/reuse; never invent ticket numbers or ETA; no credit handling; explain visit window accurately; if active outage, mention linked ticket and ETA from DB.
- Billing prompt includes rules: use `open_ticket('billing', ...)` for a billing complaint/ticket if needed; use `get_ticket_status` when a ticket ID is supplied; only propose `issue_credit` when customer explicitly asks for a bill credit/refund and a ticket ID is known; never state credit is approved or issued until the tool result confirms success; never invent approver; explain that a staff member must approve; on rejection say it needs further review; never bypass the monthly-fee cap.
- If snapshot loading fails, the node/model caller returns a safe busy response or retries once; it does not prompt with false account facts.

## 9. Guardrails and Middleware

### 9.1 Off-topic guardrail

Two layers:

1. **Graph entry guard (`route_entry`)**: deterministic `is_obviously_off_topic(last_human_text)` runs before any Gemini call. If true → route directly to `refuse`; otherwise → `triage`. This is the primary cost-saving guard for the top-level path.
2. **`before_agent` middleware**: `OffTopicBeforeAgentMiddleware` implements `before_agent` and short-circuits to a fixed refusal without calling the model. It is attached to the triage agent wrapper and tested directly, giving in-agent defense if an agent is invoked outside the graph.

The matcher is intentionally documented as a limited pattern list. It combines explicit off-topic patterns (jokes, cricket scores, essays/homework, general trivia, recipes, coding, etc.), service-domain keywords, conversational follow-up allowances, and generic question patterns. Ambiguous messages continue to LLM triage, which can still choose `refuse`.

`refuse` node: returns `{"messages": [AIMessage(content=FIXED_REFUSAL)]}`. No model/tool call.

### 9.2 PII redaction

- `redact_pii(text)` masks CNIC via regex `\b\d{5}-\d{7}-\d\b` → `[REDACTED CNIC]` and emails via a validated email regex → `[REDACTED EMAIL]`.
- Graph ingress (CLI/Chainlit) masks the human text before adding it to graph state and checkpoint. Triage also calls `redact_pii` defensively.
- `build_pii_middleware()` returns LangChain `PIIMiddleware` instances:
  - email: built-in type with `"redact"`/mask strategy;
  - CNIC: `pii_type="custom"` with a custom detector returning matches for the CNIC regex, using the installed API's match type/strategy.
  - `apply_to_input=True`, `apply_to_output=False`, `apply_to_tool_results=False` (tool results contain ticket data, not email/CNIC).
- Specialists are compiled with these middleware so even direct agent calls (tests or future surfaces) mask PII before every model request.
- Test hook: tests run a fake chat model that records every message it receives through the middleware and agent. Assertions verify raw email/CNIC are absent, masked placeholders are present, and triage receives only masked text.
- Logs never include raw message text, tool args containing summary text, or database rows.

### 9.3 Execution limits

- `ModelCallLimitMiddleware(run_limit=6, exit_behavior="end")` attached to fault and billing specialists. Documented rationale: a typical turn uses 1–3 model calls (tool call + final reply; HITL resume adds one), so six allows retries and multi-tool turns while bounding loops; triage is exactly one call.
- When the limit is reached, agent returns a safe message; no exception leaks. Tests inspect middleware configuration and run a looping fake model to confirm termination.

### 9.4 Tool errors

Implemented with installed `wrap_tool_call` middleware (decorator or `AgentMiddleware` subclass). Returns `SAFE_TOOL_ERROR`, logs only tool name + exception class. Tests inject a repository failure and assert safe `ToolMessage` and no traceback in customer output.

## 10. LangGraph Architecture

### 10.1 State and context

```python
class DeskState(MessagesState):
    route: str
    turn: int
    facts: Annotated[list[dict[str, Any]], operator.add]

class DeskContext(BaseModel):
    customer_id: int
    channel: str = "chat"
```

`DeskState` inherits `messages` with `add_messages`. `facts` uses `operator.add` so parallel nodes append independently. Each fact entry is `{"turn": int, "kind": "outage"|"tickets"|"error", "text": str}`. Triage increments `turn` so stale facts are ignored by the fault node.

Nodes accept LangGraph's runtime parameter where needed (`runtime: Runtime[DeskContext]`) to read trusted context, or closure dependencies. Node outputs are merged by reducers.

### 10.2 Graph diagram

```mermaid
flowchart TD
    START([START]) --> ENTRY{route_entry<br/>deterministic off-topic?}
    ENTRY -->|yes| REFUSE[refuse<br/>plain Python, no LLM]
    ENTRY -->|no| TRIAGE[triage<br/>Gemini structured output]
    TRIAGE -->|Command goto=fault| CHECK_OUT[check_outage<br/>plain Python]
    TRIAGE -->|Command goto=fault| CHECK_TIX[check_tickets<br/>plain Python]
    TRIAGE -->|billing| BILLING[billing<br/>create_agent + HITL]
    TRIAGE -->|status| STATUS[status<br/>plain Python]
    TRIAGE -->|refuse| REFUSE
    TRIAGE -->|model error| END([END])
    CHECK_OUT --> FAULT[fault<br/>create_agent + DeskReply]
    CHECK_TIX --> FAULT
    FAULT --> END
    BILLING --> END
    STATUS --> END
    REFUSE --> END
```

**Routing mechanics**

- `START` uses `add_conditional_edges(START, route_entry, {"triage": "triage", "refuse": "refuse"})`.
- `triage` node returns `Command(goto=..., update={"turn": prior_turn+1})`:
  - `fault` → `Command(goto=["check_outage", "check_tickets"], ...)` (list fan-out supported by installed LangGraph; if the installed version requires it, use `Send` objects to both nodes, preserving fan-out and fan-in semantics);
  - `billing` → `"billing"`;
  - `status` → `"status"`;
  - `refuse` → `"refuse"`.
  - On model failure: `Command(goto=END, update={"messages": [AIMessage(SAFE_MODEL_ERROR)]})`.
- `check_outage` and `check_tickets` have normal edges to `fault`; because `fault` has two incoming edges from the same superstep, LangGraph waits for both to finish before running it.
- If list fan-out via `Command` is not supported by the installed version, triage writes `route` and a conditional edge function returns `["check_outage", "check_tickets"]` for `fault`; this is the documented equivalent. All other routes still use `Command(goto=...)`. The final choice is recorded here and in tasks after verifying with the installed package.

### 10.3 Nodes

**`triage`**

1. Read last human message; apply `redact_pii` defensively.
2. Build dynamic snapshot; build triage messages (system = role + snapshot; human = masked message).
3. Call configured Gemini model with `with_structured_output(TriageDecision)` and bounded timeout/retries. Model call counter in tests proves guard-bypassed off-topic messages never reach this node.
4. Validate route; increment `turn`.
5. Return `Command` routing as above. Do not append internal reasoning to customer messages. Optionally append no AI message for triage.
6. Catch any model/parse exception → safe message + END.

**`check_outage` (parallel)**

- Runtime `customer_id` → repository `get_customer`, `find_active_outage(customer.area)`.
- Return `{"facts": [{"turn": state["turn"], "kind": "outage", "text": ...}]}`.
- No LLM. Reuses prompt/format helper. On exception, fact text says outage check unavailable.

**`check_tickets` (parallel)**

- Runtime `customer_id` → `list_unresolved_tickets`.
- Return `{"facts": [{"turn": state["turn"], "kind": "tickets", "text": ...}]}` with IDs/categories/status/latest event—no CNIC/email/phone.
- No LLM. On exception, safe fact text.

**`fault`**

1. Filter `state["facts"]` to `turn == state["turn"]`.
2. Build dynamic fault prompt with snapshot + current outage/ticket facts.
3. Construct fault specialist (`create_agent`) with model, tools `[check_outage, open_ticket]`, `response_format=DeskReply`, middleware `[PII, ModelCallLimit, ToolError, OffTopicBeforeAgent?]`, `context_schema=DeskContext`. (Factory per call keeps the prompt explicitly fresh; acceptable compile cost for MVP. Could cache compiled agent per snapshot if profiling requires, without changing behavior.)
4. Invoke with messages (masked history trimmed to a safe recent window) and `context=runtime.context`.
5. Extract `structured_response` (`DeskReply`) or final AIMessage; append only the customer-facing `AIMessage(content=reply.message)` to parent state. If no valid reply, safe fallback message.
6. Catch exceptions → safe message.

**`billing`**

- Precompiled `create_agent` subgraph added directly as a node so Human-in-the-Loop interrupts are native to the parent graph and resume through the top-level checkpointer.
- Dynamic prompt supplied per model call by a prompt middleware (`DynamicDeskPromptMiddleware`) that reads runtime customer context, injects role rules and current snapshot/facts, and rebuilds before each model call. Tools: `open_ticket`, `get_ticket_status`, `issue_credit`. `response_format` is not used; normal assistant text streams.
- Middleware order: dynamic prompt, PII, model call limit, tool error, human-in-the-loop. HITL policy applies only to `issue_credit` with `allow_accept/edit/reject` as appropriate (approve/reject required; optional edit may be allowed only if it re-validates in tool; for MVP approve/reject only is acceptable). The parent graph state receives the billing agent's messages via reducer; interrupt state is preserved in the top-level checkpoint.
- The node/system prompt requires the billing agent to respond after approval/rejection using the tool result; it must not claim issuance before success.

**`status`**

- Runtime `customer_id` → repository `list_unresolved_tickets`.
- Format deterministic plain-Python message: heading, each ticket ID, status, category, summary, latest event/time; or "You have no unresolved tickets right now." No LLM, no tools.
- On error → safe busy message.

**`refuse`**

- Deterministic fixed message:
  "I can help only with Sukoon Fiber service, complaints, tickets, and billing. I can't help with that request. If you have an internet or billing issue, please tell me what's happening."
- No LLM, no tools.

### 10.4 Stream output

- Graph-level async streaming uses `astream(..., stream_mode=["messages", "updates"], ...)`.
- In Chainlit, filter streamed `AIMessageChunk` items:
  - ignore chunks from `triage` (internal routing, marked/tagged internal);
  - ignore chunks without text content (tool-call argument streaming);
  - ignore ToolMessages, graph state, facts, and checkpoint metadata;
  - stream only final customer-facing assistant text from `fault`/`billing` (or other display nodes).
- If a customer-facing reply is produced by structured output (`DeskReply`) and therefore arrives as a completed value rather than readable text deltas, Chainlit sends the message via `cl.Message.stream_token` in small ordered chunks after the graph yields it. This keeps structured-output correctness without exposing JSON/tool args. The same message is not duplicated when `updates` emits the final AI message.
- Terminal mode uses synchronous `invoke` and prints the final AI message; for interrupts it prints pending approval details and asks for `approve`/`reject`.

## 11. Human-in-the-Loop Credit Lifecycle

```mermaid
sequenceDiagram
    participant C as Customer
    participant G as Top-level graph + checkpointer
    participant B as Billing agent (HITL)
    participant H as Human staff (terminal)
    participant T as issue_credit tool
    participant DB as Neon PostgreSQL

    C->>G: "Please credit PKR 1,000 on ticket 1003"
    G->>B: messages + DeskContext(7)
    B->>B: model proposes issue_credit(ticket_id=1003, amount=1000)
    B-->>G: interrupt before tool execution
    G-->>H: __interrupt__ with action request (ticket, amount, description)
    H->>G: Command(resume={"decisions":[{"type":"approve"}]})
    G->>B: resume
    B->>T: execute approved tool call
    T->>DB: BEGIN; ownership + fee check; INSERT credit with approved_by=DEMO_APPROVER_NAME; COMMIT
    DB-->>T: credit id / rejection
    T-->>B: ToolMessage(success or controlled rejection)
    B-->>G: final assistant message
    G-->>C: confirmation only after insert (or polite needs-review/rejection)
```

- **Pending interrupt presentation:** terminal demo extracts `result["__interrupt__"]` and displays action requests (tool name, args, description). Chainlit MVP sees the interrupted result and shows a clear pending-approval message ("Your credit request has been sent to a Sukoon Fiber staff member for approval...") rather than executing anything. It does not add approval buttons.
- **Approval identity:** `issue_credit` closure uses `settings.demo_approver_name`; no model-visible arg. README documents that production must replace this with authenticated staff identity (SSO/operator login).
- **Rejection path:** HumanInTheLoopMiddleware returns a rejection `ToolMessage` to the billing model; the billing prompt instructs it to say the credit request needs further review. Test asserts billing message contains review language and credit count unchanged.
- **Excess/ownership path:** even with approve, the tool validates and returns rejection. No insert.
- **Thread/config:** approvals use the same `thread_id` and `DeskContext` used for the initial request. Parent graph checkpointer must be present or HITL cannot pause.
- **HITL demo may stay terminal-only** per spec; chainlit shows pending message but approval workflow is demonstrated via `scripts/demo_credit.py`/`terminal`.

## 12. Persistence and Checkpointing

- `checkpointer.py` functions:
  - `open_sync_checkpointer(database_url)` context manager yields `PostgresSaver` from `PostgresSaver.from_conn_string(database_url)` (or the installed equivalent), calls `setup()` once, keeps context open until caller exits, then closes.
  - `open_async_checkpointer(database_url)` async context manager yields `AsyncPostgresSaver` from `AsyncPostgresSaver.from_conn_string(database_url)`, calls `await saver.setup()` once, keeps pool/connection open for app lifetime, closes at shutdown.
- Terminal: `with open_sync_checkpointer(database_url) as saver: graph = build_graph(..., checkpointer=saver); ...`
- Chainlit: module-level/session-safe app resources initialized in `@cl.on_app_startup`? (verify current Chainlit lifecycle hook); saver opened once, `await setup()`, graph compiled once, stored in a module global/context; closed in shutdown hook. Do not re-open or close per message. If Chainlit lacks startup hooks, lazily initialize once under an `asyncio.Lock` in `on_chat_start` and retain until process exit; close via `atexit`/shutdown if available.
- Thread IDs:
  - Terminal: `terminal:{customer_id}:{thread_name}` where `thread_name` defaults to `main`, so restart recalls history. Only the authenticated process chooses customer_id; one customer cannot address another's thread because login establishes it.
  - Chainlit: `chainlit:{customer_id}:{session_id}` using server-side `cl.context.session.id`. On new chat, new session ID → fresh thread. No shared threads.
- `setup()` creates checkpoint tables; tests query `to_regclass('public.checkpoints')` and checkpoint row counts. Application count scripts still count only the five app tables.
- Restart persistence test: terminal graph invocation 1 opens ticket → close checkpointer/app → new saver/graph with same `database_url` and thread_id → invocation 2 asks "What was my ticket number?" → model sees prior AI/human messages in checkpoint (fake model capture assertion) and/or deterministic recall test checks checkpoint state messages; real demo requires Gemini+DB credentials and is reported accordingly.

## 13. Error Handling Summary

| Failure | Behavior |
|---|---|
| Missing/invalid env | Startup `ConfigError` listing variable names only; no secret values. |
| DB connection/query failure | Repository raises sanitized `RepositoryError` (or psycopg error caught by tool/node); tool returns `SAFE_TOOL_ERROR`; node returns safe busy message; no traceback to customer. |
| Gemini timeout/rate limit/parse failure | Model configured with timeout/retry; node catches and returns `SAFE_MODEL_ERROR`; triage ends safely; specialist fallback if no structured reply. |
| Off-topic message | Fixed refusal, zero model calls. |
| PII in text | Masked before model/tool prompt/checkpoint; tool results and logs exclude PII. |
| Tool validation rejection | Controlled tool message explaining issue without internal details. |
| Credit over cap/foreign ticket | Rejected inside tool/repository even after approval; no row. |
| Ticket insert conflict | ON CONFLICT reuse; atomic event; exactly one unresolved ticket. |
| Mid-transaction failure | psycopg transaction rollback; no partial ticket/credit. |
| HITL reject | No tool execution; polite needs-review reply; no row. |
| Runaway agent | `ModelCallLimitMiddleware` ends run with safe message. |
| Unknown phone (Chainlit/terminal) | Fixed polite refusal; no graph/model invocation; can retry. |
| Checkpointer failure | App startup reports safe error and does not proceed half-initialized. |

Logging uses Python `logging` with a helper that logs only event names, tool/node names, error classes, and non-sensitive IDs (no raw message text, summary, email, CNIC, phone, DB URL, key).

## 14. Chainlit Frontend Architecture *(HISTORICAL — SUPERSEDED)*

> **Superseded by user override (2026-12-15).** The delivered browser stack is FastAPI + React/Vite and does **not** use Chainlit, `app.py`, `public/theme.json`, `public/styles.css`, or `chainlit_app.py`. Actual design:
>
> - `src/sukoon/api.py`: `create_app(repository=None, model=None, checkpointer=None, frontend_dist=None)`; FastAPI lifespan loads settings and opens `AsyncPostgresSaver` once in production, or uses injected fakes + `InMemorySaver` in tests. Endpoints: `GET /api/health`, `POST /api/auth/login`, `GET /api/auth/session`, `POST /api/auth/logout`, `POST /api/chat/new`, `POST /api/chat` (SSE). Sessions live in a process-local `SessionStore` keyed by an opaque `secrets.token_urlsafe(32)` cookie (`sukoon_session`, HttpOnly, SameSite=Lax). `SessionStore.reset` issues a new session ID/thread ID for new conversations. When `frontend/dist` exists it mounts `/assets` and falls back to `index.html` for SPA paths while returning 404 for unknown `/api/*` paths.
> - `src/sukoon/chat.py`: `stream_chat_turn(graph, message, thread_id=..., context=...)` merges graph `messages` + `updates` streams through `ChatStreamFilter`, emits `phase` events (`understanding`, `checking_service`, `writing_reply`), forwards only customer-safe assistant text as `token` events, detects `__interrupt__` to emit `pending_approval` + `done.pending_approval=true`, and maps internal errors through `customer_safe_text` to fixed safe messages. `ChatStreamFilter` discards text from AI messages that also carry tool calls and suppresses token duplication.
> - `frontend/`: React 19 + Vite 8 SPA; `src/api.js` performs same-origin fetch with SSE parsing; `LoginView.jsx` (phone form + 3 synthetic demo accounts), `ChatView.jsx` (sidebar account card, streaming chat, pending-approval card, composer), `App.jsx` (session boot, health polling, expiration handling), `styles.css` (near-black tokens, responsive breakpoints, reduced-motion support). Vite dev server proxies `/api` to `127.0.0.1:8000`; `npm run build` emits `frontend/dist`.
> - Pending approval on the web: after `pending_approval`, the browser session flag is set and subsequent `/api/chat` calls return the fixed notice without invoking the graph; no web approval UI exists. Approval is demonstrated in the terminal (`sukoon.demo` / `scripts/demo_credit.py`).
> - Verification: `pytest -q` → 85 passed, 3 skipped (external credentials); `npm run build` succeeds; an injected-fakes `TestClient` probe confirmed built SPA serving, login cookie, SSE fault turn creating ticket 1005, reset, and logout. Live Neon/Gemini/LangSmith and real-browser visual checks remain credential-/session-blocked.

The remainder of this section is retained as the original Chainlit design record only.

### 14.1 Backend callbacks (verify against installed Chainlit API)

- `app.py`: minimal launcher importing `sukoon.chainlit_app` (or direct callbacks if Chainlit requires root file).
- `chainlit_app.py`:
  - `@cl.on_chat_start`: initialize/ensure graph resources, send branded welcome message that asks for the registered phone number. Set `authenticated=False` in `cl.user_session`. No model call.
  - `@cl.on_message`:
    - If not authenticated: normalize phone via helper; `repo.find_customer_by_phone`. If found, store `customer_id`, `customer_name`, authenticated flag, and thread ID; send greeting/quick capability hint; no Gemini. If not found/invalid, fixed refusal and stay unauthenticated; no Gemini.
    - If authenticated: build `DeskContext(customer_id, channel="chainlit")`, mask PII in user text, call `graph.astream(..., config={"configurable": {"thread_id": thread_id}}, context=context, stream_mode=["messages","updates"])`.
    - Create `cl.Message` for assistant, stream only filtered content tokens via `msg.stream_token`, then `await msg.update()`. If result contains `__interrupt__`, send a pending-approval banner message (no approval execution in Chainlit). If no streamed tokens but final AI message exists (structured output/fallback), reveal via chunked `stream_token` helper.
    - Never show triage output, tool call args/results, raw graph updates, tracebacks.
  - `@cl.on_chat_end`/shutdown hook: clear per-session state only; do not close shared app resources per chat. App shutdown closes async checkpointer resources. (Exact hooks depend on installed version; fallback lazy initialization + `atexit` documented.)

- Authentication testability: pure helper `authenticate_phone(repo, raw_phone) -> Customer | None` and `make_thread_id(channel, customer_id, session_id)` without Chainlit context; callbacks call these helpers. Tests monkeypatch Chainlit context/session and send functions.

### 14.2 Streaming design

- Chainlit uses asynchronous graph streaming (`astream`), not `invoke`.
- Text tokens from final specialist messages are forwarded in order via `stream_token`; duplicate full updates are suppressed.
- Internal triage output is not forwarded.
- Tool progress indicator: Chainlit's native step/loading UI; minimal custom JS not required.

### 14.3 Visual system

- `public/theme.json` (Chainlit theme schema verified from installed version) sets dark/light variables; primary brand variables map to:
  - background `#050506`
  - main surface `#101114`
  - elevated surface `#17181d`
  - hairline border `rgba(255,255,255,0.08)`
  - primary text `#f5f5f7`
  - secondary text `#a1a1a6`
  - accent (restrained cool silver/blue) `#8ab4ff` or system blue, used sparingly.
- `public/styles.css` registered through Chainlit's supported custom-CSS config (exact config key verified against installed docs; likely `.chainlit/config.toml` `[UI] custom_css = "/public/styles.css"`). CSS:
  - Apple system font stack (`-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto, Helvetica, Arial, sans-serif`); no bundled proprietary fonts.
  - iPhone-inspired centered chat column, rounded composer capsule with hairline border, assistant message cards with subtle elevation, user message distinct bubble, branded header/logo and welcome panel.
  - Styling for status/ticket/outage/pending approval elements via Markdown structure and Chainlit classes where stable; avoid brittle selectors. Custom lightweight JS not used unless Chainlit cannot express focus/scroll behavior.
  - Motion: `@keyframes rise` message entrance 180–260ms ease-out, hover/focus transitions 150ms, restrained typing dot/opacity; wrapped in `@media (prefers-reduced-motion: reduce) { ... animation: none; transition: none; }`.
  - Responsive: max-width ~820px desktop, reduced horizontal padding and full-width composer on <= 640px, safe-area bottom padding for iPhone.
- Branding assets: simple original SVG mark (two smooth signal arcs/wave in a rounded square) and wordmark "Sukoon Fiber"; neutral, not copied from Apple trademarks.

### 14.4 Frontend verification

- Asset tests confirm theme colors, CSS registration, reduced-motion media query, mobile breakpoint, font fallback, no external proprietary font imports, and link from config.
- Chainlit helper tests verify known phone success, unknown rejection, separate thread IDs, context passed on each message, no auth model call, streaming filter.
- Browser check via `chainlit run app.py` + curl/HTTP if Gemini/Neon credentials exist; without credentials, launch with placeholder may fail at startup and is reported as not browser-verified.

## 15. Testing Plan

| Test file | Requirement focus | External credential? |
|---|---|---|
| `test_config.py` | Settings validation, secrets not printed, model factory params, tracing config | No (patched model) |
| `test_database.py` | Real Neon connection, schema/index exactness, counts, duplicate rejection, injection safety, rollback | Yes (`DATABASE_URL`) → BLOCKED if absent |
| `test_repository.py` | Ticket create/reuse/outage link/ETA/concurrency, ownership, credit rules, approver column | Real DB needed for full; fake repo tests for logic |
| `test_tools.py` | Runtime context, no `customer_id` arg, check_outage, get_ticket_status ownership, open_ticket DeskReply, credit cap/ownership | Fakes for deterministic; real DB optional |
| `test_prompts.py` | Dynamic snapshot fields, PII absent, visit window at boundary times | No |
| `test_guardrails.py` | Off-topic fixed refusal with zero model calls, service phrases allowed, status/refuse zero LLM | No |
| `test_pii.py` | Regex validity, mask output, PIIMiddleware + captured model inputs masked, no raw PII in prompts/log capture | No |
| `test_graph_routes.py` | Each triage route, Mermaid nodes/edges, parallel checks fan-out/fan-in, facts reducer, safe model failure | No (fake models) |
| `test_agent_fault.py` | Customer 2 new ticket linked to outage 1/ETA, customer 1 reuses 1001, DeskReply structured output, no duplicates | Fake model + real DB if available; fake repo deterministic tests always |
| `test_credits_hitl.py` | Pause before execution, approve creates one row with real approver, reject none, excessive none, foreign/nonpositive none, model cannot see approver/customer args, limit middleware | InMemorySaver/fake model + fake repo; real DB HITL optional |
| `test_persistence.py` | Checkpoint rows in Neon, restart recall, separate threads | Real DB required for checkpoint tests; memory-saver logic tests optional |
| `test_chainlit_app.py` | Auth helpers, unknown refusal no model, distinct threads, DeskContext propagation, streaming filter, pending approval message | Fake model/graph; Chainlit context mocked |
| `test_frontend_assets.py` | Theme tokens, CSS config registration, responsive, reduced motion, fonts, no heavy effects | No |
| `test_external_integrations.py` | Live Gemini smoke, live DB counts/index, LangSmith trace presence | Yes; skipped/reported BLOCKED when credentials absent |

`conftest.py` provides:

- `FakeChatModel` (LangChain `BaseChatModel` or `GenericFakeChatModel` wrappers) supporting scripted responses, tool calls, structured output, streaming, and call recording.
- `FakeClock`.
- `InMemorySaver` for graph/HITL tests.
- Optional real DB fixture that skips cleanly with a `BLOCKED` marker if `DATABASE_URL` is missing or unreachable.
- Markers: `external` for live credentials, `database` for Neon tests.

Run commands (documented in README):

```powershell
uv sync
uv run pytest -q
uv run python scripts/check_db.py
uv run python scripts/init_db.py
uv run python scripts/counts.py
uv run python scripts/graph_mermaid.py
uv run python scripts/verify_integrations.py
uv run python -m sukoon.demo
chainlit run app.py -w
```

## 16. Implementation Order

1. Phase 0 commit (specs + agents).
2. Project scaffold, dependencies resolved, config/clock/models/db/schema/seed/init/counts/check scripts.
3. Real Neon verification (if credentials supplied) + database tests.
4. Guardrails, prompts, middleware, tools.
5. Model factory + triage + specialist agents + LangGraph + parallel checks + Mermaid output.
6. HITL credit flow, terminal demo, checkpointer lifecycle.
7. Terminal test pass and live backend verification (or truthful blocked report).
8. Chainlit auth, streaming, session/thread safety.
9. Theme/CSS assets and Chainlit UI verification.
10. README, tasks sync, reviewer subagent, fixes, final full test run and report.

## 17. Timebox and Cut Order

Target 90 minutes with this priority:

- 0–15 min: Phase 0 inspection, agents, specs, spec commit.
- 15–28 min: scaffold, DB layer, schema/seed/init scripts, Neon validation if available.
- 28–50 min: model/tools/prompts/guardrails, exactly-once ticket, tests.
- 50–65 min: graph, persistence, HITL, guardrails, terminal verification.
- 65–75 min: Chainlit auth/streaming.
- 75–87 min: dark theme/frontend polish.
- 87–90 min: final tests, reviewer, report.

If behind, cut in this order: (1) parallel checks (FR-016), (2) Neon development-branch extras (not used anyway), (3) optional dynamic-prompt refinements. Never cut FR-008, FR-012, ownership checks, safe SQL, secrets protection, PII, or truthful reporting. Parallel checks are planned for inclusion because they are feasible and explicitly specified.

## 18. Open Decisions Resolved During Implementation

These are verified immediately after dependency installation and before finalizing code; any change from the plan is documented here and in tasks:

1. Exact compatible versions of `langchain`, `langgraph`, `langchain-google-genai`, `langgraph-checkpoint-postgres`, and Chainlit.
2. Exact `PIIMiddleware` custom-detector API and `wrap_tool_call` / `ModelCallLimitMiddleware` import paths and signatures.
3. Exact `ToolRuntime`, `Runtime`, context passing and `Command(goto=list)` support in the installed graph version; fallback conditional-edge fan-out.
4. Whether billing specialist as a directly-added subgraph with dynamic-prompt middleware resumes HITL correctly through the top-level checkpointer; fallback is a dedicated HITL wrapper node using the installed supported approval mechanism while preserving pause/resume semantics.
5. Exact Chainlit lifecycle hooks and custom CSS registration key; current docs/installed package are authoritative.
6. Current stable Gemini model identifier for `.env.example`.
