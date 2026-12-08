"""Behavioral tests for Payment Service handler, idempotency, flaky mode, and API."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import main
from models import Payment


def test_amount_under_limit_succeeds_and_publishes_completed(
    db_session, monkeypatch
):
    published = []
    monkeypatch.setattr(
        main,
        "publish_event",
        lambda q, event_type, payload, trace_id: published.append(
            {"event_type": event_type, "payload": payload, "trace_id": trace_id}
        ),
    )

    main.handle_order_created(
        {
            "event_id": "evt-pay-1",
            "event_type": "order.created",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "trace_id": "trace-1",
            "payload": {"order_id": 101, "total_amount": "250.00"},
        }
    )

    payment = db_session.query(Payment).filter(Payment.order_id == 101).first()
    assert payment is not None
    assert payment.status == "SUCCESS"
    assert payment.amount == Decimal("250.00")

    assert len(published) == 1
    assert published[0]["event_type"] == "payment.completed"
    assert published[0]["trace_id"] == "trace-1"
    assert published[0]["payload"]["order_id"] == 101


def test_amount_above_limit_fails_and_publishes_payment_failed(
    db_session, monkeypatch
):
    published = []
    monkeypatch.setattr(
        main,
        "publish_event",
        lambda q, event_type, payload, trace_id: published.append(
            {"event_type": event_type, "payload": payload, "trace_id": trace_id}
        ),
    )

    main.handle_order_created(
        {
            "event_id": "evt-pay-2",
            "event_type": "order.created",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "trace_id": "trace-2",
            "payload": {"order_id": 102, "total_amount": "1500.00"},
        }
    )

    payment = db_session.query(Payment).filter(Payment.order_id == 102).first()
    assert payment is not None
    assert payment.status == "FAILED"
    assert payment.reason == "Amount exceeds limit"

    assert len(published) == 1
    assert published[0]["event_type"] == "payment.failed"
    assert published[0]["payload"]["reason"] == "Amount exceeds limit"


def test_duplicate_order_event_creates_one_row_and_republishes_result(
    db_session, monkeypatch
):
    published = []
    monkeypatch.setattr(
        main,
        "publish_event",
        lambda q, event_type, payload, trace_id: published.append(
            {"event_type": event_type, "payload": payload, "trace_id": trace_id}
        ),
    )

    event = {
        "event_id": "evt-dup",
        "event_type": "order.created",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "trace_id": "trace-dup",
        "payload": {"order_id": 103, "total_amount": "99.00"},
    }
    main.handle_order_created(event)
    main.handle_order_created(event)

    assert db_session.query(Payment).filter(Payment.order_id == 103).count() == 1
    assert len(published) == 2
    assert published[0]["event_type"] == "payment.completed"
    assert published[1]["event_type"] == "payment.completed"


def test_flaky_rate_1_raises_transient_error_and_saves_nothing(
    db_session, monkeypatch
):
    monkeypatch.setenv("PAYMENT_FLAKY_RATE", "1")
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: None)

    with pytest.raises(main.TransientPaymentError):
        main.handle_order_created(
            {
                "event_id": "evt-flaky",
                "event_type": "order.created",
                "occurred_at": datetime.now(timezone.utc).isoformat(),
                "trace_id": "trace-flaky",
                "payload": {"order_id": 104, "total_amount": "50.00"},
            }
        )

    assert db_session.query(Payment).count() == 0


def test_payment_stats_and_by_order_requires_jwt(
    client, db_session, auth_headers
):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db_session.add_all(
        [
            Payment(
                order_id=201,
                amount=Decimal("100.00"),
                status="SUCCESS",
                provider_ref="ref-1",
                event_occurred_at=now - timedelta(seconds=2),
                created_at=now,
            ),
            Payment(
                order_id=202,
                amount=Decimal("1200.00"),
                status="FAILED",
                reason="Amount exceeds limit",
                provider_ref="ref-2",
                event_occurred_at=now - timedelta(seconds=4),
                created_at=now,
            ),
        ]
    )
    db_session.commit()

    stats = client.get("/payments/stats")
    assert stats.status_code == 200
    assert stats.json() == {
        "total": 2,
        "success_count": 1,
        "failed_count": 1,
        "total_amount_success": 100.0,
        "avg_processing_seconds": 3.0,
    }

    # Missing token -> 401
    assert client.get("/payments/by-order/201").status_code == 401

    # Valid JWT -> 200
    ok = client.get("/payments/by-order/201", headers=auth_headers)
    assert ok.status_code == 200
    assert ok.json()["status"] == "SUCCESS"
    assert client.get("/payments/by-order/9999", headers=auth_headers).status_code == 404
