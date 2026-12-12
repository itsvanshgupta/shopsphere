# Run: python -m uvicorn main:app --reload --port 8004

"""FastAPI entry point for the ShopSphere Payment Service."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
import logging
import os
from pathlib import Path
import random
import time
import uuid

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, status, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import case, func, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from consumer import SqsConsumer
from database import Base, SessionLocal, engine, get_db
from logging_config import setup_logging
from metrics import (
    configure_metrics,
    record_business_metric,
    start_metrics_flusher,
    stop_metrics_flusher,
)
from models import Payment
from request_context import RequestContextMiddleware
from schemas import PaymentResponse, PaymentStatsResponse
from security import get_current_user_id
from sqs_publisher import publish_event

# Load root .env when running locally; inside Docker, env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

SQS_ORDER_CREATED_URL = os.getenv("SQS_ORDER_CREATED_URL", "")
SQS_PAYMENT_RESULT_URL = os.getenv("SQS_PAYMENT_RESULT_URL", "")
PAYMENT_MAX_AMOUNT = os.getenv("PAYMENT_MAX_AMOUNT", "1000")
# Chaos testing switch: simulate random payment gateway failures when > 0.
# Must stay 0 in normal use.
PAYMENT_FLAKY_RATE = os.getenv("PAYMENT_FLAKY_RATE", "0")

setup_logging("payment-service")
configure_metrics("payment-service")
logger = logging.getLogger("payment-service")


class TransientPaymentError(Exception):
    """Simulated temporary payment gateway failure used for chaos/DLQ testing."""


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


def _parse_occurred_at(raw_value: str | None) -> datetime:
    """Parse an ISO timestamp string into naive UTC datetime."""
    if not raw_value:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    dt = datetime.fromisoformat(raw_value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _publish_payment_result(payment: Payment, trace_id: str) -> None:
    """Publish payment.completed or payment.failed to SQS_PAYMENT_RESULT_URL."""
    result_event_type = (
        "payment.completed" if payment.status == "SUCCESS" else "payment.failed"
    )
    publish_event(
        os.getenv("SQS_PAYMENT_RESULT_URL", SQS_PAYMENT_RESULT_URL),
        result_event_type,
        {
            "order_id": payment.order_id,
            "payment_id": payment.id,
            "amount": str(payment.amount),
            "status": payment.status,
            "reason": payment.reason,
        },
        trace_id,
    )


def handle_order_created(event: dict) -> None:
    """Process an order.created event, save payment idempotently, and publish result."""
    if event.get("event_type") != "order.created":
        logger.info("Ignoring unrelated event_type=%s", event.get("event_type"))
        return

    payload = event.get("payload", {})
    trace_id = event.get("trace_id") or str(uuid.uuid4())
    order_id = int(payload["order_id"])
    amount = Decimal(str(payload["total_amount"]))
    event_occurred_at = _parse_occurred_at(event.get("occurred_at"))

    # Chaos testing switch: must stay 0 in normal use.
    flaky_rate = float(os.getenv("PAYMENT_FLAKY_RATE", PAYMENT_FLAKY_RATE))
    if flaky_rate > 0 and random.random() < flaky_rate:
        logger.error(
            "SIMULATED FAILURE: simulated gateway timeout for order_id=%s "
            "(trace_id=%s, flaky_rate=%s)",
            order_id,
            trace_id,
            flaky_rate,
        )
        raise TransientPaymentError("simulated gateway timeout")

    db = SessionLocal()
    try:
        # Idempotency check: if we already processed this order_id, never charge twice.
        # Re-publish the stored result so a crash between saving and publishing self-heals.
        existing = db.query(Payment).filter(Payment.order_id == order_id).first()
        if existing:
            logger.info(
                "Payment already exists for order_id=%s; re-publishing result (trace_id=%s)",
                order_id,
                trace_id,
            )
            _publish_payment_result(existing, trace_id)
            return

        # Fake payment gateway: in production, a real gateway like Razorpay or Stripe would go here.
        max_amount = Decimal(os.getenv("PAYMENT_MAX_AMOUNT", PAYMENT_MAX_AMOUNT))
        if amount > max_amount:
            payment_status = "FAILED"
            reason = "Amount exceeds limit"
        else:
            payment_status = "SUCCESS"
            reason = None

        payment = Payment(
            order_id=order_id,
            amount=amount,
            status=payment_status,
            reason=reason,
            provider_ref=str(uuid.uuid4()),
            event_occurred_at=event_occurred_at,
        )
        db.add(payment)
        db.commit()
        db.refresh(payment)

        _publish_payment_result(payment, trace_id)
        record_business_metric(
            "PaymentsSucceeded" if payment.status == "SUCCESS" else "PaymentsFailed"
        )
        logger.info(
            "Processed payment_id=%s for order_id=%s status=%s (trace_id=%s)",
            payment.id,
            order_id,
            payment.status,
            trace_id,
        )
    finally:
        db.close()


order_consumer = SqsConsumer(
    queue_url=os.getenv("SQS_ORDER_CREATED_URL", SQS_ORDER_CREATED_URL),
    handler=handle_order_created,
    name="payment-order-created",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run startup checks, create tables, and manage the SQS consumer lifecycle."""
    if os.getenv("TESTING") != "1":
        wait_for_database(max_retries=5, delay_seconds=3)
    Base.metadata.create_all(bind=engine)
    if os.getenv("TESTING") != "1":
        order_consumer.start()
        start_metrics_flusher()
    try:
        yield
    finally:
        if os.getenv("TESTING") != "1":
            order_consumer.stop()
            stop_metrics_flusher()


