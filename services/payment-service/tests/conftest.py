"""Pytest fixtures for Payment Service using an isolated in-memory SQLite database."""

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
os.environ["PAYMENT_MAX_AMOUNT"] = "1000"
os.environ["PAYMENT_FLAKY_RATE"] = "0"
os.environ["SQS_ORDER_CREATED_URL"] = "https://sqs.us-east-1.amazonaws.com/123/order-created"
os.environ["SQS_PAYMENT_RESULT_URL"] = "https://sqs.us-east-1.amazonaws.com/123/payment-result"

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from fastapi.testclient import TestClient  # noqa: E402
import jwt  # noqa: E402
import pytest  # noqa: E402

from database import Base, SessionLocal, engine  # noqa: E402
from main import app  # noqa: E402
import security  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_database():
    """Create all tables before each test and drop them afterwards."""
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    """FastAPI TestClient with lifespan enabled."""
    with TestClient(app) as test_client:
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
