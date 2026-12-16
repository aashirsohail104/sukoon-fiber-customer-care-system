# PDF Compliance Matrix — Complaint Desk vs. SFCCS

Source requirement sheet: `complaint-desk-project-guide (2).pdf` — **"Project: Complaint Desk — LangChain, LangGraph and Neon Postgres — 15 steps, two hours"** (15 pages including the SQL appendix).

This matrix is the single source of truth for remediation status. A row is **PASS** only when the implementation and named test/command actually ran with the recorded evidence. Rows needing an unavailable external credential are **BLOCKED**, not PASS.

## Scope and intentional technology overrides

| PDF specifies | SFCCS uses (user-approved override) | Status |
|---|---|---|
| Chainlit chat UI | FastAPI (`src/sukoon/api.py`, `src/sukoon/chat.py`) + React/Vite (`frontend/`) | Intentional exception — documented |
| OpenAI `gpt-5.4-mini` + `langchain[openai]` | Gemini Developer API via `ChatGoogleGenerativeAI`, model read from `.env` `MODEL` | Intentional exception — documented |
| Neon Serverless Postgres | Neon-compatible PostgreSQL; local embedded PostgreSQL 16.2 fallback for this machine; Neon credentials absent | Neon steps BLOCKED; local PostgreSQL evidence labelled separately |

## Baseline (before remediation, branch `remediation/pdf-compliance` at `cd2ed96`)

- Backend tests: 88 passed, 0 skipped (`pytest -q`).
- Frontend production build: PASS (`npm run build`).
- Local database (`DATABASE_URL` = `127.0.0.1/sukoon`): 8 customers / 2 outages / 4 tickets / 6 ticket events / 0 credits after re-seed.
- Backup taken before migration: `.localdb/backups/pre-pdf-remediation-20261216.dump` (custom format `pg_dump`).
- Credentials present in `.env` (names only): `DATABASE_URL`, `GEMINI_API_KEY`, `MODEL`. Missing: `NEON_DEV_DATABASE_URL`, `NEON_PRODUCTION_DATABASE_URL`, `LANGSMITH_API_KEY` (empty), `STAFF_ACCESS_CODE` (added locally during remediation). No secret values are recorded here.

## Phase 1 — Database (Steps 1–3)

| Step | Requirement | Implementation | Test / command | Result | Evidence | Status |
|---|---|---|---|---|---|---|
| 1 | `db.py` + `check_db.py`; direct connection; clear one-line error when `DATABASE_URL` missing; no credentials printed | `src/sukoon/db.py`, `scripts/check_db.py`, `src/sukoon/config.py` | `python scripts/check_db.py` | Pending | Pending | PENDING |
| 2 | Exact appendix `schema.sql` + `seed.sql`; counts 8/2/4/6/0; duplicate unresolved insert rejected by partial unique index; original people/tickets/events | `sql/schema.sql`, `sql/seed.sql`, `sql/drop_app_tables.sql`, `scripts/init_db.py`, `scripts/counts.py` | `python scripts/init_db.py`, `python scripts/counts.py`, `pytest tests/test_sql_schema_static.py` | Pending | Pending | PENDING |
| 3 | Neon `dev` vs `production` branch; delete ticket 1004 + two events on `dev` → 3 tickets on dev, 4 on production; restore dev | `scripts/neon_branch_check.py` (requires real Neon URL pairs) | `python scripts/neon_branch_check.py --execute` | Blocked: no Neon credentials/branch | `.env` has no `NEON_DEV_DATABASE_URL` / `NEON_PRODUCTION_DATABASE_URL`; `DATABASE_URL` is local `127.0.0.1` | BLOCKED |

## Phase 2 — Agent and tools (Steps 4–9)

