"""Tests for JSON structured logging, X-Request-ID tracing, and CloudWatch metrics."""

import io
import json

import logging_config
import metrics


class FakeCloudWatchClient:
    """In-memory stand-in for boto3 CloudWatch client."""

    def __init__(self, should_fail: bool = False):
        self.calls = []
        self.should_fail = should_fail

    def put_metric_data(self, Namespace, MetricData):
        if self.should_fail:
            raise RuntimeError("CloudWatch unreachable")
        self.calls.append({"Namespace": Namespace, "MetricData": MetricData})


def test_metrics_disabled_by_default(client):
    """Metrics stay silent when METRICS_ENABLED is not 'true'."""
    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)
    try:
        client.get("/products")
        metrics.flush_metrics()
        assert fake_cw.calls == []
    finally:
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_metrics_enabled_records_requests_and_skips_health(monkeypatch, client):
    """Middleware records non-/health routes with 5ms rounding and skips /health."""
    monkeypatch.setenv("METRICS_ENABLED", "true")
    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)

    try:
        client.get("/health")
        client.get("/products")
        metrics.flush_metrics()

        assert len(fake_cw.calls) == 1
        by_name = {m["MetricName"]: m for m in fake_cw.calls[0]["MetricData"]}
        assert by_name["Requests"]["Value"] == 1.0
        assert by_name["Errors5xx"]["Value"] == 0.0
        assert by_name["Requests"]["Dimensions"] == [
            {"Name": "Service", "Value": "product-service"}
        ]
    finally:
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_json_logs_include_trace_id_and_skip_health(client):
    """Access logs are single-line JSON with trace_id while /health stays quiet."""
    buf = io.StringIO()
    logging_config.setup_logging("product-service", stream=buf)
    try:
        client.get("/health", headers={"X-Request-ID": "trace-skip"})
        resp = client.get("/products", headers={"X-Request-ID": "trace-prod-9"})
        assert resp.status_code == 200
        assert resp.headers["X-Request-ID"] == "trace-prod-9"

        lines = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
        assert all(entry.get("path") != "/health" for entry in lines)
        assert any(
            entry.get("path") == "/products"
            and entry.get("trace_id") == "trace-prod-9"
            and entry.get("service") == "product-service"
            for entry in lines
        )
    finally:
        logging_config.setup_logging("product-service")
