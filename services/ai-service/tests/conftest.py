"""Pytest fixtures for AI Service using an isolated in-memory SQLite database."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys

os.environ["TESTING"] = "1"
os.environ["JWT_SECRET"] = "test-jwt-secret-key-for-pytest-only"
os.environ["JWT_EXPIRE_MINUTES"] = "60"
os.environ["LLM_PROVIDER"] = "gemini"
os.environ["LLM_MODEL"] = "gemini-2.5-flash"
os.environ["LLM_API_KEY"] = "test-fake-llm-key"
os.environ["AI_DAILY_BUDGET"] = "200"
os.environ["AI_USER_PER_MINUTE"] = "10"

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from fastapi.testclient import TestClient  # noqa: E402
import jwt  # noqa: E402
import pytest  # noqa: E402

from database import Base, SessionLocal, engine  # noqa: E402
import llm_client  # noqa: E402
import main  # noqa: E402
import security  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_database():
    """Reset database tables, circuit breaker, and rate limits before each test."""
    Base.metadata.create_all(bind=engine)
    llm_client.llm_circuit._state = "CLOSED"
    llm_client.llm_circuit._failure_count = 0
    llm_client.llm_circuit._opened_at = None
    llm_client.llm_circuit._half_open_in_flight = False
    main.reset_rate_limits()
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    """FastAPI TestClient with lifespan enabled."""
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture()
def db_session():
    """Direct SQLAlchemy session for seeding reviews and checking cache/budget."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def make_auth_headers():
    """Factory fixture returning Authorization headers for a test user."""

    def _make(user_id: int = 1) -> dict[str, str]:
        token = jwt.encode(
            {
                "sub": str(user_id),
                "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
            },
            security.JWT_SECRET,
            algorithm=security.JWT_ALGORITHM,
        )
        return {"Authorization": f"Bearer {token}"}

    return _make
