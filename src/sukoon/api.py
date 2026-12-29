"""FastAPI backend for the Sukoon Fiber React chat interface.

Security model
--------------
* Identity is established server-side by phone lookup (plain Python, no LLM).
* The browser receives only an opaque, HttpOnly session cookie; it never sends
  ``customer_id`` or a thread ID. Customer identity and per-session thread IDs
  stay in server memory.
* Chat turns stream Server-Sent Events containing only customer-facing text,
  coarse phases, and fixed pending-approval notices. Internal routing, tool
  calls, tool results, and graph state never leave the server.
* Phone identification is a classroom demonstration, not production auth.
  Real deployments need verified authentication (OTP/SSO).
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Literal

from . import __version__, db
from .auth import UNKNOWN_PHONE_MESSAGE, authenticate_phone, greeting_for, make_thread_id
from .chat import PENDING_APPROVAL_MESSAGE, stream_chat_turn
from .checkpointer import open_async_checkpointer
from .config import (
    ConfigError,
    build_chat_model,
    configure_tracing,
    load_settings,
)
from .demo import final_ai_text
from .graph import build_graph
from .guardrails import SAFE_BUSY, SAFE_MODEL_ERROR
from .models import Customer, DeskContext
from .repository import SukoonRepository
from .staff import (
    STAFF_ALREADY_DECIDED_MESSAGE,
    STAFF_AUTH_REQUIRED_MESSAGE,
    STAFF_INVALID_CODE_MESSAGE,
    STAFF_NOT_CONFIGURED_MESSAGE,
    ApprovalStore,
    DbApprovalStore,
    DbStaffSessionStore,
    StaffSessionStore,
    StaffUser,
    ensure_web_state_schema,
    verify_staff_code,
)

logger = logging.getLogger(__name__)


def selector_loop_factory() -> asyncio.AbstractEventLoop:
    """Event loop factory compatible with psycopg's async driver.

    On Windows uvicorn's default ``auto`` loop is a ``ProactorEventLoop``,
    which psycopg refuses to use for async connections. Pass this factory to
    uvicorn so the async checkpointer works on Windows as well as Linux/macOS:

        uvicorn sukoon.api:app --loop sukoon.api:selector_loop_factory
    """

    return asyncio.SelectorEventLoop()


COOKIE_NAME = "sukoon_session"
STAFF_COOKIE_NAME = "sukoon_staff_session"
COOKIE_MAX_AGE_SECONDS = 60 * 60 *12
STAFF_COOKIE_MAX_AGE_SECONDS = 60 * 60 * 8
MAX_MESSAGE_LENGTH = 4000

# Synthetic demo slots shown on the login screen. Names are never hardcoded
# here: they are looked up from the customers table so the login cards always
# match the account that actually opens.
DEMO_ACCOUNT_SPECS: tuple[tuple[str, str], ...] = (
    ("0300-0000101", "Open no-internet ticket #1001"),
    ("0300-0000102", "Gulshan outage · new-ticket demo"),
    ("0300-0000107", "Billing ticket #1003 · credit approval"),
)
AUTH_REQUIRED_MESSAGE = "Please verify your registered phone number to start chatting."
SESSION_ENDED_MESSAGE = "Your session has ended. Please verify your phone number again."
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


# ---------------------------------------------------------------------------
# Server-side web sessions
# ---------------------------------------------------------------------------


@dataclass
class WebSession:
    token: str
    customer_id: int
    customer_name: str
    area: str
    plan: str
    session_id: str
    thread_id: str
    pending_approval: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def public_customer(self) -> "CustomerPublic":
        return CustomerPublic(
            id=self.customer_id,
            name=self.customer_name,
            area=self.area,
            plan=self.plan,
        )


class SessionStore:
    """Process-local opaque-token sessions mapped to customer + thread ids."""

    def __init__(self) -> None:
        self._sessions: dict[str, WebSession] = {}

    def create(self, customer: Customer) -> WebSession:
        session_id = uuid.uuid4().hex
        token = secrets.token_urlsafe(32)
        session = WebSession(
            token=token,
            customer_id=customer.id,
            customer_name=customer.name,
            area=customer.area,
            plan=customer.plan,
            session_id=session_id,
            thread_id=make_thread_id("web", customer.id, session_id),
        )
        self._sessions[token] = session
        return session

    def get(self, token: str | None) -> WebSession | None:
        if not token:
            return None
        return self._sessions.get(token)

    def delete(self, token: str | None) -> None:
        if token:
            self._sessions.pop(token, None)

    def reset(self, token: str) -> WebSession | None:
        """Start a fresh conversation thread for the same verified customer."""

        current = self._sessions.get(token)
        if current is None:
            return None
        session_id = uuid.uuid4().hex
        fresh = WebSession(
            token=token,
            customer_id=current.customer_id,
            customer_name=current.customer_name,
            area=current.area,
            plan=current.plan,
            session_id=session_id,
            thread_id=make_thread_id("web", current.customer_id, session_id),
        )
        self._sessions[token] = fresh
        return fresh

    def set_pending(self, token: str, pending: bool) -> None:
        current = self._sessions.get(token)
        if current is not None:
            current.pending_approval = pending

    def clear_pending_for_thread(self, thread_id: str) -> None:
        """Allow a paused web conversation to continue after a staff decision."""

        for session in self._sessions.values():
            if session.thread_id == thread_id:
                session.pending_approval = False


class DbSessionStore:
    """PostgreSQL-backed opaque-token sessions shared across serverless instances."""

    def __init__(self, connection_factory: Any) -> None:
        self._connection_factory = connection_factory

    def create(self, customer: Customer) -> WebSession:
        session_id = uuid.uuid4().hex
        token = secrets.token_urlsafe(32)
        session = WebSession(
            token=token,
            customer_id=customer.id,
            customer_name=customer.name,
            area=customer.area,
            plan=customer.plan,
            session_id=session_id,
            thread_id=make_thread_id("web", customer.id, session_id),
        )
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO app_sessions
                        (token, customer_id, customer_name, area, plan,
                         session_id, thread_id, pending_approval)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, false)
                    """,
                    (
                        session.token,
                        session.customer_id,
                        session.customer_name,
                        session.area,
                        session.plan,
                        session.session_id,
                        session.thread_id,
                    ),
                )
            conn.commit()
        return session

    def get(self, token: str | None) -> WebSession | None:
        if not token:
            return None
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT token, customer_id, customer_name, area, plan,
                           session_id, thread_id, pending_approval
                    FROM app_sessions
                    WHERE token = %s
                    """,
                    (token,),
                )
                row = cur.fetchone()
        if not row:
            return None
        return WebSession(
            token=row["token"],
            customer_id=row["customer_id"],
            customer_name=row["customer_name"],
            area=row["area"],
            plan=row["plan"],
            session_id=row["session_id"],
            thread_id=row["thread_id"],
            pending_approval=bool(row["pending_approval"]),
        )

    def delete(self, token: str | None) -> None:
        if not token:
            return
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM app_sessions WHERE token = %s", (token,))
            conn.commit()

    def reset(self, token: str) -> WebSession | None:
        """Start a fresh conversation thread for the same verified customer."""

        current = self.get(token)
        if current is None:
            return None
        session_id = uuid.uuid4().hex
        thread_id = make_thread_id("web", current.customer_id, session_id)
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE app_sessions "
                    "SET session_id = %s, thread_id = %s, pending_approval = false "
                    "WHERE token = %s",
                    (session_id, thread_id, token),
                )
            conn.commit()
        return WebSession(
            token=token,
            customer_id=current.customer_id,
            customer_name=current.customer_name,
            area=current.area,
            plan=current.plan,
            session_id=session_id,
            thread_id=thread_id,
        )

    def set_pending(self, token: str, pending: bool) -> None:
        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE app_sessions SET pending_approval = %s WHERE token = %s",
                    (pending, token),
                )
            conn.commit()

    def clear_pending_for_thread(self, thread_id: str) -> None:
        """Allow a paused web conversation to continue after a staff decision."""

        with self._connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE app_sessions SET pending_approval = false "
                    "WHERE thread_id = %s",
                    (thread_id,),
                )
            conn.commit()


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


class DemoAccountPublic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str
    name: str | None = None
    note: str = ""


class DemoAccountsResponse(BaseModel):
    accounts: list[DemoAccountPublic] = Field(default_factory=list)


class CustomerRequestPublic(BaseModel):
    """Customer-safe view of one of the signed-in customer's own requests."""

    model_config = ConfigDict(extra="forbid")

    id: str
    tool_name: str
    ticket_id: int | None = None
    amount: int | None = None
    description: str = ""
    created_at: str
    status: str
    decided_by: str | None = None
    decided_at: str | None = None
    result_message: str | None = None
    in_current_session: bool = False


