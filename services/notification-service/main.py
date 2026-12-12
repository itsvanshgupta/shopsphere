# Run: python -m uvicorn main:app --reload --port 8005

"""FastAPI entry point for the ShopSphere Notification Service."""

from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
import time

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
from sqlalchemy import func, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from consumer import SqsConsumer
from database import Base, SessionLocal, engine, get_db
from logging_config import setup_logging
from metrics import configure_metrics, start_metrics_flusher, stop_metrics_flusher
from models import Notification
from request_context import RequestContextMiddleware
from resilience import (
    CircuitBreaker,
    CircuitOpenError,
    UpstreamServiceError,
    retry_with_backoff,
)
from schemas import NotificationResponse, NotificationStatsResponse
from security import get_current_user_id

# Load root .env when running locally; inside Docker, env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

SQS_NOTIFICATIONS_URL = os.getenv("SQS_NOTIFICATIONS_URL", "")
USER_SERVICE_URL = os.getenv("USER_SERVICE_URL", "http://localhost:8001").rstrip("/")
INTERNAL_API_KEY = os.getenv("INTERNAL_API_KEY", "")

setup_logging("notification-service")
configure_metrics("notification-service")
logger = logging.getLogger("notification-service")

# Circuit breaker protecting internal calls to User Service.
user_circuit = CircuitBreaker(name="user-service")


# MySQL errnos 1044/1045 (access denied) and 1049 (unknown DB) are fatal config errors;
# retrying will not fix missing grants, so log clearly and stop instead of looping.
FATAL_MYSQL_ERRNOS = {1044, 1045, 1049}


def wait_for_database(max_retries: int = 5, delay_seconds: int = 3) -> None:
    """Try connecting to MySQL up to max_retries times before failing."""
    for attempt in range(1, max_retries + 1):
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except SQLAlchemyError as exc:
            orig = getattr(exc, "orig", None)
            errno = orig.args[0] if getattr(orig, "args", None) else None
            if errno in FATAL_MYSQL_ERRNOS:
                logger.error(
                    "Database permission or missing database error (errno=%s): %s. "
                    "Verify DB credentials/grants and run infra/mysql/ensure_databases.sql.",
                    errno,
                    exc,
                )
                raise RuntimeError(
                    f"Database permission/configuration error (errno={errno})"
                ) from exc
            if attempt == max_retries:
                logger.error(
                    "Could not connect to MySQL after %s attempts: %s",
                    max_retries,
                    exc,
                )
                raise RuntimeError(
                    f"Could not connect to MySQL after {max_retries} attempts"
                ) from exc
            logger.warning(
                "MySQL not ready (attempt %s/%s): %s. Retrying in %ss...",
                attempt,
                max_retries,
                exc,
                delay_seconds,
            )
            time.sleep(delay_seconds)


def _lookup_user_contact(user_id: int | None) -> tuple[str, str]:
    """Fetch customer name and email from User Service with circuit breaker + 1 retry."""
    if user_id is None:
        return "Customer", "unknown"

    base_url = os.getenv("USER_SERVICE_URL", USER_SERVICE_URL).rstrip("/")
    internal_key = os.getenv("INTERNAL_API_KEY", INTERNAL_API_KEY)
    url = f"{base_url}/internal/users/{user_id}"

    def _fetch() -> tuple[str, str]:
        response = httpx.get(
            url,
            headers={"X-Internal-Key": internal_key},
            timeout=3.0,
        )
        if response.status_code == 200:
            data = response.json()
            name = data.get("full_name") or "Customer"
            email = data.get("email") or "unknown"
            return name, email
        if response.status_code >= 500:
            raise UpstreamServiceError(
                response.status_code, "User Service returned 5xx"
            )
        logger.warning(
            "User Service returned %s for user_id=%s; using fallback contact",
            response.status_code,
            user_id,
        )
        return "Customer", "unknown"

    try:
        # attempts=2 means 1 initial try + 1 retry.
        return user_circuit.call(
            lambda: retry_with_backoff(
                _fetch,
                attempts=2,
                retry_on=(httpx.RequestError, UpstreamServiceError),
            )
        )
    except (CircuitOpenError, httpx.RequestError, UpstreamServiceError) as exc:
        logger.warning(
            "Fallback contact used for user_id=%s (%s)",
            user_id,
            exc,
        )
        return "Customer", "unknown"


