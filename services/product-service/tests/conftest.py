"""Pytest fixtures for Product Service using an isolated in-memory SQLite database."""

import os
import sys
from pathlib import Path

os.environ["TESTING"] = "1"
os.environ["INTERNAL_API_KEY"] = "test-internal-key"

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from fastapi.testclient import TestClient  # noqa: E402
import pytest  # noqa: E402

from database import Base, engine  # noqa: E402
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
    with TestClient(app, headers={"X-Internal-Key": "test-internal-key"}) as test_client:
        yield test_client


@pytest.fixture()
def sample_product(client):
    """Create and return one sample product via the API."""
    response = client.post(
        "/products",
        json={
            "name": "Wireless Headphones",
            "description": "Bluetooth over-ear headphones",
            "category": "Electronics",
            "price": 120.00,
            "stock": 10,
            "image_url": "https://example.com/headphones.jpg",
        },
    )
    assert response.status_code == 201
    return response.json()
