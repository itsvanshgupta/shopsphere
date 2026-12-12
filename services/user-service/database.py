"""Database connection and session setup for User Service."""

import os
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

# Load environment variables from the repository root .env file when running locally.
# Inside Docker containers, .env does not exist and env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

DB_USER = os.getenv("DB_USER", "shop")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = os.getenv("DB_PORT", "3307")
DB_NAME = "userdb"

if os.getenv("TESTING") == "1":
    # In-memory SQLite shared across threads/sessions for fast unit tests.
    DATABASE_URL = "sqlite://"
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
else:
    # URL-encode the password so special characters (like @, :, /) do not break the URL.
    ENCODED_PASSWORD = quote_plus(DB_PASSWORD)

    DATABASE_URL = (
        f"mysql+pymysql://{DB_USER}:{ENCODED_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
        "?charset=utf8mb4"
    )

    # pool_pre_ping checks that a connection is still alive before using it.
    # FastAPI runs sync endpoints in up to 40 threads. The default pool (5 + 10) made
    # threads queue for a connection and time out under load, so match the thread count.
    engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_size=int(os.getenv("DB_POOL_SIZE", "10")),
        max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "30")),
        pool_timeout=10,
        pool_recycle=1800,
    )

# SessionLocal creates a new database session for each incoming API request.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Base class that all SQLAlchemy ORM models inherit from."""


def get_db():
    """Yield a database session for a request and close it when done."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