app = FastAPI(title="ShopSphere Payment Service", lifespan=lifespan)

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
    """Health check endpoint showing service, SQS consumer, and flaky switch status."""
    return {
        "service": "payment-service",
        "status": "ok",
        "consumer_running": order_consumer.running,
        "processed_count": order_consumer.processed_count,
        "failed_count": order_consumer.failed_count,
        "flaky_rate": float(os.getenv("PAYMENT_FLAKY_RATE", PAYMENT_FLAKY_RATE)),
    }


# Important: /payments/stats must be defined BEFORE /payments/by-order/{order_id}
# (kept in clean order so static paths always match first).
@app.get("/payments/stats", response_model=PaymentStatsResponse)
def get_payment_stats(db: Session = Depends(get_db)):
    """Return total payments, success/failure counts, revenue, and average processing time."""
    total = db.query(func.count(Payment.id)).scalar() or 0
    success_count = (
        db.query(func.sum(case((Payment.status == "SUCCESS", 1), else_=0))).scalar() or 0
    )
    failed_count = (
        db.query(func.sum(case((Payment.status == "FAILED", 1), else_=0))).scalar() or 0
    )
    total_amount_success = (
        db.query(
            func.coalesce(
                func.sum(case((Payment.status == "SUCCESS", Payment.amount), else_=0)),
                0,
            )
        ).scalar()
        or 0
    )

    if engine.dialect.name == "sqlite":
        timestamps = db.query(Payment.event_occurred_at, Payment.created_at).all()
        avg_processing_seconds = (
            round(
                sum((created - occurred).total_seconds() for occurred, created in timestamps)
                / len(timestamps),
                3,
            )
            if timestamps
            else 0.0
        )
    else:
        avg_micros = db.query(
            func.avg(
                func.timestampdiff(
                    text("MICROSECOND"),
                    Payment.event_occurred_at,
                    Payment.created_at,
                )
            )
        ).scalar()
        avg_processing_seconds = (
            round(float(avg_micros) / 1_000_000.0, 3)
            if avg_micros is not None
            else 0.0
        )

    return PaymentStatsResponse(
        total=int(total),
        success_count=int(success_count),
        failed_count=int(failed_count),
        total_amount_success=float(total_amount_success),
        avg_processing_seconds=avg_processing_seconds,
    )


@app.get("/payments/by-order/{order_id}", response_model=PaymentResponse)
def get_payment_by_order(
    order_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Fetch the payment record for a given order ID (requires JWT)."""
    payment = db.query(Payment).filter(Payment.order_id == order_id).first()
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment not found for this order",
        )
    return payment
