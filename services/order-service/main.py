# Run: python -m uvicorn main:app --reload --port 8003

"""FastAPI entry point for the ShopSphere Order Service."""

from contextlib import asynccontextmanager
from decimal import Decimal
import logging
import os
from pathlib import Path
import time
import uuid

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from consumer import SqsConsumer
from database import Base, SessionLocal, engine, get_db
from logging_config import get_trace_id, setup_logging
from metrics import (
    configure_metrics,
    record_business_metric,
    start_metrics_flusher,
    stop_metrics_flusher,
)
from models import Order, OrderItem
from request_context import RequestContextMiddleware
from product_client import (
    ProductServiceUnavailableError,
    change_stock,
    get_product,
    product_circuit,
)
from schemas import (
    MonthlyOrderStat,
    OrderCreate,
    OrderListResponse,
    OrderResponse,
    OrderStatsResponse,
)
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
SQS_NOTIFICATIONS_URL = os.getenv("SQS_NOTIFICATIONS_URL", "")

setup_logging("order-service")
configure_metrics("order-service")
logger = logging.getLogger("order-service")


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


def handle_payment_result(event: dict) -> None:
    """Handle payment.completed / payment.failed events from Payment Service."""
    event_type = event.get("event_type", "")
    payload = event.get("payload", {})
    trace_id = event.get("trace_id") or str(uuid.uuid4())
    order_id = int(payload["order_id"])

    db = SessionLocal()
    try:
        order = (
            db.query(Order)
            .options(selectinload(Order.items))
            .filter(Order.id == order_id)
            .first()
        )
        if not order:
            # Missing order should not retry forever in SQS.
            logger.warning(
                "Received %s for unknown order_id=%s (trace_id=%s)",
                event_type,
                order_id,
                trace_id,
            )
            return

        # Idempotency check: skip if the order was already finalized earlier.
        if order.status in ("PAID", "CANCELLED"):
            logger.info(
                "Order %s already has status=%s; skipping %s (trace_id=%s)",
                order.id,
                order.status,
                event_type,
                trace_id,
            )
            return

        if event_type == "payment.completed" and order.status == "PENDING":
            order.status = "PAID"
            db.commit()

            publish_event(
                os.getenv("SQS_NOTIFICATIONS_URL", SQS_NOTIFICATIONS_URL),
                "order.confirmed",
                {
                    "order_id": order.id,
                    "user_id": order.user_id,
                    "total_amount": str(order.total_amount),
                },
                trace_id,
            )
        elif event_type == "payment.failed" and order.status == "PENDING":
            # Restore stock BEFORE marking CANCELLED so if Product Service is down,
            # SQS retries and does not lose the stock restoration step.
            for item in order.items:
                change_stock(item.product_id, item.quantity)

            order.status = "CANCELLED"
            db.commit()

            publish_event(
                os.getenv("SQS_NOTIFICATIONS_URL", SQS_NOTIFICATIONS_URL),
                "order.cancelled",
                {
                    "order_id": order.id,
                    "user_id": order.user_id,
                    "total_amount": str(order.total_amount),
                    "reason": payload.get("reason") or "Payment failed",
                },
                trace_id,
            )
    finally:
        db.close()


payment_consumer = SqsConsumer(
    queue_url=os.getenv("SQS_PAYMENT_RESULT_URL", SQS_PAYMENT_RESULT_URL),
    handler=handle_payment_result,
    name="order-payment-result",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run startup checks, create tables, and manage the SQS consumer lifecycle."""
    if os.getenv("TESTING") != "1":
        wait_for_database(max_retries=5, delay_seconds=3)
    Base.metadata.create_all(bind=engine)
    if os.getenv("TESTING") != "1":
        payment_consumer.start()
        start_metrics_flusher()
    try:
        yield
    finally:
        if os.getenv("TESTING") != "1":
            payment_consumer.stop()
            stop_metrics_flusher()


app = FastAPI(title="ShopSphere Order Service", lifespan=lifespan)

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


@app.exception_handler(ProductServiceUnavailableError)
def product_unavailable_handler(
    request: Request, exc: ProductServiceUnavailableError
) -> JSONResponse:
    """Return fast 503 with Retry-After when Product Service is down or circuit is OPEN."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "error": "Product service unavailable, please try again",
            "retry_after_seconds": exc.retry_after_seconds,
        },
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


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
    """Health check endpoint used to verify the service, consumer, and circuit state."""
    return {
        "service": "order-service",
        "status": "ok",
        "consumer_running": payment_consumer.running,
        "processed_count": payment_consumer.processed_count,
        "failed_count": payment_consumer.failed_count,
        "product_circuit": {
            "state": product_circuit.state,
            "seconds_until_retry": product_circuit.seconds_until_retry,
        },
    }