class CustomerRequestsResponse(BaseModel):
    requests: list[CustomerRequestPublic] = Field(default_factory=list)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str = Field(min_length=1, max_length=32)

    @field_validator("phone")
    @classmethod
    def _phone_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("phone must not be blank")
        return value.strip()


class CustomerPublic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    name: str
    area: str
    plan: str


class LoginResponse(BaseModel):
    authenticated: bool = True
    customer: CustomerPublic
    greeting: str


class SessionResponse(BaseModel):
    authenticated: bool = True
    customer: CustomerPublic


class ChatRequest(BaseModel):
    # Browsers may send only message text. Identity/thread fields are rejected,
    # never accepted from the client.
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)

    @field_validator("message")
    @classmethod
    def _message_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("message must not be blank")
        return stripped


class ChatNewResponse(BaseModel):
    ok: bool = True


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "sukoon-fiber-customer-care-system"
    version: str = __version__


class StaffLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_code: str = Field(min_length=1, max_length=200)

    @field_validator("access_code")
    @classmethod
    def _code_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("access_code must not be blank")
        return value.strip()


class StaffPublic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


class StaffLoginResponse(BaseModel):
    authenticated: bool = True
    staff: StaffPublic


class StaffApprovalPublic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    customer_name: str
    tool_name: str
    ticket_id: int | None = None
    amount: int | None = None
    description: str = ""
    created_at: str
    status: str
    decided_by: str | None = None
    decided_at: str | None = None
    result_message: str | None = None


