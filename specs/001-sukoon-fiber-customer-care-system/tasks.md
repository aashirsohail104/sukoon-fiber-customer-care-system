# Tasks — Sukoon Fiber Customer Care System

**Feature:** `001-sukoon-fiber-customer-care-system`  
**Rules:** Tasks are in dependency order. A task is marked `[x]` / Completed only after its stated verification has actually run and passed. External-credential blockers are marked `[!]` / Blocked with evidence, never Completed.

## Status Summary

| Status | Count |
|---|---:|
| Pending | 28 |
| In progress | 0 |
| Completed | 0 |
| Blocked | 0 |

_Last synchronized: 2026-12-15 (Phase 0, before implementation)._

## Phase 0 — Inspection, Agents, Specification Gate

- [ ] **T001 — Inspect environment and select existing skills** (FR-021, NFR-008)
  - Inspect workspace, git, Python, uv, existing files, env var names/presence, OpenCode config/skills; verify current OpenCode V2 agent format and PyPI/docs for the stack.
  - Verify: inspection notes recorded in final report; only existing relevant skills referenced.

- [ ] **T002 — Create OpenCode builder and reviewer agents** (FR-021)
  - `.opencode/agents/sukoon-builder.md` (primary orchestrator) and `.opencode/agents/sukoon-reviewer.md` (read-only subagent with V2 permission rules).
  - Verify: valid V2 frontmatter; reviewer denies edit/shell mutations; global OpenCode config unchanged.

- [ ] **T003 — Complete four consistent Phase 0 specification artifacts** (FR-021)
  - `.specify/memory/constitution.md`, `spec.md`, `plan.md`, `tasks.md`.
  - Verify: requirements IDs referenced consistently; no implementation source files exist yet.

- [ ] **T004 — Commit specification artifacts before implementation** (FR-021)
  - Commit the four spec artifacts separately from any implementation.
  - Verify: `git log --stat` shows spec commit; working tree clean before source work.

## Phase 1 — Scaffold, Configuration, Database Foundation

- [ ] **T005 — Scaffold uv project and verify installed APIs** (FR-001, FR-003, NFR-004)
  - `pyproject.toml`, package skeleton, `.gitignore`, `.env.example`; resolve compatible versions; inspect installed LangChain/LangGraph/Chainlit APIs and update plan open decisions.
  - Verify: `uv sync` succeeds; import smoke checks pass; no secret in repo.

- [ ] **T006 — Implement settings, secrets handling, model factory, tracing config** (FR-001, FR-003, FR-018)
  - Pydantic settings with `SecretStr`, startup validation, `ChatGoogleGenerativeAI` factory (single model-name source, temp ≤0.2, timeout, retries), LangSmith configuration.
  - Verify: tests for validation, no secret repr, model params, tracing on/off.

- [ ] **T007 — Implement injectable clock, timezone, visit-window helpers** (FR-007)
  - `clock.py`, Asia/Karachi conversion, visit window rules at 09:00/21:00 boundaries.
  - Verify: fake-clock boundary tests.

- [ ] **T008 — Author schema.sql and seed.sql** (FR-002)
  - Five tables, exact partial unique index, check constraints, supporting indexes, identity starting 1001; synthetic seed counts 8/2/4/6/0 with relative outage ETA and sequence fix.
  - Verify: static review against spec; applied on real Neon if `DATABASE_URL` exists.

- [ ] **T009 — Implement db.py, check_db.py, init_db.py, counts.py** (FR-001, FR-002, FR-004)
  - Direct URL connection with preserved params, explicit close/transactions, connectivity output without secrets, schema+seed runner, five counts.
  - Verify: unit tests for connection cleanup; live run against Neon when available, else Blocked.

- [ ] **T010 — Verify Neon connectivity, counts, index and duplicate rejection** (FR-002, NFR-001, NFR-003)
  - Run `check_db.py`, `init_db.py`, `counts.py`; duplicate unresolved customer 1/no_internet must fail; resolved duplicate succeeds.
  - Verify: PASS with real database; otherwise `[!]` Blocked by external credential with exact missing variable.

