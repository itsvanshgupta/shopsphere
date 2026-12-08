"""Pytest fixtures for User Service using an isolated in-memory SQLite database."""

import os
import sys
from pathlib import Path

# Set test environment variables BEFORE importing the service modules.
os.environ["TESTING"] = "1"
os.environ["JWT_SECRET"] = "test-jwt-secret-key-for-pytest-only"
os.environ["JWT_EXPIRE_MINUTES"] = "60"
os.environ["INTERNAL_API_KEY"] = "test-internal-api-key"

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from fastapi.testclient import TestClient  # noqa: E402
import pytest  # noqa: E402

from database import Base, SessionLocal, engine  # noqa: E402
from main import app  # noqa: E402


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
def registered_user(client):
    """Register and return a sample user payload plus created response JSON."""
    payload = {
        "email": "alice@example.com",
        "full_name": "Alice Tester",
        "password": "securepass123",
    }
    response = client.post("/users/register", json=payload)
    assert response.status_code == 201
    return {"payload": payload, "user": response.json()}


@pytest.fixture()
def auth_token(client, registered_user):
    """Log in as registered_user and return a valid JWT access token."""
    login_resp = client.post(
        "/users/login",
        json={
            "email": registered_user["payload"]["email"],
            "password": registered_user["payload"]["password"],
        },
    )
    assert login_resp.status_code == 200
    return login_resp.json()["access_token"]
