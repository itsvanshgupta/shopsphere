"""Behavioral tests for the ShopSphere User Service."""

from datetime import datetime, timedelta, timezone

import jwt

from models import User
import security


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"service": "user-service", "status": "ok"}


def test_register_user_success_and_never_returns_password(client):
    response = client.post(
        "/users/register",
        json={
            "email": "bob@example.com",
            "full_name": "Bob Builder",
            "password": "strongpassword",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["email"] == "bob@example.com"
    assert data["full_name"] == "Bob Builder"
    assert "id" in data
    assert "password" not in data
    assert "hashed_password" not in data


def test_register_stores_hashed_password_not_plaintext(client, db_session):
    plain = "mysecretpass123"
    client.post(
        "/users/register",
        json={
            "email": "hashcheck@example.com",
            "full_name": "Hash Check",
            "password": plain,
        },
    )
    user = db_session.query(User).filter(User.email == "hashcheck@example.com").first()
    assert user is not None
    assert user.hashed_password != plain
    assert security.verify_password(plain, user.hashed_password)


def test_register_duplicate_email_returns_409(client, registered_user):
    response = client.post("/users/register", json=registered_user["payload"])
    assert response.status_code == 409


def test_register_short_password_returns_422(client):
    response = client.post(
        "/users/register",
        json={
            "email": "short@example.com",
            "full_name": "Short Pass",
            "password": "short",
        },
    )
    assert response.status_code == 422


def test_login_success_returns_bearer_token(client, registered_user):
    response = client.post(
        "/users/login",
        json={
            "email": registered_user["payload"]["email"],
            "password": registered_user["payload"]["password"],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert isinstance(body["access_token"], str) and len(body["access_token"]) > 10


def test_login_wrong_password_returns_401(client, registered_user):
    response = client.post(
        "/users/login",
        json={
            "email": registered_user["payload"]["email"],
            "password": "wrongpassword",
        },
    )
    assert response.status_code == 401


def test_get_me_with_valid_token(client, registered_user, auth_token):
    response = client.get(
        "/users/me",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == registered_user["payload"]["email"]
    assert data["full_name"] == registered_user["payload"]["full_name"]


def test_get_me_without_token_returns_401(client):
    response = client.get("/users/me")
    assert response.status_code == 401


def test_get_me_with_expired_token_returns_401(client, registered_user):
    expired_payload = {
        "sub": str(registered_user["user"]["id"]),
        "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
    }
    expired_token = jwt.encode(
        expired_payload,
        security.JWT_SECRET,
        algorithm=security.JWT_ALGORITHM,
    )
    response = client.get(
        "/users/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert response.status_code == 401


def test_internal_user_requires_valid_internal_key(client, registered_user):
    user_id = registered_user["user"]["id"]

    # Missing key -> 403
    missing = client.get(f"/internal/users/{user_id}")
    assert missing.status_code == 403

    # Wrong key -> 403
    wrong = client.get(
        f"/internal/users/{user_id}",
        headers={"X-Internal-Key": "wrong-key"},
    )
    assert wrong.status_code == 403

    # Valid key -> 200 with id, email, full_name
    ok = client.get(
        f"/internal/users/{user_id}",
        headers={"X-Internal-Key": "test-internal-api-key"},
    )
    assert ok.status_code == 200
    assert ok.json() == {
        "id": user_id,
        "email": registered_user["payload"]["email"],
        "full_name": registered_user["payload"]["full_name"],
    }
