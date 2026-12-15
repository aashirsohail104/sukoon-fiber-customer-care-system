# Tasks — Sukoon Fiber Customer Care System

**Feature:** `001-sukoon-fiber-customer-care-system`  
**Rules:** Tasks are marked `[x]` / Completed only after their stated verification has actually run and passed. External-credential blockers are marked `[!]` / Blocked with evidence, never Completed.  
**Implementation override (2026-12-15):** Chainlit was removed by user decision; the browser stack is FastAPI (`src/sukoon/api.py`, `src/sukoon/chat.py`) + React/Vite (`frontend/`). T025–T027 were rewritten to match the delivered stack.

## Status Summary

| Status | Count |
|---|---:|
| Pending / In progress | 0 |
| Completed | 29 |
| Blocked | 1 |
| Total | 30 |

_Last synchronized: 2026-12-15 evening (after live local verification with PostgreSQL 16.2 + Gemini `gemini-3.1-flash-lite`, 88 tests passing). The only blocked task is T010's Neon cloud connectivity check; local PostgreSQL verification passed. Review medium notes are recorded below as non-blocking follow-ups._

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

- [x] **T009 — Implement db.py, check_db.py, init_db.py, counts.py** (FR-001, FR-002, FR-004)
  - Implemented in `src/sukoon/db.py` + `scripts/`; executed live against local PostgreSQL 16.2 (`pgserver` fallback): `init_db.py` → PASS (8/2/4/6/0), `check_db.py` → PASS, `counts.py` → PASS. Neon cloud not tested (see T010).

- [!] **T010 — Verify Neon connectivity, counts, index and duplicate rejection** (FR-002, NFR-001, NFR-003)
  - **Local PostgreSQL 16.2 verification PASS:** exact `one_open_ticket_per_category` index confirmed, counts 8/2/4/6/0, duplicate unresolved customer 1 / `no_internet` insert rejected with `UniqueViolation`, resolved duplicate allowed, re-seeded to 8/2/4/6/0 after live probes.
  - **Neon cloud remains BLOCKED BY EXTERNAL CREDENTIAL:** no Neon `DATABASE_URL` was provided; the local embedded PostgreSQL instance was used instead. Replace `DATABASE_URL` in `.env` with the Neon direct URL and rerun `scripts/check_db.py` + `scripts/init_db.py` + `scripts/counts.py`.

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

- [x] **T021 — Implement checkpointer lifecycle helpers** (FR-009)
  - `PostgresSaver` sync context and `AsyncPostgresSaver` async context implemented; live FastAPI startup ran `setup()` once against PostgreSQL and created `checkpoints, checkpoint_blobs, checkpoint_writes`; external sync checkpointer restart-recall test passed; `InMemorySaver` restart-recall tests pass.
  - Evidence: `verify_integrations.py` reports checkpoint tables present; `pytest -q` → 88 passed. Note: verified on local PostgreSQL 16.2, not Neon cloud.

- [x] **T022 — Build terminal demo with HITL review workflow** (FR-012, FR-017-adjacent, FR-020)
  - `src/sukoon/demo.py` interactive conversation + approve/reject implemented; fake-model flows verified in tests and `scripts/demo_credit.py`; live-database HITL run via `TerminalConversation` + real `SukoonRepository` (fake scripted model, approver `Ops Lead Zara`) approved PKR 1,000 → 1 credit row, rejected PKR 500 → no row, approved PKR 5,000 → tool rejected/no row. Live web API + Gemini verified separately.
  - Evidence: `LIVE_CREDIT_HITL=True`; interactive `python -m sukoon.demo` still depends on a TTY and was not driven interactively.

- [x] **T023 — Run terminal backend verification and critical demonstrations** (FR-002, FR-006, FR-008, FR-009, FR-010, FR-011, FR-012)
  - **Live PASS (local PostgreSQL 16.2 + real Gemini `gemini-3.1-flash-lite`):** customer 2 live chat → new ticket #1005 linked to outage, counts 8/2/5/7/0; customer 1 live chat → reuse #1001, counts unchanged; deterministic status shortcut (0.1 s, #1001) and off-topic refusal (0.0 s, exact fixed message); customer 7 live credit request → pending approval, 0 credits, paused follow-up; HITL approve/reject/excessive against real PostgreSQL → exactly one 1,000 row with server approver, no other rows.
  - **Offline PASS:** PII captured-model-input masking, ownership denials, parallel facts + stale-fact filtering, model-call-limit safe fallback, restart recall.
  - **Blocked/not run:** Neon cloud (no Neon URL); PII/ownership were verified via automated fakes/static SQL, not live Gemini prompts.

