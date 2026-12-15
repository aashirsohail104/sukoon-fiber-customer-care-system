# Sukoon Fiber Customer Care System — Engineering Constitution

**Ratified:** 2026-12-15  
**Version:** 1.0.0  
**Scope:** Every artifact, commit, test, and runtime component in the `sukoon-fiber-customer-care-system` repository.

## Product Principle

> **One fault. One ticket per customer and category. No money without a human.**

The product is a customer-care system, not a general-purpose chatbot. PostgreSQL is the source of truth. The language model understands language and chooses among permitted actions; it never owns facts, identity, authorization, ticket state, or money.

## Core Principles

### 1. Provider and model configuration

- The Gemini Developer API is the selected and only LLM provider.
- The official LangChain integration, `langchain-google-genai` (`ChatGoogleGenerativeAI`), is used.
- No OpenAI dependency, OpenAI SDK, or OpenAI API key is required or permitted.
- Vertex AI is not configured unless the product explicitly changes this constitution.
- The model identifier comes from the `MODEL` environment variable and is loaded once at startup. No source module hardcodes a model name.
- Only a real, currently available Gemini model identifier may be placed in `.env.example`.
- Low temperature, a bounded request timeout, and a small retry count are configured in one place.

### 2. Data ownership and truth

- Neon PostgreSQL is the authoritative and only durable data store for customers, outages, tickets, ticket events, credits, and conversation checkpoints.
- The LLM never invents a database result, ticket number, outage ETA, credit amount, approval, or customer identity.
- Application data lives in five tables: `customers`, `outages`, `tickets`, `ticket_events`, and `credits`.
- The partial unique index `one_open_ticket_per_category` on `tickets (customer_id, category) WHERE status <> 'resolved'` is the database-level deduplication mechanism. It must not be replaced by a Python-only check.
- A ticket and its initial `ticket_events` row are inserted in the same transaction. A failure rolls back both.

### 3. Secrets and configuration

- Secrets exist only in `.env` (ignored by Git) or the process environment.
- `.env.example` contains names and safe placeholders only.
- The full `DATABASE_URL`, including its query parameters, is secret and is never printed, committed, logged, or shown to the model.
- Only the direct Neon connection string is used for the application and the LangGraph checkpointer. Pooled endpoints are not used for checkpoint setup.
- `sslmode=require` and any other parameters in `DATABASE_URL` are preserved.
- No secret, connection string, or API key appears in source code, tests, fixtures, screenshots, or documentation.

### 4. Safe data access

- Every SQL statement uses psycopg parameters (`%s`). f-strings, concatenation, and `.format()` must never build SQL, including for identifiers, filters, or `IN` lists.
- SQL lives in the repository layer, never in prompts, tools directly, or the browser layer.
- Repository functions receive validated scalar inputs and return typed records or `None`.
- Tool failures are converted into controlled, customer-safe responses. Raw database exceptions, stack traces, and connection details are never exposed to a customer.
- Transaction rollback and connection cleanup are explicit and tested.

### 5. Identity and authorization

- Customer identity comes only from trusted runtime context (`DeskContext.customer_id`), established by server-side authentication.
- A `customer_id` supplied in a customer message is untrusted data and is ignored for authorization.
- `customer_id` is never a model-generated tool parameter.
- Ticket reads, ticket reuse, and credit issuance enforce ownership inside database queries, not only in prompt instructions.
- Cross-customer access returns the same polite not-found/unauthorized response as a missing record, so ticket existence is not disclosed.

### 6. Human approval of money

- No bill credit is issued without explicit human approval.
- Credit execution pauses before the tool runs using Human-in-the-Loop middleware and a persistent checkpointer.
- A rejected request creates no credit row.
- Validation executes inside the `issue_credit` tool even after approval: the ticket must belong to the authenticated customer, the amount must be a positive integer, and the amount must not exceed that customer's `monthly_fee`.
- The approver identity is supplied by server-side configuration representing the authenticated staff operator, never by the model. For this classroom MVP it is a fixed demo approver; production must derive it from staff SSO.
- The customer is never told a credit was issued before a successful database insert.
- The `credits` table requires a non-empty `approved_by` value and a positive `amount`.

### 7. Specification before implementation

- Phase 0 produces four mutually consistent artifacts: this constitution, `spec.md`, `plan.md`, and `tasks.md`.
- These artifacts are reviewed and committed before any implementation source file is created.
- Every requirement has an identifier, a design response, and an identifiable test or demonstration.
- Only verified work is marked completed. Blocked or externally unverified work is reported truthfully.
- Steps 8 (exactly-once ticket) and 11 (human-approved credits) from the source guide are never removed or reduced.
- When time is constrained, optional enhancements are cut before safety, privacy, ownership, deduplication, or approval requirements.

### 8. Privacy and guardrails

- Synthetic sample data only. No real customer personal information appears in seeds, tests, screenshots, or docs.
- The model receives masked email addresses and CNIC numbers through LangChain's PII middleware and a graph-level redaction defense.
- Unmasked personal details are never logged.
- Clearly out-of-scope requests are refused deterministically before any Gemini call. The keyword guardrail is a limited first line of defense, not a claim of complete natural-language understanding.
- Execution limits bound runaway model/tool loops.

### 9. Maintainability and truthfulness

- Prefer simple, explicit modules with one responsibility over unnecessary abstraction.
- The owner can trace every requirement from spec to code to test.
- Dependencies are declared in `pyproject.toml` and locked with `uv.lock`.
- The LLM integration is not reported as verified until a real request succeeds against the Gemini Developer API. Database and frontend checks are not reported as verified without real execution evidence.
- Failures are never hidden behind fabricated success messages.

## Amendment Procedure

Any change to this constitution requires an explicit written amendment, review of affected requirements, and a separate commit. Removing or weakening the database deduplication index, runtime identity model, PII protection, or human approval gate is not permitted for this project.
