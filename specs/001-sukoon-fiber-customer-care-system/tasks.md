# Tasks — Sukoon Fiber Customer Care System

**Feature:** `001-sukoon-fiber-customer-care-system`  
**Rules:** Tasks are marked `[x]` / Completed only after their stated verification has actually run and passed. External-credential blockers are marked `[!]` / Blocked with evidence, never Completed.  
**Implementation override (2026-12-15):** Chainlit was removed by user decision; the browser stack is FastAPI (`src/sukoon/api.py`, `src/sukoon/chat.py`) + React/Vite (`frontend/`). T025–T027 were rewritten to match the delivered stack.

## Status Summary

| Status | Count |
|---|---:|
| Pending / In progress | 0 |
| Completed | 24 |
| Blocked | 6 |
| Total | 30 |

_Last synchronized: 2026-12-15 (after implementation, tests, frontend build, docs sync, and read-only reviewer sign-off). Review medium notes are recorded below as non-blocking follow-ups._

## Phase 0 — Inspection, Agents, Specification Gate

- [x] **T001 — Inspect environment and select existing skills** (FR-021, NFR-008)
  - Verified Python 3.12.6, uv, Node 24.23.0/npm 11.21.3, package versions, missing `.env` and absent credentials; loaded the required frontend design skill (`ui-ux-pro-max`) and queried it for the premium dark support-chat direction before writing UI code.
  - Evidence: inspection performed in this session; no secrets written or printed.

- [x] **T002 — Create OpenCode builder and reviewer agents** (FR-021)
  - `.opencode/agents/sukoon-builder.md` and `.opencode/agents/sukoon-reviewer.md` created in V2 format; reviewer remains read-only.
  - Evidence: commit `54243b0`.

- [x] **T003 — Complete four consistent Phase 0 specification artifacts** (FR-021)
  - Constitution, `spec.md`, `plan.md`, `tasks.md` authored and later synchronized with the FastAPI + React override and actual verification results.
  - Evidence: commits `a1e77eb` plus docs sync commit.

- [x] **T004 — Commit specification artifacts before implementation** (FR-021)
  - Spec/agent artifacts were committed before implementation began.
  - Evidence: `git log --stat`: `54243b0` (agents), `a1e77eb` (specs), then implementation commit.

## Phase 1 — Scaffold, Configuration, Database Foundation

- [x] **T005 — Scaffold uv project and verify installed APIs** (FR-001, FR-003, NFR-004)
  - `pyproject.toml`, `.gitignore`, `.env.example`, `src/sukoon/` package; Chainlit removed per override; FastAPI/uvicorn installed; `uv run` works; imports smoke-checked.
  - Evidence: `tests/test_config_security.py` static checks pass; no Chainlit/OpenAI dependency remains.

- [x] **T006 — Implement settings, secrets handling, model factory, tracing config** (FR-001, FR-003, FR-018)
  - Pydantic settings with `SecretStr`, startup validation naming missing variables only, `ChatGoogleGenerativeAI` factory (`vertexai=False`, model from `MODEL`, timeout/retries, temperature 0.2), LangSmith env mapping.
  - Evidence: `tests/test_config_security.py` pass (offline). Live model/trace calls are credential-blocked under T023/T027.

- [x] **T007 — Implement injectable clock, timezone, visit-window helpers** (FR-007)
  - `clock.py`, Asia/Karachi conversion, visit window 09:00–21:00 with boundary behavior.
  - Evidence: `tests/test_clock_prompts.py` pass.

- [x] **T008 — Author schema.sql and seed.sql** (FR-002)
  - Five tables, exact `one_open_ticket_per_category` partial unique index, constraints/indexes, identities starting 1001; synthetic seed 8/2/4/6/0, phones `0300-0000101`–`108`, ticket 1001, ticket 1003, active Gulshan-e-Iqbal outage with relative ETA, resolved G-11 outage.
  - Evidence: `tests/test_sql_schema_static.py` pass; real Neon apply is blocked under T010.

- [!] **T009 — Implement db.py, check_db.py, init_db.py, counts.py** (FR-001, FR-002, FR-004)
  - Implemented in `src/sukoon/db.py` + `scripts/`; static/unit behavior verified offline; **live run against Neon not executed**.
  - Evidence: `BLOCKED BY EXTERNAL CREDENTIAL: DATABASE_URL is not configured` (no `.env`; variable absent from process env).

