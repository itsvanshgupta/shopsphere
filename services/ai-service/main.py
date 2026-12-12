# Run: python -m uvicorn main:app --reload --port 8006

"""FastAPI entry point for the ShopSphere AI Service (RAG over Olist reviews)."""

from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import threading
import time

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, status, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, inspect, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from database import Base, engine, get_db
import llm_client
from logging_config import setup_logging
from metrics import (
    configure_metrics,
    record_business_metric,
    start_metrics_flusher,
    stop_metrics_flusher,
)
from models import Review, UsageDaily
import rag
from request_context import RequestContextMiddleware
from schemas import AskRequest, AskResponse, CategoryStat, TopProductStat
from security import get_current_user_id

# Load root .env when running locally; inside Docker, env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

setup_logging("ai-service")
configure_metrics("ai-service")
logger = logging.getLogger("ai-service")

DEFAULT_USER_PER_MINUTE = 10
_rate_lock = threading.Lock()
_user_requests: dict[int, deque[float]] = defaultdict(deque)


def reset_rate_limits() -> None:
    """Clear per-user rate limit timestamps (used in tests)."""
    with _rate_lock:
        _user_requests.clear()


def _enforce_user_rate_limit(user_id: int) -> None:
    """Allow up to AI_USER_PER_MINUTE requests per 60 seconds per user."""
    limit = int(os.getenv("AI_USER_PER_MINUTE", str(DEFAULT_USER_PER_MINUTE)))
    now = time.monotonic()
    cutoff = now - 60.0

    with _rate_lock:
        timestamps = _user_requests[user_id]
        while timestamps and timestamps[0] < cutoff:
            timestamps.popleft()
        if len(timestamps) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded ({limit} requests per minute)",
            )
        timestamps.append(now)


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


def ensure_fulltext_index() -> None:
    """Create the MySQL FULLTEXT index on reviews(title, comment) when running on MySQL."""
    if engine.dialect.name != "mysql":
        return

    inspector = inspect(engine)
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("reviews")}
    if "idx_reviews_fulltext" not in existing_indexes:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE reviews "
                    "ADD FULLTEXT INDEX idx_reviews_fulltext (title, comment)"
                )
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run startup checks, create tables, and ensure FULLTEXT index on MySQL."""
    if os.getenv("TESTING") != "1":
        wait_for_database(max_retries=5, delay_seconds=3)
    Base.metadata.create_all(bind=engine)
    ensure_fulltext_index()
    if os.getenv("TESTING") != "1":
        start_metrics_flusher()
    try:
        yield
    finally:
        if os.getenv("TESTING") != "1":
            stop_metrics_flusher()


app = FastAPI(title="ShopSphere AI Service", lifespan=lifespan)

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
def health(db: Session = Depends(get_db)):
    """Health check endpoint showing model, circuit state, today's usage, and review count."""
    _, model_name, _ = llm_client.get_llm_config()
    today = datetime.now(timezone.utc).date()
    usage = db.get(UsageDaily, today)
    calls_used_today = usage.llm_calls if usage else 0
    reviews_count = db.query(func.count(Review.id)).scalar() or 0

    return {
        "service": "ai-service",
        "status": "ok",
        "model": model_name,
        "circuit_state": llm_client.llm_circuit.state,
        "calls_used_today": int(calls_used_today),
        "reviews_count": int(reviews_count),
    }


@app.post("/ai/ask", response_model=AskResponse)
def ask(
    payload: AskRequest,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Answer a product/review question using 4-step RAG (JWT + per-user rate limit)."""
    _enforce_user_rate_limit(user_id)
    response = rag.ask_question(db, payload)
    record_business_metric("AiAnswers")
    if response.degraded:
        record_business_metric("AiDegraded")
    return response


@app.get("/ai/categories", response_model=list[CategoryStat])
def get_categories(db: Session = Depends(get_db)):
    """Return review counts and average ratings per category, sorted by review count."""
    rows = (
        db.query(
            Review.category,
            func.count(Review.id).label("review_count"),
            func.avg(Review.score).label("avg_score"),
        )
        .group_by(Review.category)
        .order_by(func.count(Review.id).desc())
        .all()
    )
    return [
        CategoryStat(
            category=row.category,
            review_count=int(row.review_count),
            avg_score=round(float(row.avg_score or 0.0), 2),
        )
        for row in rows
    ]


@app.get("/ai/products/top", response_model=list[TopProductStat])
def get_top_products(
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
):
    """Return top-reviewed products with their category, review count, and average rating."""
    rows = (
        db.query(
            Review.product_id,
            func.min(Review.category).label("category"),
            func.count(Review.id).label("review_count"),
            func.avg(Review.score).label("avg_score"),
        )
        .group_by(Review.product_id)
        .order_by(func.count(Review.id).desc())
        .limit(limit)
        .all()
    )
    return [
        TopProductStat(
            product_id=int(row.product_id),
            category=row.category,
            review_count=int(row.review_count),
            avg_score=round(float(row.avg_score or 0.0), 2),
        )
        for row in rows
    ]
