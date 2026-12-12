"""Tests for JSON structured logging, X-Request-ID tracing, and CloudWatch metrics."""

import io
import json
import logging

import logging_config
import metrics


class FakeCloudWatchClient:
    """In-memory stand-in for boto3 CloudWatch client."""

    def __init__(self, should_fail: bool = False):
        self.calls = []
        self.should_fail = should_fail

    def put_metric_data(self, Namespace, MetricData):
        if self.should_fail:
            raise RuntimeError("CloudWatch timeout")
        self.calls.append({"Namespace": Namespace, "MetricData": MetricData})


def test_metrics_disabled_by_default_sends_nothing(client):
    """When METRICS_ENABLED is not 'true', no metrics are recorded or flushed."""
    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)
    try:
        client.get("/health")
        client.get("/users/9999")
        metrics.flush_metrics()
        assert fake_cw.calls == []
    finally:
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_metrics_aggregator_math_rounding_and_health_exclusion(monkeypatch, client):
    """Aggregator tracks count, 5xx errors, 5ms rounding, Values/Counts, and skips /health."""
    monkeypatch.setenv("METRICS_ENABLED", "true")
    monkeypatch.setenv("METRICS_NAMESPACE", "ShopSphere")
    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)

    try:
        metrics.record_request("/health", 200, 12.0)
        metrics.record_request("/users/login", 200, 12.0)  # rounds to 10.0
        metrics.record_request("/users/login", 200, 14.0)  # rounds to 15.0
        metrics.record_request("/users/login", 200, 13.0)  # rounds to 15.0
        metrics.record_request("/users/boom", 503, 27.0)  # rounds to 25.0

        metrics.flush_metrics()
        assert len(fake_cw.calls) == 1
        sent = fake_cw.calls[0]
        assert sent["Namespace"] == "ShopSphere"

        by_name = {m["MetricName"]: m for m in sent["MetricData"]}
        assert by_name["Requests"]["Value"] == 4.0
        assert by_name["Requests"]["Dimensions"] == [{"Name": "Service", "Value": "user-service"}]
        assert by_name["Errors5xx"]["Value"] == 1.0
        assert by_name["LatencyMs"]["Values"] == [10.0, 15.0, 25.0]
        assert by_name["LatencyMs"]["Counts"] == [1.0, 2.0, 1.0]

        # /health via TestClient is also excluded.
        client.get("/health")
        metrics.flush_metrics()
        assert len(fake_cw.calls) == 1
    finally:
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_metrics_flush_failure_does_not_raise(monkeypatch):
    """CloudWatch errors must warn and drop the batch without crashing the app."""
    monkeypatch.setenv("METRICS_ENABLED", "true")
    fake_cw = FakeCloudWatchClient(should_fail=True)
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)

    try:
        metrics.record_request("/users/me", 200, 10.0)
        metrics.flush_metrics()
    finally:
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_json_logs_include_trace_id_and_never_leak_secrets(client):
    """JSON logs contain trace_id, exclude /health access logs, and hide passwords/JWTs."""
    buf = io.StringIO()
    logging_config.setup_logging("user-service", stream=buf)
    password = "SuperSecretPassword123!"
    trace_id = "trace-user-log-1"

    try:
        reg = client.post(
            "/users/register",
            json={
                "email": "logtest@example.com",
                "full_name": "Log Test",
                "password": password,
            },
            headers={"X-Request-ID": trace_id},
        )
        assert reg.status_code == 201
        assert reg.headers["X-Request-ID"] == trace_id

        login = client.post(
            "/users/login",
            json={"email": "logtest@example.com", "password": password},
            headers={"X-Request-ID": "trace-login-2"},
        )
        assert login.status_code == 200
        token = login.json()["access_token"]

        me = client.get(
            "/users/me",
            headers={"Authorization": f"Bearer {token}", "X-Request-ID": "trace-me-3"},
        )
        assert me.status_code == 200

        # /health must not emit an access log line.
        client.get("/health", headers={"X-Request-ID": "trace-health-skip"})

        raw_logs = buf.getvalue()
        assert password not in raw_logs
        assert token not in raw_logs

        records = [json.loads(line) for line in raw_logs.strip().splitlines()]
        paths = [r.get("path") for r in records]
        assert "/health" not in paths

        register_logs = [r for r in records if r.get("path") == "/users/register"]
        assert len(register_logs) == 1
        assert register_logs[0]["service"] == "user-service"
        assert register_logs[0]["trace_id"] == trace_id
        assert register_logs[0]["method"] == "POST"
        assert register_logs[0]["status"] == 201
        assert isinstance(register_logs[0]["duration_ms"], (int, float))
    finally:
        logging_config.setup_logging("user-service")


def test_wait_for_database_fails_fast_and_logs_on_permission_error(monkeypatch):
    """Fatal MySQL permission errors (1044/1045/1049) fail immediately and log clearly."""
    from sqlalchemy.exc import OperationalError
    import main

    attempts = 0
    buf = io.StringIO()
    logging_config.setup_logging("user-service", stream=buf)

    class BrokenEngine:
        def connect(self):
            nonlocal attempts
            attempts += 1
            orig = Exception(1045, "Access denied for user 'shop'@'%'")
            raise OperationalError("SELECT 1", {}, orig)

    monkeypatch.setattr(main, "engine", BrokenEngine())
    try:
        try:
            main.wait_for_database(max_retries=5, delay_seconds=1)
            assert False, "Expected RuntimeError on MySQL permission error"
        except RuntimeError as exc:
            assert "errno=1045" in str(exc)

        assert attempts == 1
        records = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
        assert any(
            r["level"] == "ERROR" and "ensure_databases.sql" in r["message"]
            for r in records
        )
    finally:
        logging_config.setup_logging("user-service")