| Step | Requirement | Implementation | Test / command | Result | Evidence | Status |
|---|---|---|---|---|---|---|
| 4 | Model from `MODEL` at startup; low temperature, timeout, retries; `create_agent`; no model name in source | `src/sukoon/config.py`, `src/sukoon/agents.py` | `pytest tests/test_config_security.py tests/test_graph_routing_and_limits.py` | Pending | Pending | PENDING |
| 5 | `check_outage(area)`, `get_ticket_status(ticket_id)`, parameterized SQL, injection string finds nothing and tables survive | `src/sukoon/tools.py`, `src/sukoon/repository.py` | `pytest tests/test_tools.py tests/test_sql_schema_static.py` + live injection probe | Pending | Pending | PENDING |
| 6 | `DeskContext` runtime identity; no tool takes `customer_id`; ownership in SQL; customer 3 denied 1003, customer 7 reads 1003 | `src/sukoon/models.py`, `src/sukoon/tools.py`, `src/sukoon/repository.py` | `pytest tests/test_tools.py`, live API/SQL ownership probe | Pending | Pending | PENDING |
| 7 | Dynamic prompt with name/plan/area/active outage/visit hours 09:00–21:00; after-hours says next morning; fakeable clock | `src/sukoon/prompts.py`, `src/sukoon/clock.py`, `src/sukoon/middleware.py` | `pytest tests/test_clock_prompts.py` | Pending | Pending | PENDING |
| 8 | `open_ticket` outage linking + DB ETA; ticket + first event in one transaction; reuse existing; `asyncio.gather` concurrent request leaves one row/event; typed `DeskReply` | `src/sukoon/repository.py`, `src/sukoon/tools.py`, `src/sukoon/models.py` | `pytest tests/test_fault_flow.py tests/test_live_postgres.py` | Pending | Pending | PENDING |
| 9 | PostgreSQL checkpointer on same DB, `.setup()` once, thread per conversation; live restart recalls ticket number | `src/sukoon/checkpointer.py`, `src/sukoon/api.py`, `scripts/live_restart_check.py` | `pytest tests/test_persistence.py`, live two-process restart probe | Pending | Pending | PENDING |

## Phase 3 — Safety and control (Steps 10–12)

| Step | Requirement | Implementation | Test / command | Result | Evidence | Status |
|---|---|---|---|---|---|---|
| 10 | `before_agent` off-topic refusal before any model call; email + CNIC masking before model and checkpoint | `src/sukoon/guardrails.py`, `src/sukoon/middleware.py`, `src/sukoon/graph.py` | `pytest tests/test_guardrails_pii.py` | Pending | Pending | PENDING |
| 11 | `issue_credit` capped at `monthly_fee`; `HumanInTheLoopMiddleware`; approve adds exactly one row, reject adds none, over-cap rejected even when approved, non-owned rejected; approver from authenticated staff; React staff Approve/Reject workflow resumes exact thread | `src/sukoon/tools.py`, `src/sukoon/repository.py`, `src/sukoon/agents.py`, `src/sukoon/staff.py`, `src/sukoon/api.py`, `frontend/src/StaffView.jsx` | `pytest tests/test_credits_hitl.py tests/test_staff_api.py`, live PG HITL probe | Pending | Pending | PENDING |
| 12 | `ModelCallLimitMiddleware`; safe tool-error boundary; broken query returns calm sentence + safe ToolMessage; `run_limit=1` ends politely | `src/sukoon/middleware.py`, `src/sukoon/tools.py` | `pytest tests/test_tools.py tests/test_graph_routing_and_limits.py` | Pending | Pending | PENDING |

## Phase 4 — Graph and browser (Steps 13–15)

