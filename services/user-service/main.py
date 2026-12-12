# Run: python -m uvicorn main:app --reload --port 8001

"""FastAPI entry point for the ShopSphere User Service."""

from contextlib import asynccontextmanager
import hmac
import logging
import os
from pathlib import Path
import time

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, status, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from database import Base, engine, get_db
from logging_config import setup_logging
from metrics import configure_metrics, start_metrics_flusher, stop_metrics_flusher
from models import User
from request_context import RequestContextMiddleware
from schemas import (
    TokenResponse,
    UserInternalResponse,
    UserLogin,
    UserPublicResponse,
    UserRegister,
    UserResponse,
)
from security import (
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)

# Load root .env when running locally; inside Docker, env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

INTERNAL_API_KEY = os.getenv("INTERNAL_API_KEY", "")

setup_logging("user-service")
configure_metrics("user-service")
logger = logging.getLogger("user-service")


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run startup checks and create database tables automatically."""
    if os.getenv("TESTING") != "1":
        wait_for_database(max_retries=5, delay_seconds=3)
    Base.metadata.create_all(bind=engine)
    if os.getenv("TESTING") != "1":
        start_metrics_flusher()
    try:
        yield
    finally:
        if os.getenv("TESTING") != "1":
            stop_metrics_flusher()


app = FastAPI(title="ShopSphere User Service", lifespan=lifespan)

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
    """Health check endpoint used to verify the service is running."""
    return {"service": "user-service", "status": "ok"}


@app.post(
    "/users/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_user(payload: UserRegister, db: Session = Depends(get_db)):
    """Register a new user with a hashed password."""
    existing_user = db.query(User).filter(User.email == payload.email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )

    new_user = User(
        email=payload.email,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return new_user


@app.post("/users/login", response_model=TokenResponse)
def login_user(payload: UserLogin, db: Session = Depends(get_db)):
    """Verify user credentials and return a JWT bearer token."""
    user = db.query(User).filter(User.email == payload.email).first()
    if not user or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    # Store the user ID in the standard JWT 'sub' (subject) claim as a string.
    token = create_access_token({"sub": str(user.id)})
    return TokenResponse(access_token=token, token_type="bearer")


# Important: /users/me must be defined BEFORE /users/{user_id} so "me" is not treated as an ID.
@app.get("/users/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    """Return the profile of the currently authenticated user."""
    return current_user


@app.get("/users/{user_id}", response_model=UserPublicResponse)
def get_user_public(user_id: int, db: Session = Depends(get_db)):
    """Return basic public info (id, full_name) for other microservices."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    return user


# For other ShopSphere microservices ONLY (e.g., Notification Service).
# The Nginx API gateway must NEVER expose /internal routes to the public.
@app.get("/internal/users/{user_id}", response_model=UserInternalResponse)
def get_user_internal(
    user_id: int,
    x_internal_key: str | None = Header(default=None, alias="X-Internal-Key"),
    db: Session = Depends(get_db),
):
    """Return id, email, and full_name to internal services with a valid X-Internal-Key."""
    expected_key = os.getenv("INTERNAL_API_KEY", INTERNAL_API_KEY)
    if not expected_key or not x_internal_key or not hmac.compare_digest(x_internal_key, expected_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing internal API key",
        )

    user = db.get(User, user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    return user
