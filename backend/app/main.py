from backend.app.core.runtime_profile import apply_cpu_thread_limits

apply_cpu_thread_limits()

import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.app.api.router import api_router
from backend.app.core.config import ensure_data_directories, get_settings, settings
from backend.app.core.errors import (
    AppException,
    ErrorCode,
    app_exception_handler,
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from backend.app.core.logging import setup_logging
from backend.app.db.bootstrap import bootstrap_default_user
from backend.app.db.session import SessionLocal

# Setup structured logging
setup_logging(settings.LOG_LEVEL)
logger = logging.getLogger("researchmind.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager:
    - Runs on server startup and shutdown.
    - Ensures storage directories exist.
    - Idempotently bootstraps the default local user.
    """
    effective_settings = getattr(app.state, "settings", None) or settings
    ensure_data_directories(effective_settings.DATA_DIR)

    logger.info(
        f"Starting {effective_settings.PROJECT_NAME} v{effective_settings.VERSION} [{effective_settings.APP_ENV}]"
    )
    logger.info(f"Storage directory: {effective_settings.DATA_DIR.resolve()}")
    logger.info(f"Database URL: {effective_settings.DATABASE_URL}")

    # Bootstrap local default user
    session_factory = getattr(app.state, "session_factory", None) or SessionLocal
    try:
        with session_factory() as db:
            user = bootstrap_default_user(db)
            logger.info(f"Active local user ready: {user.email}")
            app.state.bootstrap_error = None
    except Exception as exc:
        app.state.bootstrap_error = str(exc)
        logger.error(f"Error during local user bootstrap: {exc}")

    # Reconcile quarantine storage surviving restarts
    try:
        trash_dir = effective_settings.DATA_DIR / "pdfs" / ".trash"
        with session_factory() as db:
            from backend.app.services.quarantine_service import reconcile_quarantine

            stats = reconcile_quarantine(trash_dir, db)
            if any(stats.values()):
                logger.info(f"Quarantine ledger reconciled on startup: {stats}")
    except Exception as exc:
        logger.warning(f"Error during quarantine startup reconciliation: {exc}")

    yield

    logger.info(f"Shutting down {effective_settings.PROJECT_NAME}")


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Evidence-first universal research document analyzer API",
    openapi_url="/openapi.json",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)


# 1. Request ID and Timing Middleware
@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    # Retrieve or generate standard request ID
    request_id = request.headers.get("X-Request-ID")
    if not request_id:
        request_id = f"req_{uuid.uuid4().hex[:10]}"
    request.state.request_id = request_id

    start_time = time.perf_counter()
    logger.info(
        f"Incoming request: {request.method} {request.url.path}",
        extra={"request_id": request_id},
    )

    response: Response = await call_next(request)

    duration_ms = (time.perf_counter() - start_time) * 1000.0
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = f"{duration_ms:.2f}"

    logger.info(
        f"Completed {request.method} {request.url.path} with status {response.status_code} in {duration_ms:.2f}ms",
        extra={"request_id": request_id},
    )
    return response


# 2. Request Body Size Limiting Middleware (Early Rejection before Spooling)
class RequestSizeLimitMiddleware:
    def __init__(self, app_asgi, max_bytes: int):
        self.app = app_asgi
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Extract or generate standard request ID early
        request_id = None
        for k, v in scope.get("headers", []):
            if k.lower() == b"x-request-id":
                try:
                    request_id = v.decode("latin-1")
                except Exception:
                    pass
                break
        if not request_id:
            request_id = f"req_{uuid.uuid4().hex[:10]}"

        if "state" not in scope:
            scope["state"] = {}
        scope["state"]["request_id"] = request_id

        # Check effective limit from app.state if available, else get_settings(), else self.max_bytes
        app_instance = scope.get("app")
        effective_settings = getattr(getattr(app_instance, "state", None), "settings", None)
        if effective_settings is not None:
            max_limit = effective_settings.MAX_REQUEST_BODY_BYTES
        else:
            try:
                max_limit = get_settings().MAX_REQUEST_BODY_BYTES
            except Exception:
                max_limit = self.max_bytes

        # Fast path: check Content-Length header
        content_length = None
        for k, v in scope.get("headers", []):
            if k.lower() == b"content-length":
                try:
                    content_length = int(v.decode("latin-1"))
                except ValueError:
                    pass
                break

        if content_length is not None and content_length > max_limit:
            response = JSONResponse(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                headers={"X-Request-ID": request_id},
                content={
                    "error": {
                        "code": ErrorCode.FILE_TOO_LARGE.value,
                        "message": f"Request body exceeds maximum allowed size of {max_limit // (1024 * 1024)} MB.",
                        "details": {"max_bytes": max_limit, "content_length": content_length},
                        "request_id": request_id,
                    }
                },
            )
            await response(scope, receive, send)
            return

        # Streaming check for chunked / unstated Content-Length
        bytes_received = 0
        limit_exceeded = False
        limit_exc: AppException | None = None

        async def limited_receive():
            nonlocal bytes_received, limit_exceeded, limit_exc
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                bytes_received += len(body)
                if bytes_received > max_limit:
                    limit_exceeded = True
                    limit_exc = AppException(
                        code=ErrorCode.FILE_TOO_LARGE,
                        message=f"Streamed request body exceeds maximum allowed size of {max_limit // (1024 * 1024)} MB.",
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        details={"max_bytes": max_limit, "received_bytes": bytes_received},
                    )
                    raise limit_exc
            return message

        async def intercepting_send(message):
            if limit_exceeded:
                # Do not forward downstream error (e.g. 400 from form parser)
                return
            await send(message)

        try:
            await self.app(scope, limited_receive, intercepting_send)
        except AppException as exc:
            if exc.status_code == status.HTTP_413_REQUEST_ENTITY_TOO_LARGE:
                limit_exceeded = True
                limit_exc = exc
            else:
                raise
        except Exception:
            if not limit_exceeded:
                raise

        if limit_exceeded and limit_exc:
            response = JSONResponse(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                headers={"X-Request-ID": request_id},
                content={
                    "error": {
                        "code": limit_exc.code.value if hasattr(limit_exc.code, "value") else str(limit_exc.code),
                        "message": limit_exc.message,
                        "details": limit_exc.details,
                        "request_id": request_id,
                    }
                },
            )
            await response(scope, receive, send)


app.add_middleware(RequestSizeLimitMiddleware, max_bytes=settings.MAX_REQUEST_BODY_BYTES)

# 3. CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-Process-Time-Ms"],
)

# 3. Centralized Exception Handlers (API_SPEC.md envelope format)
app.add_exception_handler(AppException, app_exception_handler)
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)

# 4. API Routes
app.include_router(api_router, prefix=settings.API_V1_STR)


# Direct root health endpoint convenience alias
@app.get("/health", include_in_schema=False)
def root_health():
    return {"status": "ok"}