## Phase 2 — Repository, Tools, Prompts, Guardrails

- [ ] **T011 — Define Pydantic domain and agent models** (FR-005, FR-008, FR-012, FR-015)
  - `DeskContext`, `DeskReply`, `TriageDecision`, customer/outage/ticket/event/credit/result records.
  - Verify: schema/field tests; DeskReply exact fields.

- [ ] **T012 — Implement repository layer with parameterized SQL** (FR-004, FR-005, FR-006, FR-008, FR-012)
  - Customer/outage/ticket queries, ownership filters, atomic `open_or_reuse_ticket` with `ON CONFLICT ... WHERE status <> 'resolved'`, initial event same transaction, credit validation+insert, row counts.
  - Verify: fake and real-DB tests for ownership, reuse, foreign ticket hidden, rollback, injection safety, cap.

- [ ] **T013 — Implement deterministic guardrails and PII helpers** (FR-010, FR-011, FR-014)
  - Off-topic matcher + fixed refusal/safe messages, CNIC regex + email masking, `redact_pii`.
  - Verify: unit tests for zero-model off-topic routing, service keyword non-refusal, PII masking, limitations.

- [ ] **T014 — Implement prompts and customer snapshot builder** (FR-007)
  - Dynamic prompt for triage/fault/billing with name, plan, area, active outage, visit availability, no CNIC/email/phone; current-turn facts integration.
  - Verify: captured prompts at boundary times contain required facts and exclude PII.

- [ ] **T015 — Implement LangChain middleware wrappers** (FR-010, FR-011, FR-013, FR-014)
  - `before_agent` off-topic guard, PIIMiddleware for email/custom CNIC, ModelCallLimitMiddleware, wrap_tool_call safe ToolMessage.
  - Verify: fake model/tool tests proving no model call for guard, masked model input instrumentation, limit parameters, safe tool error.

- [ ] **T016 — Implement ToolRuntime tools** (FR-005, FR-006, FR-008, FR-012)
  - `check_outage`, `get_ticket_status`, `open_ticket` (returns typed result), `issue_credit` (server approver closure).
  - Verify: tool schema excludes `customer_id`/`approved_by`; ownership test customer 3 vs 7; customer 2 new ticket; customer 1 reuse; credit cap/ownership.

## Phase 3 — Agents, Graph, Persistence, Terminal Verification

- [ ] **T017 — Implement triage structured classifier and fault specialist** (FR-003, FR-007, FR-008, FR-015)
  - Triage uses configured model `with_structured_output(TriageDecision)`; fault uses `create_agent` with `[check_outage, open_ticket]`, `DeskReply` structured output, dynamic prompt, middleware.
  - Verify: fake-model tests route correctly and produce DeskReply; PII redaction before triage.

- [ ] **T018 — Implement billing specialist with HITL credit approval** (FR-012, FR-015)
  - `create_agent` with `[open_ticket, get_ticket_status, issue_credit]`, HumanInTheLoopMiddleware on `issue_credit`, dynamic prompt, PII/limit/tool-error middleware, proper interrupt/resume through checkpointer.
  - Verify: pause before execute; approve → one row with approver; reject → no row + review message; excessive even approved → no row; model args exclude approver/customer.

- [ ] **T019 — Build StateGraph with routing, plain nodes, parallel checks** (FR-015, FR-016)
  - Entry guard conditional, triage Command/fallback routing, `check_outage` + `check_tickets` fan-out/fan-in with `facts: Annotated[list, operator.add]`, turn tagging, `status`/`refuse` plain Python nodes, safe error fallbacks.
  - Verify: each route tested; status/refuse zero model calls; both checks run before fault; stale facts ignored.

