"""Unit tests for CircuitBreaker, retry_with_backoff, and product_client retries."""

from fastapi import HTTPException
import httpx
import pytest

import product_client
import resilience
from resilience import (
    CircuitBreaker,
    CircuitOpenError,
    UpstreamServiceError,
    retry_with_backoff,
)


class FakeClock:
    """Controllable clock used to replace time.monotonic in tests."""

    def __init__(self, initial: float = 100.0):
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_circuit_breaker_opens_fails_fast_recovers_and_reopens(monkeypatch):
    clock = FakeClock(initial=100.0)
    monkeypatch.setattr(resilience.time, "monotonic", clock)

    cb = CircuitBreaker("test-dep", failure_threshold=3, recovery_seconds=10)
    assert cb.state == "CLOSED"

    def fail_upstream():
        raise UpstreamServiceError(503)

    # 3 consecutive dependency failures -> OPEN
    for _ in range(3):
        with pytest.raises(UpstreamServiceError):
            cb.call(fail_upstream)

    assert cb.state == "OPEN"
    assert cb.seconds_until_retry == 10

    # While OPEN, calls fail fast with CircuitOpenError without invoking target function.
    called = {"count": 0}

    def should_not_run():
        called["count"] += 1
        return "ok"

    with pytest.raises(CircuitOpenError) as open_exc:
        cb.call(should_not_run)
    assert called["count"] == 0
    assert open_exc.value.retry_after_seconds == 10

    # Advance past recovery_seconds -> HALF_OPEN trial call runs and fails -> back to OPEN.
    clock.advance(11.0)
    with pytest.raises(UpstreamServiceError):
        cb.call(fail_upstream)
    assert cb.state == "OPEN"

    # Advance again -> HALF_OPEN trial call succeeds -> CLOSED.
    clock.advance(11.0)
    result = cb.call(lambda: "recovered")
    assert result == "recovered"
    assert cb.state == "CLOSED"
    assert cb.seconds_until_retry == 0


def test_circuit_breaker_does_not_count_404_or_409_as_failures():
    cb = CircuitBreaker("test-dep", failure_threshold=2, recovery_seconds=10)

    def raise_404():
        raise HTTPException(status_code=404, detail="Not found")

    def raise_409():
        raise HTTPException(status_code=409, detail="Conflict")

    for _ in range(5):
        with pytest.raises(HTTPException):
            cb.call(raise_404)
        with pytest.raises(HTTPException):
            cb.call(raise_409)

    assert cb.state == "CLOSED"


def test_retry_with_backoff_retries_and_stops_on_success(monkeypatch):
    sleeps = []
    monkeypatch.setattr(resilience.time, "sleep", lambda s: sleeps.append(s))

    attempts = {"count": 0}

    def flaky():
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise UpstreamServiceError(502)
        return "ok"

    assert (
        retry_with_backoff(
            flaky,
            attempts=4,
            base_delay=0.2,
            max_delay=2.0,
            retry_on=(UpstreamServiceError,),
        )
        == "ok"
    )
    assert attempts["count"] == 3
    assert len(sleeps) == 2


def test_change_stock_retries_only_connect_error_never_read_timeout_or_5xx(
    monkeypatch,
):
    monkeypatch.setattr(resilience.time, "sleep", lambda s: None)

    # 1) ReadTimeout must NOT be retried (only 1 PATCH attempt).
    calls = {"n": 0}

    def timeout_patch(*args, **kwargs):
        calls["n"] += 1
        raise httpx.ReadTimeout("timed out after sending PATCH")

    monkeypatch.setattr(product_client.httpx, "patch", timeout_patch)
    with pytest.raises(product_client.ProductServiceUnavailableError):
        product_client.change_stock(1, -2)
    assert calls["n"] == 1

    # 2) HTTP 500 must NOT be retried (only 1 PATCH attempt).
    calls["n"] = 0

    def server_error_patch(*args, **kwargs):
        calls["n"] += 1
        return httpx.Response(500, request=httpx.Request("PATCH", "http://x"))

    monkeypatch.setattr(product_client.httpx, "patch", server_error_patch)
    with pytest.raises(product_client.ProductServiceUnavailableError):
        product_client.change_stock(1, -2)
    assert calls["n"] == 1

    # 3) ConnectError IS retried up to 3 attempts.
    calls["n"] = 0

    def connect_error_patch(*args, **kwargs):
        calls["n"] += 1
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(product_client.httpx, "patch", connect_error_patch)
    with pytest.raises(product_client.ProductServiceUnavailableError):
        product_client.change_stock(1, -2)
    assert calls["n"] == 3