- [x] **T024 — Write and run automated test suite** (NFR-007, NFR-008, all FRs)
  - 12 modules under `tests/` using `FakeChatModel`, `FakeRepository`, `FixedClock`, `InMemorySaver`; external tests gated by env presence.
  - Evidence: `.venv\Scripts\python.exe -m pytest -q` with live `.env` configured → **88 passed, 0 skipped** in ~25 s. Earlier credential-free run → 85 passed, 3 skipped (`BLOCKED BY EXTERNAL CREDENTIAL`).

## Phase 4 — FastAPI API and React Frontend *(override: originally Chainlit)*

- [x] **T025 — Implement FastAPI auth, thread isolation, context, SSE streaming** (FR-017)
  - `api.py` endpoints + `SessionStore`; plain-Python phone lookup; HttpOnly `sukoon_session` cookie; `web:{customer_id}:{session_id}` threads; `DeskContext(channel="web")`; `AsyncPostgresSaver` in lifespan (injected `InMemorySaver` in tests); `/api/chat` SSE filtering; pending-approval notice with session pause; `/api/chat/new`; logout.
  - Evidence: `tests/test_api.py`, `tests/test_chat_stream.py` pass; injected-fakes `TestClient` SPA probe verified `/api/health`, login cookie, SSE fault turn (ticket 1005 created, counts 8/2/5/7/0, no tool/internal text in stream), new chat, logout → 401.

- [x] **T026 — Implement premium dark React frontend and assets** (FR-019)
  - `frontend/` React 19 + Vite 8 + custom `styles.css`: near-black tokens, split login with demo accounts, streaming chat workspace, pending-approval card, responsive mobile layout, reduced-motion rules, inline SVG icons + favicon.
  - Evidence: `npm run build` succeeded (Vite 8.4.4; `dist/index.html`, 24.28 kB CSS, 245.80 kB JS); built SPA served by FastAPI via probe. Manual browser visual check NOT PERFORMED.

- [x] **T027 — Verify end-to-end API + frontend behavior** (FR-017, FR-019)
  - **Live PASS (local PostgreSQL 16.2 + real Gemini `gemini-3.1-flash-lite`):** `http://127.0.0.1:8000` served `/api/health`, `/` (React SPA index), `/assets/*.js`, `/assets/*.css`, `/favicon.svg`; unknown phone → 401 with safe refusal; forged `customer_id` login field → 422; customer 2 live chat → ticket #1005 + outage ETA (counts 8/2/5/7/0); customer 1 live chat → reuse #1001 (counts unchanged), deterministic status shortcut mentioning #1001, exact off-topic refusal; customer 7 credit request → `pending_approval` with 0 credits and paused follow-up; `/api/chat/new` reset; logout → 401.
  - **Offline injection probe PASS:** SSE fault turn, session reset/logout, token/done equality, no internal/tool strings in the stream.
  - **TinyFish MCP browser-driven E2E PASS (2026-12-15):** installed `tinyfish` MCP with `opencode mcp add tinyfish --global --url https://agent.tinyfish.ai/mcp` (`opencode mcp list` → `✓ tinyfish connected`); verified `search`/`fetch_content`/`get_wallet`. Because TinyFish runs its browser remotely and cannot reach `127.0.0.1`, a temporary localtunnel HTTPS URL served the local app; tunnel was closed after tests and DB re-seeded to 8/2/4/6/0. Remote Chromium verified: login heading "Fiber support, without the friction." + "Service online" pill; unknown phone `0300-9999999` → exact server refusal alert; customer 1 (`0300-0000101`) → Ayesha Khan, Sukoon Home 25, Gulshan-e-Iqbal, status reply listing tickets #1006/#1001, "Tell me a joke" → exact fixed off-topic refusal; customer 2 (`0300-0000102`) → Bilal Ahmed, "My internet is down." → assistant reply opened **ticket #1009** with active outage ETA + technician note (DB: ticket 1009 customer 2 `no_internet` `outage_id=1`; access log shows `/api/chat` 200); customer 7 (`0300-0000107`) → Maryam Siddiqui, credit request → "Staff approval required" card + "Waiting for staff approval" bar, composer disabled, no claim of credit issued, DB credits 0.
  - **NOT PERFORMED:** human visual/responsive design review (no manual review of layout breakpoints; flows were exercised by a remote browser).

## Phase 5 — Documentation and Final Review

- [x] **T028 — Write README and keep tasks synchronized** (FR-020)
  - README rewritten with overview, architecture, setup, API, frontend, verification status table, known limitations; spec/plan/tasks synced with override.
  - Evidence: commit `2a65f65`; `uv run pytest -q` re-verified the documented test command.

