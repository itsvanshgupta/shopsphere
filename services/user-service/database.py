"""Database connection and session setup for User Service."""

import os
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

# Load environment variables from the repository root .env file.
# parents[2] moves up from services/user-service/database.py -> repo root.
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=ENV_PATH)

DB_USER = os.getenv("DB_USER", "shop")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = os.getenv("DB_PORT", "3307")
DB_NAME = "userdb"

# URL-encode the password so special characters (like @, :, /) do not break the URL.
ENCODED_PASSWORD = quote_plus(DB_PASSWORD)

DATABASE_URL = (
    f"mysql+pymysql://{DB_USER}:{ENCODED_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
    "?charset=utf8mb4"
)

# pool_pre_ping checks that a connection is still alive before using it.
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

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