- [ ] **T020 — Print/validate Mermaid graph** (FR-020, FR-015)
  - `scripts/graph_mermaid.py` compiles graph with injected fake/real deps and prints Mermaid.
  - Verify: output includes all required nodes/edges; script exits 0 without credentials.

- [ ] **T021 — Implement checkpointer lifecycle helpers** (FR-009)
  - `PostgresSaver` sync context and `AsyncPostgresSaver` async context; `setup()` once; no premature close.
  - Verify: unit/integration test; checkpoint tables/rows confirmed in Neon when credentials available, else Blocked.

- [ ] **T022 — Build terminal demo with HITL review workflow** (FR-012, FR-017-adjacent, FR-020)
  - Phone login in plain Python, thread IDs, graph invoke, print interrupts, accept approve/reject, resume, safe exit and checkpointer cleanup.
  - Verify: drive with fake model/repo in tests; real run when credentials exist.

- [ ] **T023 — Run terminal backend verification and critical demonstrations** (FR-002, FR-006, FR-008, FR-009, FR-010, FR-011, FR-012)
  - Real DB counts/index; Customer 2 outage-linked ticket; Customer 1 reuse; concurrent duplicate test; Customer 3/7 ownership; HITL approve/reject/cap; PII captured-model-input; off-topic no model call; restart memory.
  - Verify: record PASS/FAIL/BLOCKED for each demonstration with command/evidence; never mark unrun as PASS.

- [ ] **T024 — Write and run automated test suite** (NFR-007, NFR-008, all FRs)
  - Implement test files listed in plan; run `uv run pytest -q`; mark external tests honestly.
  - Verify: `pytest` summary with total/passed/failed/blocked counts captured for final report.

## Phase 4 — Chainlit and Custom Frontend

- [ ] **T025 — Implement Chainlit auth, thread isolation, context, streaming** (FR-017)
  - Server-side phone lookup, unknown refusal without model call, session fields, `chainlit:{customer_id}:{session.id}` thread ID, `DeskContext` on every message, AsyncPostgresSaver lifecycle, `astream` token filtering, pending approval message (no approve buttons), safe error display.
  - Verify: helper/app tests for known/unknown login, thread isolation, context, streaming order, no internal data leakage.

- [ ] **T026 — Implement premium dark theme, CSS, branding assets and config** (FR-019)
  - `public/theme.json`, `public/styles.css`, SVG logo/favicon, Chainlit UI config registration; near-black tokens, system fonts, responsive layout, restrained motion, reduced-motion support.
  - Verify: asset/config tests; inspect rendered page/browser if app can launch with available credentials, otherwise report browser verification status truthfully.

- [ ] **T027 — Verify Chainlit end-to-end and frontend behavior** (FR-017, FR-019)
  - Launch Chainlit, check auth, two customers' isolation, streaming, mobile/desktop layout, reduced motion.
  - Verify: record PASS/FAIL/BLOCKED per check with evidence; manual browser checks cannot be claimed without running.

## Phase 5 — Documentation and Final Review

- [ ] **T028 — Write README and keep tasks synchronized** (FR-020)
  - All 20 README topics, setup commands, env vars, architecture diagrams, known limitations (phone login, keyword guard, demo approver, terminal-only approval).
  - Verify: README sections checklist; tasks status matches evidence.

- [ ] **T029 — Run Sukoon Reviewer subagent, fix critical/high findings** (FR-021, NFR-008)
  - Read-only review of implementation for defects/security/requirement gaps; fix critical/high; re-run affected tests.
  - Verify: findings and resolutions recorded; no unrelated changes discarded.

- [ ] **T030 — Final validation and structured status report** (NFR-008, FR-020)
  - Full test suite, git status/log, secret scan, schema/index check, README command check, requirement-by-requirement PASS/FAIL/PARTIAL/BLOCKED, final recommendation.
  - Verify: report claims match concrete evidence; remaining work listed honestly.

## Blocked Items

_None recorded yet. External blockers will be added here with the missing credential/service and affected tasks._