- [!] **T010 — Verify Neon connectivity, counts, index and duplicate rejection** (FR-002, NFR-001, NFR-003)
  - `scripts/check_db.py`, `init_db.py`, `counts.py` cannot run without a database URL; counts/index/duplicate behavior verified only via static SQL tests and `FakeRepository`.
  - Evidence: `BLOCKED BY EXTERNAL CREDENTIAL: DATABASE_URL is not configured`.

## Phase 2 — Repository, Tools, Prompts, Guardrails

- [x] **T011 — Define Pydantic domain and agent models** (FR-005, FR-008, FR-012, FR-015)
  - `DeskContext`, `DeskReply`, `TriageDecision`, customer/outage/ticket/event/credit/result records in `models.py`.
  - Evidence: `tests/test_fault_flow.py`, `tests/test_credits_hitl.py`, `tests/test_tools.py` pass.

- [x] **T012 — Implement repository layer with parameterized SQL** (FR-004, FR-005, FR-006, FR-008, FR-012)
  - `repository.py` holds all SQL: ownership predicates, atomic `INSERT ... ON CONFLICT (customer_id, category) WHERE status <> 'resolved' DO NOTHING RETURNING`, ticket + initial event in one transaction, credit validation/insert, row counts. FakeRepository mirrors semantics for offline tests.
  - Evidence: `tests/test_sql_schema_static.py` AST/SQL checks pass; `tests/test_tools.py`, `tests/test_fault_flow.py`, `tests/test_credits_hitl.py` pass. Live DB tests remain blocked (T010).

- [x] **T013 — Implement deterministic guardrails and PII helpers** (FR-010, FR-011, FR-014)
  - Off-topic matcher + fixed refusal/safe-busy strings, CNIC regex + email masking, `redact_pii`, `customer_safe_text`.
  - Evidence: `tests/test_guardrails_pii.py`, `tests/test_graph_routing_and_limits.py` pass (off-topic/status zero model calls; PII masked).

- [x] **T014 — Implement prompts and customer snapshot builder** (FR-007)
  - Dynamic prompt context with name, plan, area, active outage, visit availability; excludes CNIC/email/phone; current-turn facts filter stale facts.
  - Evidence: `tests/test_clock_prompts.py` pass.

- [x] **T015 — Implement LangChain middleware wrappers** (FR-010, FR-011, FR-013, FR-014)
  - `before_agent` off-topic guard, `PIIMiddleware` for email + custom CNIC regex, `ModelCallLimitMiddleware`, tool-error wrapper returning safe `ToolMessage`.
  - Evidence: `tests/test_guardrails_pii.py`, `tests/test_tools.py`, `tests/test_graph_routing_and_limits.py` pass.

- [x] **T016 — Implement ToolRuntime tools** (FR-005, FR-006, FR-008, FR-012)
  - `check_outage`, `get_ticket_status`, `open_ticket`, `issue_credit`; schemas exclude `customer_id`/`approved_by`; ownership/cap enforced server-side.
  - Evidence: `tests/test_tools.py` pass (customer 7 vs ticket 1001, customer 3 vs 1003, cap, approver closure, safe tool errors).

## Phase 3 — Agents, Graph, Persistence, Terminal Verification

- [x] **T017 — Implement triage structured classifier and fault specialist** (FR-003, FR-007, FR-008, FR-015)
  - Triage via configured model `with_structured_output(TriageDecision)`; fault agent via `create_agent` with `[check_outage, open_ticket]` and `DeskReply` structured output; dynamic prompt + middleware.
  - Evidence: `tests/test_fault_flow.py` pass with scripted fake model.

- [x] **T018 — Implement billing specialist with HITL credit approval** (FR-012, FR-015)
  - Billing agent with `[open_ticket, get_ticket_status, issue_credit]`, `HumanInTheLoopMiddleware` on `issue_credit`, interrupt paused before execution, resume via `Command`.
  - Evidence: `tests/test_credits_hitl.py` pass: zero credits before resume; approve → exactly one row with server approver; reject → no row; excessive after approval → tool rejects/no row; non-owned ticket → no row.

