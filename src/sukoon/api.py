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
import json
import logging
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import __version__
from .auth import UNKNOWN_PHONE_MESSAGE, authenticate_phone, greeting_for, make_thread_id
from .chat import PENDING_APPROVAL_MESSAGE, stream_chat_turn
from .checkpointer import open_async_checkpointer
from .config import (
    ConfigError,
    build_chat_model,
    configure_tracing,
    load_settings,
)
from .graph import build_graph
from .guardrails import SAFE_BUSY
from .models import Customer, DeskContext
from .repository import SukoonRepository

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
COOKIE_MAX_AGE_SECONDS = 60 * 60 *12
MAX_MESSAGE_LENGTH = 4000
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


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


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
        app.state.sessions = SessionStore()
        if injected_mode:
            app.state.repository = repository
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
        app.state.repository = SukoonRepository.from_url(database_url)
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

    # -- health -------------------------------------------------------------

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse()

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

    @app.post("/api/chat")
    async def chat(
        payload: ChatRequest,
        request: Request,
        session: WebSession = Depends(require_session),
    ) -> StreamingResponse:
        graph = request.app.state.graph
        sessions: SessionStore = request.app.state.sessions

        async def event_stream() -> AsyncIterator[str]:
            async with session.lock:
                live = sessions.get(session.token)
                if live is None:
                    yield _sse({"type": "error", "message": SESSION_ENDED_MESSAGE, "code": "session_ended"})
                    yield _sse({"type": "done", "message": "", "pending_approval": False, "error": True})
                    return
                if live.pending_approval:
                    # The thread is paused at a human-approval interrupt. Web
                    # customers cannot approve credits; direct them to staff
                    # and do not invoke the paused graph with new input.
                    yield _sse({"type": "pending_approval", "message": PENDING_APPROVAL_MESSAGE})
                    yield _sse({"type": "done", "message": "", "pending_approval": True})
                    return
                context = DeskContext(customer_id=live.customer_id, channel="web")
                async for event in stream_chat_turn(
                    graph,
                    payload.message,
                    thread_id=live.thread_id,
                    context=context,
                ):
                    if event.get("type") == "pending_approval":
                        live.pending_approval = True
                    yield _sse(event)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "X-Accel-Buffering": "no",
            },
        )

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
