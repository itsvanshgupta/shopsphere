"""Behavioral tests for Order Service endpoints and SQS payment-result handler."""

from decimal import Decimal

from fastapi import HTTPException

import main
from models import Order, OrderItem
from product_client import ProductServiceUnavailableError


def _setup_fake_catalog(monkeypatch, catalog: dict[int, dict], stock_calls: list | None = None):
    """Patch get_product and change_stock in main.py against an in-memory catalog."""

    def fake_get_product(product_id: int) -> dict:
        if product_id not in catalog:
            raise HTTPException(status_code=404, detail=f"Product {product_id} not found")
        return catalog[product_id]

    def fake_change_stock(product_id: int, change: int) -> dict:
        if stock_calls is not None:
            stock_calls.append((product_id, change))
        if product_id not in catalog:
            raise HTTPException(status_code=404, detail=f"Product {product_id} not found")
        new_stock = catalog[product_id]["stock"] + change
        if new_stock < 0:
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient stock for product {product_id}",
            )
        catalog[product_id]["stock"] = new_stock
        return catalog[product_id]

    monkeypatch.setattr(main, "get_product", fake_get_product)
    monkeypatch.setattr(main, "change_stock", fake_change_stock)


def test_create_order_success_publishes_order_created_event(
    client, monkeypatch, make_auth_headers
):
    catalog = {1: {"id": 1, "name": "Laptop Stand", "price": 45.00, "stock": 10}}
    _setup_fake_catalog(monkeypatch, catalog)

    published = []
    monkeypatch.setattr(
        main,
        "publish_event",
        lambda q, event_type, payload, trace_id: published.append(
            {"queue": q, "event_type": event_type, "payload": payload, "trace_id": trace_id}
        ),
    )

    resp = client.post(
        "/orders",
        json={"items": [{"product_id": 1, "quantity": 2}]},
        headers={**make_auth_headers(1), "X-Request-ID": "trace-abc-123"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "PENDING"
    assert data["total_amount"] == 90.0
    assert catalog[1]["stock"] == 8

    assert len(published) == 1
    assert published[0]["event_type"] == "order.created"
    assert published[0]["trace_id"] == "trace-abc-123"
    assert published[0]["payload"]["order_id"] == data["id"]
    assert published[0]["payload"]["total_amount"] == "90.00"


def test_create_order_uses_server_price_not_client_price(
    client, monkeypatch, make_auth_headers
):
    catalog = {1: {"id": 1, "name": "Monitor", "price": 199.99, "stock": 5}}
    _setup_fake_catalog(monkeypatch, catalog)
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: {})

    # Client tries to pass a fake cheap price; server must ignore it.
    resp = client.post(
        "/orders",
        json={"items": [{"product_id": 1, "quantity": 2, "unit_price": 0.01}]},
        headers=make_auth_headers(1),
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["total_amount"] == 399.98
    assert data["items"][0]["unit_price"] == 199.99


def test_create_order_unknown_product_returns_404(
    client, monkeypatch, make_auth_headers
):
    _setup_fake_catalog(monkeypatch, {})
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: {})

    resp = client.post(
        "/orders",
        json={"items": [{"product_id": 999, "quantity": 1}]},
        headers=make_auth_headers(1),
    )
    assert resp.status_code == 404


def test_create_order_insufficient_stock_returns_409_and_saves_nothing(
    client, monkeypatch, make_auth_headers, db_session
):
    catalog = {1: {"id": 1, "name": "Mouse", "price": 25.00, "stock": 1}}
    _setup_fake_catalog(monkeypatch, catalog)
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: {})

    resp = client.post(
        "/orders",
        json={"items": [{"product_id": 1, "quantity": 5}]},
        headers=make_auth_headers(1),
    )
    assert resp.status_code == 409
    assert db_session.query(Order).count() == 0
    assert catalog[1]["stock"] == 1