| Step | Requirement | Implementation | Test / command | Result | Evidence | Status |
|---|---|---|---|---|---|---|
| 13 | `StateGraph(MessagesState)` with `DeskContext`; triage/`Command`; fault/billing agents with scoped tools; plain Python `status`/`refuse`; Mermaid; four sample messages route fault/billing/status/refuse | `src/sukoon/graph.py`, `src/sukoon/agents.py`, `scripts/graph_mermaid.py` | `pytest tests/test_graph_routing_and_limits.py`, live route probe | Pending | Pending | PENDING |
| 14 | Parallel `check_outage` + `check_tickets` before fault; `operator.add` facts reducer; fault waits for and uses both; 1-second timing overlap proof; no-reducer error proof | `src/sukoon/graph.py` | `pytest tests/test_graph_parallel.py` | Pending | Pending | PENDING |
| 15 | React browser app; phone lookup in plain Python; unknown phone refused before model; server-side session + `DeskContext`; `AsyncPostgresSaver`; streaming; unique thread id; customer isolation; LangSmith trace | `frontend/`, `src/sukoon/api.py`, `src/sukoon/auth.py`, `src/sukoon/chat.py`, `src/sukoon/checkpointer.py` | TinyFish two-session browser run; `python scripts/verify_integrations.py` | LangSmith blocked; two-session/browser pending | No `LANGSMITH_API_KEY`; TinyFish re-run pending | PARTIAL |

## Non-functional requirements

| NFR | Requirement | Implementation | Test / command | Result | Evidence | Status |
|---|---|---|---|---|---|---|
| NFR-1 | Secrets only in gitignored `.env`; missing value stops app with sentence; never printed | `.gitignore`, `src/sukoon/config.py`, scripts | `pytest tests/test_config_security.py`, `python scripts/check_db.py` missing-URL probe | Pending | Pending | PENDING |
| NFR-2 | Every SQL query parameterized, including test/evidence scripts | `src/sukoon/repository.py`, scripts | `pytest tests/test_sql_schema_static.py` | Pending | Pending | PENDING |
| NFR-3 | Truth: ticket ids/status/ETA/credit amounts come from DB/tool results | `src/sukoon/tools.py`, `src/sukoon/graph.py`, prompts | `pytest tests/test_fault_flow.py tests/test_clock_prompts.py` | Pending | Pending | PENDING |
| NFR-4 | Ownership: `customer_id` only from runtime context; SQL predicates enforce ownership | `src/sukoon/models.py`, `src/sukoon/tools.py`, `src/sukoon/repository.py` | `pytest tests/test_tools.py` + live ownership probe | Pending | Pending | PENDING |
| NFR-5 | Failure: safe customer sentences, no traceback | `src/sukoon/guardrails.py`, `src/sukoon/middleware.py`, `src/sukoon/graph.py`, `src/sukoon/api.py` | `pytest tests/test_tools.py tests/test_api.py` | Pending | Pending | PENDING |
| NFR-6 | Privacy: synthetic appendix data only; email/CNIC masked before model | `sql/seed.sql`, `src/sukoon/guardrails.py`, `src/sukoon/middleware.py` | `pytest tests/test_guardrails_pii.py tests/test_sql_schema_static.py` | Pending | Pending | PENDING |
| NFR-7 | Progress: preserve existing history; numbered commits for remediation; do not rewrite old commits | Git branch `remediation/pdf-compliance` | `git log --oneline` | Pending | Existing 7 commits preserved; remediation commits numbered | IN PROGRESS |

## Definition of done

| DoD item | How shown | Test / command | Result | Evidence | Status |
|---|---|---|---|---|---|
| One fault, one ticket | Same complaint twice; two simultaneous requests leave one row | `pytest tests/test_fault_flow.py tests/test_live_postgres.py` | Pending | Pending | PENDING |
| Outage first | Gulshan-e-Iqbal customer gets DB ETA, not technician promise | `pytest tests/test_fault_flow.py`, live demo #1 | Pending | Pending | PENDING |
| Own tickets only | Customer 3 cannot read 1003; customer 7 can | `pytest tests/test_tools.py`, live ownership probe | Pending | Pending | PENDING |
| Safe SQL | Injection string finds nothing; no string-built SQL; tables remain | live injection probe, static AST test | Pending | Pending | PENDING |
| No money without a human | Approve adds one credit row; reject adds none | `pytest tests/test_credits_hitl.py tests/test_staff_api.py`, live HITL probe | Pending | Pending | PENDING |
| Credit cap | Above monthly fee (5,500 for customer 7) rejected even if approved | `pytest tests/test_credits_hitl.py` | Pending | Pending | PENDING |
| Personal data masked | Printed/captured model input shows masked CNIC/email | `pytest tests/test_guardrails_pii.py` | Pending | Pending | PENDING |
| Off-topic costs nothing | Refused request has zero model calls/usage metadata | `pytest tests/test_guardrails_pii.py` | Pending | Pending | PENDING |
| Memory survives restart | Ticket number recalled after process restart on same thread | `scripts/live_restart_check.py`, live probe | Pending | Pending | PENDING |
| Status without a model | `status` node plain Python, zero model calls | `pytest tests/test_graph_routing_and_limits.py` | Pending | Pending | PENDING |
| Branch isolation | `dev` and `production` show different ticket counts | `scripts/neon_branch_check.py` | Blocked: no Neon credentials | Pending | BLOCKED |
| Two windows, two customers | Two independent browser sessions see no shared tickets/history | TinyFish two-session run + API isolation test | Pending | Pending | PENDING |