- [x] **T019 — Build StateGraph with routing, plain nodes, parallel checks** (FR-015, FR-016)
  - Entry guard; triage `Command` routing; `check_outage` + `check_tickets` fan-out/fan-in with `facts: Annotated[list, operator.add]`; `status`/`refuse` plain Python; safe fallbacks for failed checks/errors.
  - Evidence: `tests/test_fault_flow.py`, `tests/test_graph_routing_and_limits.py`, `tests/test_persistence.py` pass.

- [x] **T020 — Print/validate Mermaid graph** (FR-020, FR-015)
  - `scripts/graph_mermaid.py` compiles with injected fakes and prints Mermaid.
  - Evidence: rerun post-hardening: exit 0, 35 output lines; all required nodes/edges present.

- [!] **T021 — Implement checkpointer lifecycle helpers** (FR-009)
  - `PostgresSaver` sync context and `AsyncPostgresSaver` async context implemented in `checkpointer.py`; `setup()` once; `InMemorySaver` restart-recall tests pass; **real Neon checkpoint tables not confirmed**.
  - Evidence: `BLOCKED BY EXTERNAL CREDENTIAL: DATABASE_URL is not configured` (2 skips in `tests/test_external_integrations.py`).

- [!] **T022 — Build terminal demo with HITL review workflow** (FR-012, FR-017-adjacent, FR-020)
  - `src/sukoon/demo.py` interactive conversation + approve/reject implemented; fake-model terminal flows verified in tests and `scripts/demo_credit.py` (exit 0). **Live terminal run not executed.**
  - Evidence: `python -m sukoon.demo` exits 1 with safe configuration error naming missing variables; live run `BLOCKED BY EXTERNAL CREDENTIAL`.

- [!] **T023 — Run terminal backend verification and critical demonstrations** (FR-002, FR-006, FR-008, FR-009, FR-010, FR-011, FR-012)
  - Offline equivalents PASS: new ticket 1005 linked to outage 1 (counts 8/2/5/7/0), customer 1 reuse of 1001, ownership denial, HITL approve/reject/cap, captured-model-input PII masking, off-topic/status zero-model-call, parallel facts + stale-fact filtering, restart recall with same saver.
  - **Real Neon/Gemini terminal demonstrations not executed** — `BLOCKED BY EXTERNAL CREDENTIAL` (`DATABASE_URL`, `GEMINI_API_KEY`, `MODEL` absent; `.env` absent).

- [x] **T024 — Write and run automated test suite** (NFR-007, NFR-008, all FRs)
  - 12 modules under `tests/` using `FakeChatModel`, `FakeRepository`, `FixedClock`, `InMemorySaver`; external tests gated by env presence.
  - Evidence: `.venv\Scripts\python.exe -m pytest -q` → **85 passed, 3 skipped** in ~20 s. Skips: `2× DATABASE_URL`, `1× GEMINI_API_KEY/MODEL`, all `BLOCKED BY EXTERNAL CREDENTIAL`.

## Phase 4 — FastAPI API and React Frontend *(override: originally Chainlit)*

- [x] **T025 — Implement FastAPI auth, thread isolation, context, SSE streaming** (FR-017)
  - `api.py` endpoints + `SessionStore`; plain-Python phone lookup; HttpOnly `sukoon_session` cookie; `web:{customer_id}:{session_id}` threads; `DeskContext(channel="web")`; `AsyncPostgresSaver` in lifespan (injected `InMemorySaver` in tests); `/api/chat` SSE filtering; pending-approval notice with session pause; `/api/chat/new`; logout.
  - Evidence: `tests/test_api.py`, `tests/test_chat_stream.py` pass; injected-fakes `TestClient` SPA probe verified `/api/health`, login cookie, SSE fault turn (ticket 1005 created, counts 8/2/5/7/0, no tool/internal text in stream), new chat, logout → 401.

- [x] **T026 — Implement premium dark React frontend and assets** (FR-019)
  - `frontend/` React 19 + Vite 8 + custom `styles.css`: near-black tokens, split login with demo accounts, streaming chat workspace, pending-approval card, responsive mobile layout, reduced-motion rules, inline SVG icons + favicon.
  - Evidence: `npm run build` succeeded (Vite 8.4.4; `dist/index.html`, 24.28 kB CSS, 245.80 kB JS); built SPA served by FastAPI via probe. Manual browser visual check NOT PERFORMED.