def test_create_order_second_item_fails_restores_first_item_stock(
    client, monkeypatch, make_auth_headers, db_session
):
    catalog = {
        1: {"id": 1, "name": "Keyboard", "price": 50.00, "stock": 10},
        2: {"id": 2, "name": "Webcam", "price": 75.00, "stock": 1},
    }
    stock_calls = []
    _setup_fake_catalog(monkeypatch, catalog, stock_calls=stock_calls)
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: {})

    resp = client.post(
        "/orders",
        json={
            "items": [
                {"product_id": 1, "quantity": 3},
                {"product_id": 2, "quantity": 5},
            ]
        },
        headers=make_auth_headers(1),
    )
    assert resp.status_code == 409
    # First item reduced by -3, then restored by +3 when item 2 failed.
    assert (1, -3) in stock_calls
    assert (1, 3) in stock_calls
    assert catalog[1]["stock"] == 10
    assert db_session.query(Order).count() == 0


def test_create_order_product_service_down_returns_503(
    client, monkeypatch, make_auth_headers
):
    def fake_down(product_id: int):
        raise ProductServiceUnavailableError(retry_after_seconds=30)

    monkeypatch.setattr(main, "get_product", fake_down)

    resp = client.post(
        "/orders",
        json={"items": [{"product_id": 1, "quantity": 1}]},
        headers=make_auth_headers(1),
    )
    assert resp.status_code == 503
    assert resp.headers.get("Retry-After") == "30"
    assert resp.json() == {
        "error": "Product service unavailable, please try again",
        "retry_after_seconds": 30,
    }


def test_create_order_publish_failure_cancels_order_restores_stock_returns_503(
    client, monkeypatch, make_auth_headers, db_session
):
    catalog = {1: {"id": 1, "name": "Desk Mat", "price": 30.00, "stock": 10}}
    _setup_fake_catalog(monkeypatch, catalog)

    def fail_publish(*args, **kwargs):
        raise RuntimeError("SQS unreachable")

    monkeypatch.setattr(main, "publish_event", fail_publish)

    resp = client.post(
        "/orders",
        json={"items": [{"product_id": 1, "quantity": 2}]},
        headers=make_auth_headers(1),
    )
    assert resp.status_code == 503
    assert "Order could not be queued" in resp.json()["detail"]

    # Order saved as CANCELLED and stock restored back to 10.
    order = db_session.query(Order).first()
    assert order is not None
    assert order.status == "CANCELLED"
    assert catalog[1]["stock"] == 10


def test_list_orders_returns_only_logged_in_users_orders(
    client, monkeypatch, make_auth_headers
):
    catalog = {1: {"id": 1, "name": "Mug", "price": 15.00, "stock": 20}}
    _setup_fake_catalog(monkeypatch, catalog)
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: {})

    client.post("/orders", json={"items": [{"product_id": 1, "quantity": 1}]}, headers=make_auth_headers(1))
    client.post("/orders", json={"items": [{"product_id": 1, "quantity": 2}]}, headers=make_auth_headers(2))

    resp = client.get("/orders", headers=make_auth_headers(1))
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["user_id"] == 1


def test_get_order_of_another_user_returns_403(
    client, monkeypatch, make_auth_headers
):
    catalog = {1: {"id": 1, "name": "Lamp", "price": 40.00, "stock": 10}}
    _setup_fake_catalog(monkeypatch, catalog)
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: {})

    created = client.post(
        "/orders",
        json={"items": [{"product_id": 1, "quantity": 1}]},
        headers=make_auth_headers(1),
    ).json()

    forbidden = client.get(f"/orders/{created['id']}", headers=make_auth_headers(2))
    assert forbidden.status_code == 403


def test_orders_stats_returns_accurate_totals_and_monthly_counts(client, db_session):
    db_session.add_all(
        [
            Order(user_id=1, status="PAID", total_amount=Decimal("100.00")),
            Order(user_id=1, status="PAID", total_amount=Decimal("50.50")),
            Order(user_id=2, status="CANCELLED", total_amount=Decimal("25.00")),
        ]
    )
    db_session.commit()

    resp = client.get("/orders/stats")
    assert resp.status_code == 200
    stats = resp.json()
    assert stats["total_orders"] == 3
    assert stats["total_revenue"] == 175.5
    assert stats["orders_by_status"] == {"PAID": 2, "CANCELLED": 1}
    assert len(stats["orders_per_month"]) == 1
    assert stats["orders_per_month"][0]["orders"] == 3