def handle_notification_event(event: dict) -> None:
    """Process order.confirmed and order.cancelled events from SQS_NOTIFICATIONS_URL."""
    event_id = str(event.get("event_id") or "")
    event_type = event.get("event_type", "")
    trace_id = str(event.get("trace_id") or "")
    payload = event.get("payload", {})

    if event_type not in ("order.confirmed", "order.cancelled"):
        logger.info("Ignoring unsupported notification event_type=%s", event_type)
        return

    order_id = int(payload["order_id"])
    raw_user_id = payload.get("user_id")
    user_id = int(raw_user_id) if raw_user_id is not None else None

    db = SessionLocal()
    try:
        # Idempotency check: skip if this event_id was already recorded.
        if event_id:
            existing = (
                db.query(Notification)
                .filter(Notification.event_id == event_id)
                .first()
            )
            if existing:
                logger.info("Skipping duplicate notification event_id=%s", event_id)
                return

        customer_name, recipient = _lookup_user_contact(user_id)

        if event_type == "order.confirmed":
            total_amount = payload.get("total_amount", "0.00")
            subject = f"Order #{order_id} Confirmed"
            body_text = (
                f"Hi {customer_name}, Your order #{order_id} is confirmed, "
                f"total {total_amount}."
            )
        else:
            reason = payload.get("reason") or "Payment failed"
            subject = f"Order #{order_id} Cancelled"
            body_text = (
                f"Hi {customer_name}, Your order #{order_id} was cancelled: {reason}."
            )

        # Simulated email send: in production, AWS SES or SMTP would replace this log.
        logger.info(
            "Simulated email to=%s | subject='%s' | body='%s' | trace_id=%s",
            recipient,
            subject,
            body_text,
            trace_id,
        )

        record = Notification(
            event_id=event_id,
            order_id=order_id,
            user_id=user_id,
            channel="email",
            recipient=recipient,
            subject=subject,
            body=body_text,
            status="SENT",
            trace_id=trace_id,
        )
        db.add(record)
        db.commit()
    finally:
        db.close()


notification_consumer = SqsConsumer(
    queue_url=os.getenv("SQS_NOTIFICATIONS_URL", SQS_NOTIFICATIONS_URL),
    handler=handle_notification_event,
    name="notification-events",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run startup checks, create tables, and manage the SQS consumer lifecycle."""
    if os.getenv("TESTING") != "1":
        wait_for_database(max_retries=5, delay_seconds=3)
    Base.metadata.create_all(bind=engine)
    if os.getenv("TESTING") != "1":
        notification_consumer.start()
        start_metrics_flusher()
    try:
        yield
    finally:
        if os.getenv("TESTING") != "1":
            notification_consumer.stop()
            stop_metrics_flusher()


app = FastAPI(title="ShopSphere Notification Service", lifespan=lifespan)

# The web UI is served by the gateway (same origin), so only explicitly listed
# origins get CORS access. Tokens travel in the Authorization header, not cookies.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "http://localhost:8080").split(",")
        if origin.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)
app.add_middleware(RequestContextMiddleware)


@app.exception_handler(OperationalError)
def database_unavailable_handler(request: Request, exc: OperationalError) -> JSONResponse:
    """A database outage is temporary: tell the caller to retry instead of a bare 500."""
    logger.error("Database unavailable: %s", exc.orig)
    return JSONResponse(
        status_code=503,
        content={"detail": "Database unavailable, please try again"},
        headers={"Retry-After": "5"},
    )


@app.get("/health")
def health():
    """Health check endpoint showing service, SQS consumer, and circuit breaker status."""
    return {
        "service": "notification-service",
        "status": "ok",
        "consumer_running": notification_consumer.running,
        "processed_count": notification_consumer.processed_count,
        "failed_count": notification_consumer.failed_count,
        "user_circuit": {
            "state": user_circuit.state,
            "seconds_until_retry": user_circuit.seconds_until_retry,
        },
    }


@app.get("/notifications", response_model=list[NotificationResponse])
def list_notifications(
    order_id: int | None = None,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """List up to 50 latest notifications (optionally filtered by order_id), newest first."""
    query = db.query(Notification)
    if order_id is not None:
        query = query.filter(Notification.order_id == order_id)

    return (
        query.order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(50)
        .all()
    )


@app.get("/notifications/stats", response_model=NotificationStatsResponse)
def get_notification_stats(db: Session = Depends(get_db)):
    """Return total notifications and counts grouped by subject type."""
    total = db.query(func.count(Notification.id)).scalar() or 0
    rows = db.query(Notification.subject).all()

    counts_by_subject_type: dict[str, int] = {}
    for (subject,) in rows:
        if "Confirmed" in subject:
            subject_type = "Order Confirmed"
        elif "Cancelled" in subject:
            subject_type = "Order Cancelled"
        else:
            subject_type = subject
        counts_by_subject_type[subject_type] = (
            counts_by_subject_type.get(subject_type, 0) + 1
        )

    return NotificationStatsResponse(
        total=int(total),
        counts_by_subject_type=counts_by_subject_type,
    )