- [!] **T027 — Verify end-to-end API + frontend behavior** (FR-017, FR-019)
  - Offline injection probe PASS (SPA assets served 200, SSE fault turn end-to-end, session reset/logout); CSS responsive/reduced-motion rules present. **Real live backend + browser visual/responsive verification NOT PERFORMED** because credentials are absent and no browser session was run.
  - Evidence: `BLOCKED BY EXTERNAL CREDENTIAL` (`uvicorn sukoon.api:app` startup requires `.env`); visual check not claimed.

## Phase 5 — Documentation and Final Review

- [x] **T028 — Write README and keep tasks synchronized** (FR-020)
  - README rewritten with overview, architecture, setup, API, frontend, verification status table, known limitations; spec/plan/tasks synced with override.
  - Evidence: commit `2a65f65`; `uv run pytest -q` re-verified the documented test command.

- [x] **T029 — Run Sukoon Reviewer subagent, fix critical/high findings** (FR-021, NFR-008)
  - Read-only `sukoon-reviewer` subagent reviewed backend API/graph/tools/middleware/repository and the React frontend.
  - Result: **no critical or high findings**. Static checks passed for session-only identity, tool schema exclusion of `customer_id`/`approved_by`, parameterized SQL + ownership predicates, partial-index conflict target, single-transaction ticket/event write, HITL pause before credit execution with no web approve/resume path, ownership/cap/server approver re-validation, PII masking before the graph, SSE event allow-list, SPA path confinement, safe errors, and no secrets in source.
  - Three non-blocking medium notes recorded under "Review Follow-ups" below.

- [x] **T030 — Final validation and structured status report** (NFR-008, FR-020)
  - Final checks run: `uv run pytest -q` → `85 passed, 3 skipped`; `scripts/demo_credit.py` → exit 0; `scripts/graph_mermaid.py` → exit 0 (35 lines); `scripts/verify_integrations.py` → exit 0 with 3 `[BLOCKED]` lines; `python -m sukoon.demo` → exit 1 with safe config error naming only missing variables; `npm run build` → success; built-SPA FastAPI probe → PASS.
  - Secret scan: only placeholder/synthetic URLs in `.env.example` and tests; `.env` absent; no credential literals in tracked files.
  - Git: commits `4dc844c` (backend + API + frontend + tests + scripts + SQL) and `2a65f65` (docs sync), following `54243b0` (agents) and `a1e77eb` (specs).

## Blocked Items

| Task(s) | Missing credential/service | Evidence |
|---|---|---|
| T009, T010, T012 (live), T021, T023 (live), T027 (live backend) | `DATABASE_URL` (Neon PostgreSQL) | `.env` absent; variable absent from process env; external tests skip with `BLOCKED BY EXTERNAL CREDENTIAL: DATABASE_URL is not configured` |
| T017–T023 (live model), T027 (live E2E) | `GEMINI_API_KEY`, `MODEL` | external Gemini test skips with `BLOCKED BY EXTERNAL CREDENTIAL: GEMINI_API_KEY is not configured`; `scripts/verify_integrations.py` reports `[BLOCKED] gemini` |
| FR-018 live trace | `LANGSMITH_API_KEY` | `scripts/verify_integrations.py` reports `[BLOCKED] langsmith` |
| T027 visual browser check | Browser session + running live backend | Not performed; no browser was launched |

## Review Follow-ups (non-blocking medium notes from `sukoon-reviewer`)

1. **`SessionStore` expiry/eviction (`src/sukoon/api.py`):** server-side sessions have no expiry timestamp or eviction and are process-local; the 12-hour cookie `max-age` is client-side only. A captured token would remain valid until logout/restart, and multiple workers would not share sessions. Recommended: store an expiry on `WebSession`, reject/evict expired entries in `get()`/`create()`.
2. **Pending-approval flag on aborted streams (`src/sukoon/api.py`):** `live.pending_approval` is set only when the SSE generator receives the `pending_approval` event; if the browser disconnects while the graph pauses, the flag can stay false until another attempt. Recommended: also set the flag from `done.pending_approval` and/or inspect `graph.aget_state(...).interrupts` before streaming.
3. **New-chat waiting on in-flight stream (`src/sukoon/api.py`):** `new_chat` awaits `session.lock`, so starting a new conversation while a long turn streams can wait for that turn. Recommended: bound the wait or swap thread state without blocking on the turn.
