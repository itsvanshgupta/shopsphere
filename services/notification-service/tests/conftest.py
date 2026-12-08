"""Pytest fixtures for Notification Service using an isolated in-memory SQLite database."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys

os.environ["TESTING"] = "1"
os.environ["JWT_SECRET"] = "test-jwt-secret-key-for-pytest-only"
os.environ["JWT_EXPIRE_MINUTES"] = "60"
os.environ["AWS_REGION"] = "us-east-1"
os.environ["AWS_ACCESS_KEY_ID"] = "test-access-key"
os.environ["AWS_SECRET_ACCESS_KEY"] = "test-secret-key"
os.environ["USER_SERVICE_URL"] = "http://user-service:8001"
os.environ["INTERNAL_API_KEY"] = "test-internal-api-key"
os.environ["SQS_NOTIFICATIONS_URL"] = "https://sqs.us-east-1.amazonaws.com/123/notifications"

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from fastapi.testclient import TestClient  # noqa: E402
import jwt  # noqa: E402
import pytest  # noqa: E402

from database import Base, SessionLocal, engine  # noqa: E402
import main  # noqa: E402
import security  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_database():
    """Create all tables before each test and reset circuit breaker state."""
    Base.metadata.create_all(bind=engine)
    main.user_circuit._state = "CLOSED"
    main.user_circuit._failure_count = 0
    main.user_circuit._opened_at = None
    main.user_circuit._half_open_in_flight = False
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    """FastAPI TestClient with lifespan enabled."""
    with TestClient(app=main.app) as test_client:
        yield test_client


@pytest.fixture()
def db_session():
    """Direct SQLAlchemy session for verifying database state in tests."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def auth_headers():
    """Return valid Authorization headers for a test user."""
    token = jwt.encode(
        {
            "sub": "1",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        },
        security.JWT_SECRET,
        algorithm=security.JWT_ALGORITHM,
    )
    return {"Authorization": f"Bearer {token}"}