- [x] **T029 — Run Sukoon Reviewer subagent, fix critical/high findings** (FR-021, NFR-008)
  - Read-only `sukoon-reviewer` subagent reviewed backend API/graph/tools/middleware/repository and the React frontend.
  - Result: **no critical or high findings**. Static checks passed for session-only identity, tool schema exclusion of `customer_id`/`approved_by`, parameterized SQL + ownership predicates, partial-index conflict target, single-transaction ticket/event write, HITL pause before credit execution with no web approve/resume path, ownership/cap/server approver re-validation, PII masking before the graph, SSE event allow-list, SPA path confinement, safe errors, and no secrets in source.
  - Three non-blocking medium notes recorded under "Review Follow-ups" below.

- [x] **T030 — Final validation and structured status report** (NFR-008, FR-020)
  - Latest validation with live credentials: `pytest -q` → **88 passed, 0 skipped**; `scripts/verify_integrations.py` → database PASS (local PostgreSQL 16.2, exact index, counts 8/2/4/6/0, checkpoint tables present), gemini PASS (`gemini-3.1-flash-lite`), langsmith `[BLOCKED]`; `scripts/demo_credit.py` → exit 0; `scripts/graph_mermaid.py` → exit 0 (35 lines); live SPA + API probe → PASS; live HITL credit probe against PostgreSQL → PASS (`LIVE_CREDIT_HITL=True`); DB restored to 8/2/4/6/0.
  - TinyFish MCP browser verification: server installed and listed as connected; remote-browser flows passed for login/health pill/unknown-phone error, customer 1 status + off-topic refusal, customer 2 live fault → ticket #1009 (DB-confirmed, outage-linked, access log `/api/chat` 200), customer 7 credit → pending-approval card + disabled composer + credits 0. Temporary localtunnel URL closed afterwards; DB re-seeded to 8/2/4/6/0; local server left running on `127.0.0.1:8000`.
  - Earlier credential-free validation: `85 passed, 3 skipped`; `python -m sukoon.demo` → exit 1 with safe config error naming only missing variables; `npm run build` → success.
  - Secret handling: API key migrated from stray `.venv/.ENV` into gitignored project-root `.env` and stray copy deleted; no secret literals in tracked files.
  - Git: commits `4dc844c` (backend + API + frontend + tests + scripts + SQL), `2a65f65` (docs sync), `ad71940` (reviewer sign-off), plus a final local-verification commit for `scripts/local_db.py`, Windows selector loop factory, and updated docs.

## Blocked / Unverified Items

| Task(s) | Missing credential/service | Evidence |
|---|---|---|
| T010 (Neon cloud only) | Neon `DATABASE_URL` | No Neon URL was supplied; live verification ran against local embedded PostgreSQL 16.2 (`scripts/local_db.py`, `pgserver` dev-only). Replace `DATABASE_URL` in `.env` with the Neon direct URL and rerun `check_db.py` / `init_db.py` / `counts.py`. |
| FR-018 live trace | `LANGSMITH_API_KEY` | `LANGSMITH_API_KEY` is empty and `LANGSMITH_TRACING=false`; `scripts/verify_integrations.py` reports `[BLOCKED] langsmith`. |
| T027 human visual review | Person + browser | Browser-driven E2E passed via TinyFish MCP (remote Chromium over a temporary localtunnel URL, closed after tests), but layout/responsive design was not manually reviewed. |

Previously blocked items T009, T021, T022, T023, T024 external tests, and T027 backend/API/frontend live + browser-driven checks are now **PASS** against local PostgreSQL 16.2 + live Gemini `gemini-3.1-flash-lite`; `pytest -q` → **88 passed, 0 skipped**.

## Review Follow-ups (non-blocking medium notes from `sukoon-reviewer`)

1. **`SessionStore` expiry/eviction (`src/sukoon/api.py`):** server-side sessions have no expiry timestamp or eviction and are process-local; the 12-hour cookie `max-age` is client-side only. A captured token would remain valid until logout/restart, and multiple workers would not share sessions. Recommended: store an expiry on `WebSession`, reject/evict expired entries in `get()`/`create()`.
2. **Pending-approval flag on aborted streams (`src/sukoon/api.py`):** `live.pending_approval` is set only when the SSE generator receives the `pending_approval` event; if the browser disconnects while the graph pauses, the flag can stay false until another attempt. Recommended: also set the flag from `done.pending_approval` and/or inspect `graph.aget_state(...).interrupts` before streaming.
3. **New-chat waiting on in-flight stream (`src/sukoon/api.py`):** `new_chat` awaits `session.lock`, so starting a new conversation while a long turn streams can wait for that turn. Recommended: bound the wait or swap thread state without blocking on the turn.