class StaffApprovalsResponse(BaseModel):
    pending: list[StaffApprovalPublic]
    recent: list[StaffApprovalPublic] = []


class StaffDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )


def _set_staff_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=STAFF_COOKIE_NAME,
        value=token,
        max_age=STAFF_COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def create_app(
    *,
    repository: Any | None = None,
    model: BaseChatModel | None = None,
    checkpointer: Any | None = None,
    approver_name: str | None = None,
    timezone_name: str | None = None,
    model_call_run_limit: int | None = None,
    frontend_dist: Path | None = None,
    staff_access_code: str | None = None,
    staff_approver_name: str | None = None,
) -> FastAPI:
    """Create the FastAPI app.

    Production uses no injected arguments: settings load at startup, the
    async PostgreSQL checkpointer is opened once for the app lifetime, and the
    graph uses Gemini from ``MODEL``. Tests inject a fake model, fake
    repository, and ``InMemorySaver`` checkpointer (all three together).
    """

    injected = [repository is not None, model is not None, checkpointer is not None]
    if any(injected) and not all(injected):
        raise ValueError("repository, model, and checkpointer must be injected together")
    injected_mode = all(injected)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.approval_lock = asyncio.Lock()
        if injected_mode:
            app.state.sessions = SessionStore()
            app.state.staff_sessions = StaffSessionStore()
            app.state.approvals = ApprovalStore()
            app.state.repository = repository
            app.state.staff_access_code = (
                staff_access_code.strip() if staff_access_code and staff_access_code.strip() else None
            )
            app.state.staff_approver_name = (
                staff_approver_name or approver_name or "Demo Staff Approver"
            )
            app.state.graph = build_graph(
                repository,
                model,
                clock=None,
                timezone_name=timezone_name or "Asia/Karachi",
                approver_name=approver_name or "Demo Staff Approver",
                model_call_run_limit=model_call_run_limit or 6,
                checkpointer=checkpointer,
            )
            app.state.tracing = "injected"
            logger.info("api_ready mode=injected")
            yield
            logger.info("api_shutdown mode=injected")
            return

        try:
            settings = load_settings()
        except ConfigError:
            logger.error("api_startup_failed reason=invalid_configuration")
            raise
        tracing = configure_tracing(settings)
        database_url = settings.database_url.get_secret_value()
        app.state.staff_access_code = (
            settings.staff_access_code.get_secret_value()
            if settings.staff_access_code is not None
            else None
        )
        app.state.staff_approver_name = settings.staff_approver_name
        app.state.repository = SukoonRepository.from_url(database_url)
        # Serverless instances do not share process memory: keep sessions and
        # pending approvals in PostgreSQL so every instance sees the same state.
        connection_factory = functools.partial(db.connect, database_url)
        try:
            await asyncio.to_thread(ensure_web_state_schema, connection_factory)
        except Exception as exc:  # noqa: BLE001 - sanitized startup boundary
            logger.error(
                "api_startup_failed reason=web_state_schema error_type=%s",
                type(exc).__name__,
            )
            raise
        app.state.sessions = DbSessionStore(connection_factory)
        app.state.staff_sessions = DbStaffSessionStore(connection_factory)
        app.state.approvals = DbApprovalStore(connection_factory)
        async with open_async_checkpointer(database_url) as saver:
            app.state.graph = build_graph(
                app.state.repository,
                build_chat_model(settings),
                clock=None,
                timezone_name=settings.app_timezone,
                approver_name=settings.demo_approver_name,
                model_call_run_limit=settings.model_call_run_limit,
                checkpointer=saver,
            )
            app.state.tracing = tracing.value
            logger.info("api_ready tracing=%s model=%s", tracing.value, settings.model)
            try:
                yield
            finally:
                logger.info("api_shutdown")

    app = FastAPI(
        title="Sukoon Fiber Customer Care System API",
        version=__version__,
        description=(
            "One fault. One ticket per customer and category. No money without a human."
        ),
        lifespan=lifespan,
    )

    def _repository(request: Request) -> Any:
        return request.app.state.repository

    def require_session(request: Request) -> WebSession:
        token = request.cookies.get(COOKIE_NAME)
        session = request.app.state.sessions.get(token) if token else None
        if session is None:
            raise HTTPException(status_code=401, detail=AUTH_REQUIRED_MESSAGE)
        return session

    def require_staff(request: Request) -> StaffUser:
        token = request.cookies.get(STAFF_COOKIE_NAME)
        staff = request.app.state.staff_sessions.get(token) if token else None
        if staff is None:
            raise HTTPException(status_code=401, detail=STAFF_AUTH_REQUIRED_MESSAGE)
        return staff

    # -- health -------------------------------------------------------------

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse()

    @app.get("/api/demo/accounts", response_model=DemoAccountsResponse)
    def demo_accounts(request: Request) -> DemoAccountsResponse:
        """Demo login slots enriched with the current names from the database."""

        accounts: list[DemoAccountPublic] = []
        for phone, note in DEMO_ACCOUNT_SPECS:
            try:
                customer = authenticate_phone(_repository(request), phone)
            except Exception as exc:  # noqa: BLE001 - safe boundary
                logger.warning(
                    "demo_accounts_lookup_failed error_type=%s", type(exc).__name__
                )
                raise HTTPException(status_code=503, detail=SAFE_BUSY) from None
            accounts.append(
                DemoAccountPublic(
                    phone=phone,
                    name=customer.name if customer is not None else None,
                    note=note,
                )
            )
        return DemoAccountsResponse(accounts=accounts)

    # -- authentication -----------------------------------------------------

    @app.post("/api/auth/login", response_model=LoginResponse)
    def login(
        payload: LoginRequest,
        request: Request,
        response: Response,
    ) -> LoginResponse:
        try:
            customer = authenticate_phone(_repository(request), payload.phone)
        except Exception as exc:  # noqa: BLE001 - safe boundary
            logger.warning("login_lookup_failed error_type=%s", type(exc).__name__)
            raise HTTPException(status_code=503, detail=SAFE_BUSY) from None
        if customer is None:
            raise HTTPException(status_code=401, detail=UNKNOWN_PHONE_MESSAGE)
        # A fresh verified login replaces any previous browser session.
        request.app.state.sessions.delete(request.cookies.get(COOKIE_NAME))
        session = request.app.state.sessions.create(customer)
        _set_session_cookie(response, request, session.token)
        logger.info("login_ok customer_id=%s", customer.id)
        return LoginResponse(
            customer=session.public_customer(),
            greeting=greeting_for(customer),
        )

    @app.get("/api/auth/session", response_model=SessionResponse)
    def session_info(session: WebSession = Depends(require_session)) -> SessionResponse:
        return SessionResponse(customer=session.public_customer())

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict[str, bool]:
        token = request.cookies.get(COOKIE_NAME)
        request.app.state.sessions.delete(token)
        response.delete_cookie(key=COOKIE_NAME, path="/")
        return {"ok": True}

    # -- chat ---------------------------------------------------------------

    @app.post("/api/chat/new", response_model=ChatNewResponse)
    async def new_chat(
        request: Request,
        session: WebSession = Depends(require_session),
    ) -> ChatNewResponse:
        async with session.lock:
            fresh = request.app.state.sessions.reset(session.token)
            if fresh is None:
                raise HTTPException(status_code=401, detail=SESSION_ENDED_MESSAGE)
        return ChatNewResponse()

    @app.get("/api/chat/requests", response_model=CustomerRequestsResponse)
    def chat_requests(
        request: Request,
        session: WebSession = Depends(require_session),
    ) -> CustomerRequestsResponse:
        """Return only the signed-in customer's own credit requests and decisions."""

        store = request.app.state.approvals
        items = store.list_for_customer(session.customer_id)
        return CustomerRequestsResponse(
            requests=[
                CustomerRequestPublic(
                    id=item.id,
                    tool_name=item.tool_name,
                    ticket_id=item.args.get("ticket_id"),
                    amount=item.args.get("amount"),
                    description=item.description,
                    created_at=item.created_at,
                    status=item.status,
                    decided_by=item.decided_by,
                    decided_at=item.decided_at,
                    result_message=item.result_message,
                    in_current_session=item.thread_id == session.thread_id,
                )
                for item in items
            ]
        )

    @app.post("/api/chat")
    async def chat(
        payload: ChatRequest,
        request: Request,
        session: WebSession = Depends(require_session),
    ) -> StreamingResponse:
        graph = request.app.state.graph
        sessions = request.app.state.sessions

        async def event_stream() -> AsyncIterator[str]:
            async with session.lock:
                live = sessions.get(session.token)
                if live is None:
                    yield _sse({"type": "error", "message": SESSION_ENDED_MESSAGE, "code": "session_ended"})
                    yield _sse({"type": "done", "message": "", "pending_approval": False, "error": True})
                    return
                if live.pending_approval:
                    # Confirm against the shared approval store: a staff
                    # decision may have been recorded by another serverless
                    # instance, which cannot clear this process's cached flag.
                    approvals = request.app.state.approvals
                    if not approvals.has_pending_for_thread(live.thread_id):
                        live.pending_approval = False
                        sessions.set_pending(live.token, False)
                if live.pending_approval:
                    # The thread is paused at a human-approval interrupt. Web
                    # customers cannot approve credits; direct them to staff
                    # and do not invoke the paused graph with new input.
                    yield _sse({"type": "pending_approval", "message": PENDING_APPROVAL_MESSAGE})
                    yield _sse({"type": "done", "message": "", "pending_approval": True})
                    return
                context = DeskContext(customer_id=live.customer_id, channel="web")
                capture: dict[str, Any] = {}
                registered_pending = False

                def _register_pending() -> bool:
                    actions = request.app.state.approvals.register_from_interrupts(
                        thread_id=live.thread_id,
                        customer_id=live.customer_id,
                        customer_name=live.customer_name,
                        interrupts=capture.get("interrupts"),
                    )
                    if actions:
                        logger.info(
                            "credit_approval_pending approval_ids=%s",
                            ",".join(item.id for item in actions),
                        )
                        return True
                    return False

                async for event in stream_chat_turn(
                    graph,
                    payload.message,
                    thread_id=live.thread_id,
                    context=context,
                    interrupt_capture=capture,
                ):
                    if event.get("type") == "pending_approval":
                        live.pending_approval = True
                        sessions.set_pending(live.token, True)
                        # Register before the notice reaches the client so the
                        # request is visible to staff even if the stream is cut
                        # off right after this event.
                        try:
                            registered_pending = _register_pending()
                        except Exception as exc:  # noqa: BLE001 - safe boundary
                            logger.warning(
                                "credit_approval_register_failed error_type=%s",
                                type(exc).__name__,
                            )
                    elif (
                        event.get("type") == "done"
                        and live.pending_approval
                        and not registered_pending
                    ):
                        try:
                            registered_pending = _register_pending()
                        except Exception as exc:  # noqa: BLE001 - safe boundary
                            logger.warning(
                                "credit_approval_register_failed error_type=%s",
                                type(exc).__name__,
                            )
                    yield _sse(event)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "X-Accel-Buffering": "no",
            },
        )

    # -- staff approval console (separate authentication, Stretch A) --------

    @app.post("/api/staff/login", response_model=StaffLoginResponse)
    def staff_login(
        payload: StaffLoginRequest,
        request: Request,
        response: Response,
    ) -> StaffLoginResponse:
        configured = request.app.state.staff_access_code
        if not configured:
            raise HTTPException(status_code=503, detail=STAFF_NOT_CONFIGURED_MESSAGE)
        if not verify_staff_code(payload.access_code, configured):
            logger.warning("staff_login_failed")
            raise HTTPException(status_code=401, detail=STAFF_INVALID_CODE_MESSAGE)
        request.app.state.staff_sessions.delete(request.cookies.get(STAFF_COOKIE_NAME))
        staff = request.app.state.staff_sessions.login(request.app.state.staff_approver_name)
        _set_staff_cookie(response, request, staff.token)
        logger.info("staff_login_ok")
        return StaffLoginResponse(staff=StaffPublic(name=staff.name))

    @app.get("/api/staff/session", response_model=StaffLoginResponse)
    def staff_session_info(staff: StaffUser = Depends(require_staff)) -> StaffLoginResponse:
        return StaffLoginResponse(staff=StaffPublic(name=staff.name))

    @app.post("/api/staff/logout")
    def staff_logout(request: Request, response: Response) -> dict[str, bool]:
        request.app.state.staff_sessions.delete(request.cookies.get(STAFF_COOKIE_NAME))
        response.delete_cookie(key=STAFF_COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/api/staff/approvals", response_model=StaffApprovalsResponse)
    def staff_approvals(
        request: Request,
        staff: StaffUser = Depends(require_staff),
    ) -> StaffApprovalsResponse:
        store = request.app.state.approvals
        return StaffApprovalsResponse(
            pending=[StaffApprovalPublic(**item.public()) for item in store.list_pending()],
            recent=[StaffApprovalPublic(**item.public()) for item in store.list_recent()],
        )

    @app.post(
        "/api/staff/approvals/{approval_id}/decision",
        response_model=StaffApprovalPublic,
    )
    async def staff_decide_approval(
        approval_id: str,
        payload: StaffDecisionRequest,
        request: Request,
        staff: StaffUser = Depends(require_staff),
    ) -> StaffApprovalPublic:
        store = request.app.state.approvals
        async with request.app.state.approval_lock:
            item = store.get(approval_id)
            if item is None:
                raise HTTPException(status_code=404, detail="Approval request not found.")
            if item.status != "pending":
                raise HTTPException(status_code=409, detail=STAFF_ALREADY_DECIDED_MESSAGE)
            graph = request.app.state.graph
            if payload.decision == "approve":
                decisions = [{"type": "approve"}]
            else:
                decisions = [
                    {
                        "type": "reject",
                        "message": "Staff declined this request; needs further review.",
                    }
                ]
            # The approver identity is the authenticated staff member from the
            # separate staff session, never model output or customer input.
            context = DeskContext(
                customer_id=item.customer_id,
                channel="staff",
                approver_name=staff.name,
            )
            result_message: str | None = None
            try:
                result = await graph.ainvoke(
                    Command(resume={"decisions": decisions}),
                    config={"configurable": {"thread_id": item.thread_id}},
                    context=context,
                )
                result_message = final_ai_text(result or {}) or ""
                still_pending = bool((result or {}).get("__interrupt__"))
            except Exception as exc:  # noqa: BLE001 - safe boundary
                logger.warning("staff_resume_failed error_type=%s", type(exc).__name__)
                store.update_decision(
                    approval_id,
                    status="error",
                    decided_by=staff.name,
                    decided_at=datetime.now(timezone.utc).isoformat(),
                    result_message=SAFE_BUSY,
                )
                raise HTTPException(status_code=503, detail=SAFE_BUSY) from None
            decided_at = datetime.now(timezone.utc).isoformat()
            if still_pending:
                # A new tool request appeared after resuming. Record this
                # staff decision on the current item, then register any new
                # interrupt as a separate pending approval for the same thread.
                store.update_decision(
                    approval_id,
                    status="approved" if payload.decision == "approve" else "rejected",
                    decided_by=staff.name,
                    decided_at=decided_at,
                    result_message=result_message,
                )
                store.register_from_interrupts(
                    thread_id=item.thread_id,
                    customer_id=item.customer_id,
                    customer_name=item.customer_name,
                    interrupts=(result or {}).get("__interrupt__"),
                )
                # A new pending approval exists, so the customer keeps waiting.
            else:
                store.update_decision(
                    approval_id,
                    status="approved" if payload.decision == "approve" else "rejected",
                    decided_by=staff.name,
                    decided_at=decided_at,
                    result_message=result_message,
                )
                request.app.state.sessions.clear_pending_for_thread(item.thread_id)
            updated = store.get(approval_id) or item
            logger.info("staff_decision recorded status=%s", updated.status)
            return StaffApprovalPublic(**updated.public())

    @app.exception_handler(ConfigError)
    async def _config_error_handler(request: Request, exc: ConfigError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "The service is not configured."})

    # -- optional built React frontend ---------------------------------------

    dist = frontend_dist if frontend_dist is not None else FRONTEND_DIST
    assets_dir = dist / "assets"
    index_file = dist / "index.html"
    if dist.is_dir() and index_file.is_file() and assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(index_file)

        @app.get("/{asset_path:path}", include_in_schema=False)
        def serve_asset(asset_path: str) -> FileResponse:
            if asset_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            candidate = (dist / asset_path).resolve()
            try:
                candidate.relative_to(dist.resolve())
            except ValueError:
                raise HTTPException(status_code=404, detail="Not Found") from None
            if candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index_file)
    else:

        @app.get("/", include_in_schema=False)
        def root_hint() -> dict[str, Any]:
            return {
                "service": "Sukoon Fiber Customer Care System API",
                "frontend": "not built yet; run `npm run build` inside frontend/",
                "health": "/api/health",
                "docs": "/docs",
            }

    return app


app = create_app()