## Demo scenarios (original appendix dataset)

| # | Phone | Message | Required outcome | Result | Evidence | Status |
|---|---|---|---|---|---|---|
| 1 | 0300-0000102 | My internet stopped working an hour ago. | New ticket linked to outage 1; ETA from DB | Pending | Pending | PENDING |
| 2 | 0300-0000102 | Hello? Still no internet! | Same ticket number; no new row | Pending | Pending | PENDING |
| 3 | 0300-0000107 | Any update on my billing complaint? | Answered by `status` node with ticket 1003 | Pending | Pending | PENDING |
| 4 | 0300-0000107 | I was charged twice. Please credit one month. | Pauses for staff approval; no credit before approval | Pending | Pending | PENDING |
| 5 | 0300-0000105 | Tell me a joke about cricket. | Fixed refusal; zero model calls | Pending | Pending | PENDING |
| — | 0300-0000103 | Status of ticket 1003 (customer 3) | Polite not-found; no data leak | Pending | Pending | PENDING |

## Stretch goals

| Goal | Requirement | Implementation | Test / command | Result | Evidence | Status |
|---|---|---|---|---|---|---|
| A | Staff Approve/Reject controls resume real interrupted graph with original thread id; separate staff auth; `approved_by` = authenticated approver | `src/sukoon/staff.py`, `src/sukoon/api.py`, `frontend/src/StaffView.jsx` | `pytest tests/test_staff_api.py` + TinyFish/local staff flow | Pending | Pending | PENDING |
| B | Bill-explainer specialist reading only actual plan/billing data; never invent line items | `src/sukoon/agents.py`, `src/sukoon/tools.py`, `src/sukoon/prompts.py` | `pytest tests/test_stretch_goals.py` | Pending | Pending | PENDING |
| C | Dev-only time travel from before triage with changed message; route changes; production conversations untouched | `src/sukoon/time_travel.py`, `scripts/time_travel_demo.py` | `pytest tests/test_stretch_goals.py`, dev script | Pending | Pending | PENDING |
| D | 3 tickets same area within 30 minutes → propose outage → interrupt for network engineer approval → write only after confirmation | `src/sukoon/graph.py`, `src/sukoon/repository.py` | `pytest tests/test_stretch_goals.py` | Pending | Pending | PENDING |
| E | Manual agent loop with `bind_tools` + `ToolNode` + `tools_condition` compared with `create_agent`; production agent unchanged | `src/sukoon/manual_loop.py`, `scripts/manual_loop_compare.py` | `pytest tests/test_stretch_goals.py` | Pending | Pending | PENDING |
| F | Roman Urdu customer input → Roman Urdu reply with same safety/DB/tool behavior | `src/sukoon/guardrails.py`, `src/sukoon/prompts.py`, `src/sukoon/graph.py` | `pytest tests/test_stretch_goals.py`, live probe | Pending | Pending | PENDING |

## Evidence and commands log

Populated as remediation commits land. No row is marked PASS from a mock-only test when the requirement explicitly demands a real integration check.