def test_payment_completed_marks_order_paid_and_publishes_confirmed(
    db_session, monkeypatch
):
    order = Order(
        user_id=7,
        status="PENDING",
        total_amount=Decimal("80.00"),
        items=[OrderItem(product_id=1, quantity=2, unit_price=Decimal("40.00"))],
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)

    published = []
    monkeypatch.setattr(
        main,
        "publish_event",
        lambda q, event_type, payload, trace_id: published.append(
            {"event_type": event_type, "payload": payload, "trace_id": trace_id}
        ),
    )

    event = {
        "event_id": "evt-1",
        "event_type": "payment.completed",
        "trace_id": "trace-pay-1",
        "payload": {"order_id": order.id, "payment_id": 10, "status": "SUCCESS"},
    }
    main.handle_payment_result(event)

    db_session.expire_all()
    updated = db_session.get(Order, order.id)
    assert updated.status == "PAID"
    assert len(published) == 1
    assert published[0]["event_type"] == "order.confirmed"
    assert published[0]["trace_id"] == "trace-pay-1"

    # Duplicate delivery must be a no-op (idempotent).
    main.handle_payment_result(event)
    assert len(published) == 1


def test_payment_failed_cancels_order_restores_stock_and_publishes_cancelled(
    db_session, monkeypatch
):
    order = Order(
        user_id=7,
        status="PENDING",
        total_amount=Decimal("1500.00"),
        items=[OrderItem(product_id=5, quantity=3, unit_price=Decimal("500.00"))],
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)

    restored = []
    monkeypatch.setattr(
        main,
        "change_stock",
        lambda pid, qty: restored.append((pid, qty)),
    )
    published = []
    monkeypatch.setattr(
        main,
        "publish_event",
        lambda q, event_type, payload, trace_id: published.append(
            {"event_type": event_type, "payload": payload, "trace_id": trace_id}
        ),
    )

    event = {
        "event_id": "evt-2",
        "event_type": "payment.failed",
        "trace_id": "trace-fail-1",
        "payload": {"order_id": order.id, "reason": "Amount exceeds limit"},
    }
    main.handle_payment_result(event)

    db_session.expire_all()
    updated = db_session.get(Order, order.id)
    assert updated.status == "CANCELLED"
    assert restored == [(5, 3)]
    assert len(published) == 1
    assert published[0]["event_type"] == "order.cancelled"
    assert published[0]["payload"]["reason"] == "Amount exceeds limit"

    # Second identical message must do nothing.
    main.handle_payment_result(event)
    assert restored == [(5, 3)]
    assert len(published) == 1


def test_payment_handler_unknown_order_id_does_not_crash(monkeypatch):
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: None)
    main.handle_payment_result(
        {
            "event_id": "evt-missing",
            "event_type": "payment.completed",
            "trace_id": "t-1",
            "payload": {"order_id": 999999},
        }
    )


def test_payment_failed_raises_when_product_service_down_so_sqs_retries(
    db_session, monkeypatch
):
    order = Order(
        user_id=7,
        status="PENDING",
        total_amount=Decimal("100.00"),
        items=[OrderItem(product_id=1, quantity=2, unit_price=Decimal("50.00"))],
    )
    db_session.add(order)
    db_session.commit()
    db_session.refresh(order)

    def down_stock(pid, qty):
        raise ProductServiceUnavailableError(30)

    monkeypatch.setattr(main, "change_stock", down_stock)

    import pytest

    with pytest.raises(ProductServiceUnavailableError):
        main.handle_payment_result(
            {
                "event_id": "evt-retry",
                "event_type": "payment.failed",
                "trace_id": "t-retry",
                "payload": {"order_id": order.id, "reason": "Amount exceeds limit"},
            }
        )

    # Order must still be PENDING so the SQS retry can restore stock later.
    db_session.expire_all()
    assert db_session.get(Order, order.id).status == "PENDING"