def _restore_stock(reduced_items: list[tuple[int, int]]) -> None:
    """Give back reserved stock in reverse order if creating an order fails."""
    for product_id, quantity in reversed(reduced_items):
        try:
            change_stock(product_id, quantity)
        except (HTTPException, ProductServiceUnavailableError):
            # Keep trying to restore remaining items even if one rollback call fails.
            pass


@app.post(
    "/orders",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_order(
    payload: OrderCreate,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Create a new order, reserve stock, and publish an order.created event to SQS."""
    trace_id = get_trace_id() or x_request_id or str(uuid.uuid4())
    reduced_items: list[tuple[int, int]] = []
    order_items_to_save: list[OrderItem] = []
    total_amount = Decimal("0.00")

    try:
        for item in payload.items:
            # Always look up the real price from Product Service (never trust client prices).
            product = get_product(item.product_id)
            unit_price = Decimal(str(product["price"]))

            # Reduce stock on Product Service; raises 409 if not enough stock.
            change_stock(item.product_id, -item.quantity)
            reduced_items.append((item.product_id, item.quantity))

            total_amount += unit_price * item.quantity
            order_items_to_save.append(
                OrderItem(
                    product_id=item.product_id,
                    quantity=item.quantity,
                    unit_price=unit_price,
                    freight_value=Decimal("0.00"),
                )
            )

        order = Order(
            user_id=user_id,
            status="PENDING",
            total_amount=total_amount,
            items=order_items_to_save,
        )
        db.add(order)
        db.commit()
        db.refresh(order)
    except Exception:
        db.rollback()
        _restore_stock(reduced_items)
        raise

    # Publish the order.created event after saving the order.
    # If SQS fails after retries, cancel the order, restore stock, and return 503.
    event_payload = {
        "order_id": order.id,
        "user_id": order.user_id,
        "total_amount": str(order.total_amount),
        "items": [
            {
                "product_id": item.product_id,
                "quantity": item.quantity,
                "unit_price": str(item.unit_price),
            }
            for item in order.items
        ],
    }

    try:
        publish_event(
            os.getenv("SQS_ORDER_CREATED_URL", SQS_ORDER_CREATED_URL),
            "order.created",
            event_payload,
            trace_id,
        )
    except Exception:
        logger.exception(
            "Failed to publish order.created event to SQS (order_id=%s, trace_id=%s)",
            order.id,
            trace_id,
        )
        order.status = "CANCELLED"
        db.commit()
        _restore_stock(reduced_items)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Order could not be queued, please try again",
        )

    record_business_metric("OrdersCreated")
    return order


@app.get("/orders", response_model=OrderListResponse)
def list_my_orders(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """List the logged-in user's orders, newest first."""
    base_query = db.query(Order).filter(Order.user_id == user_id)
    total = base_query.count()
    offset = (page - 1) * page_size

    orders = (
        base_query.options(selectinload(Order.items))
        .order_by(Order.created_at.desc(), Order.id.desc())
        .offset(offset)
        .limit(page_size)
        .all()
    )

    return OrderListResponse(
        items=orders,
        total=total,
        page=page,
        page_size=page_size,
    )


# Important: /orders/stats must be defined BEFORE /orders/{order_id}
# so FastAPI does not try to parse "stats" as an integer order_id.
@app.get("/orders/stats", response_model=OrderStatsResponse)
def get_order_stats(db: Session = Depends(get_db)):
    """Return total orders, total revenue, status breakdown, and monthly counts."""
    total_orders = db.query(func.count(Order.id)).scalar() or 0
    total_revenue = db.query(func.coalesce(func.sum(Order.total_amount), 0)).scalar() or 0

    status_rows = (
        db.query(Order.status, func.count(Order.id))
        .group_by(Order.status)
        .all()
    )
    orders_by_status = {row_status: count for row_status, count in status_rows}

    if engine.dialect.name == "sqlite":
        month_expr = func.strftime("%Y-%m", Order.created_at)
    else:
        month_expr = func.date_format(Order.created_at, "%Y-%m")
    monthly_rows = (
        db.query(month_expr.label("month"), func.count(Order.id).label("orders"))
        .group_by(month_expr)
        .order_by(month_expr)
        .all()
    )
    orders_per_month = [
        MonthlyOrderStat(month=row.month, orders=row.orders)
        for row in monthly_rows
        if row.month is not None
    ]

    return OrderStatsResponse(
        total_orders=total_orders,
        total_revenue=float(total_revenue),
        orders_by_status=orders_by_status,
        orders_per_month=orders_per_month,
    )


@app.get("/orders/{order_id}", response_model=OrderResponse)
def get_order(
    order_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Fetch a single order and its items if it belongs to the user (or is an imported Olist order)."""
    order = (
        db.query(Order)
        .options(selectinload(Order.items))
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found",
        )

    # Imported Olist orders have user_id=None and can be read by any logged-in user.
    if order.user_id is not None and order.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this order",
        )

    return order
