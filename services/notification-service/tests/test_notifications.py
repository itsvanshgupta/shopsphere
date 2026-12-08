"""Behavioral tests for Notification Service handler, fallback, idempotency, and API."""

import httpx

import main
from models import Notification
import resilience


def test_confirmed_event_creates_notification_with_user_contact(
    db_session, monkeypatch
):
    def fake_get(url, headers=None, timeout=3.0):
        return httpx.Response(
            200,
            json={"id": 5, "email": "alice@example.com", "full_name": "Alice"},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(main.httpx, "get", fake_get)

    main.handle_notification_event(
        {
            "event_id": "notif-evt-1",
            "event_type": "order.confirmed",
            "trace_id": "trace-notif-1",
            "payload": {"order_id": 55, "user_id": 5, "total_amount": "149.99"},
        }
    )

    record = db_session.query(Notification).filter(Notification.event_id == "notif-evt-1").first()
    assert record is not None
    assert record.recipient == "alice@example.com"
    assert "confirmed" in record.body.lower()
    assert "149.99" in record.body
    assert "Alice" in record.body
    assert record.status == "SENT"


def test_duplicate_event_id_creates_only_one_row(db_session, monkeypatch):
    monkeypatch.setattr(
        main.httpx,
        "get",
        lambda url, **kwargs: httpx.Response(
            200,
            json={"id": 1, "email": "bob@example.com", "full_name": "Bob"},
            request=httpx.Request("GET", url),
        ),
    )

    event = {
        "event_id": "notif-dup-1",
        "event_type": "order.confirmed",
        "trace_id": "trace-dup",
        "payload": {"order_id": 56, "user_id": 1, "total_amount": "20.00"},
    }
    main.handle_notification_event(event)
    main.handle_notification_event(event)

    assert db_session.query(Notification).filter(Notification.event_id == "notif-dup-1").count() == 1


def test_user_service_failure_uses_fallback_name_customer_and_still_saves(
    db_session, monkeypatch
):
    monkeypatch.setattr(resilience.time, "sleep", lambda s: None)

    def fail_get(url, **kwargs):
        raise httpx.ConnectError("user-service unreachable")

    monkeypatch.setattr(main.httpx, "get", fail_get)

    main.handle_notification_event(
        {
            "event_id": "notif-fallback-1",
            "event_type": "order.confirmed",
            "trace_id": "trace-fb",
            "payload": {"order_id": 57, "user_id": 9, "total_amount": "75.00"},
        }
    )

    record = db_session.query(Notification).filter(Notification.event_id == "notif-fallback-1").first()
    assert record is not None
    assert record.recipient == "unknown"
    assert "Hi Customer" in record.body


def test_cancelled_event_contains_reason_and_stats_endpoint(
    client, db_session, monkeypatch, auth_headers
):
    monkeypatch.setattr(
        main.httpx,
        "get",
        lambda url, **kwargs: httpx.Response(
            200,
            json={"id": 2, "email": "carol@example.com", "full_name": "Carol"},
            request=httpx.Request("GET", url),
        ),
    )

    main.handle_notification_event(
        {
            "event_id": "notif-cancel-1",
            "event_type": "order.cancelled",
            "trace_id": "trace-c1",
            "payload": {
                "order_id": 58,
                "user_id": 2,
                "total_amount": "1500.00",
                "reason": "Amount exceeds limit",
            },
        }
    )
    main.handle_notification_event(
        {
            "event_id": "notif-confirm-2",
            "event_type": "order.confirmed",
            "trace_id": "trace-c2",
            "payload": {"order_id": 59, "user_id": 2, "total_amount": "50.00"},
        }
    )

    cancelled = db_session.query(Notification).filter(Notification.event_id == "notif-cancel-1").first()
    assert cancelled is not None
    assert "Amount exceeds limit" in cancelled.body
    assert "cancelled" in cancelled.body.lower()

    # Stats endpoint
    stats = client.get("/notifications/stats")
    assert stats.status_code == 200
    assert stats.json() == {
        "total": 2,
        "counts_by_subject_type": {
            "Order Cancelled": 1,
            "Order Confirmed": 1,
        },
    }

    # Notifications list endpoint (JWT required, optional order_id filter)
    assert client.get("/notifications").status_code == 401
    filtered = client.get("/notifications?order_id=58", headers=auth_headers)
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1
    assert filtered.json()[0]["order_id"] == 58
