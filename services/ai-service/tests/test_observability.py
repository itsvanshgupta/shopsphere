"""Tests for AI Service JSON logging, trace_id propagation, and CloudWatch metrics."""

import io
import json

from llm_client import LLMUnavailableError
import logging_config
import metrics
from models import Review


class FakeCloudWatchClient:
    """In-memory stand-in for boto3 CloudWatch client."""

    def __init__(self, should_fail: bool = False):
        self.calls = []
        self.should_fail = should_fail

    def put_metric_data(self, Namespace, MetricData):
        if self.should_fail:
            raise RuntimeError("CloudWatch error")
        self.calls.append({"Namespace": Namespace, "MetricData": MetricData})


def test_ai_business_metrics_and_no_secret_logs(monkeypatch, client, db_session, make_auth_headers):
    """AI service tracks AiAnswers/AiDegraded and never logs JWTs or LLM API keys."""
    monkeypatch.setenv("METRICS_ENABLED", "true")
    monkeypatch.setenv("LLM_API_KEY", "secret-llm-key-value-999")
    db_session.add(
        Review(
            olist_review_id="rev-obs-1",
            product_id=10,
            category="electronics",
            score=5,
            title="Otimo",
            comment="Produto excelente e entrega rapida.",
        )
    )
    db_session.commit()

    def _fail_llm(*args, **kwargs):
        raise LLMUnavailableError("simulated outage")

    monkeypatch.setattr("llm_client.generate_json", _fail_llm)

    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)
    buf = io.StringIO()
    logging_config.setup_logging("ai-service", stream=buf)

    headers = make_auth_headers(7)
    jwt_token = headers["Authorization"].split(" ", 1)[1]

    try:
        client.get("/health")
        resp = client.post(
            "/ai/ask",
            json={"question": "How is the product delivery?", "product_id": 10},
            headers={**headers, "X-Request-ID": "trace-ai-55"},
        )
        assert resp.status_code == 200
        assert resp.json()["degraded"] is True
        assert resp.headers["X-Request-ID"] == "trace-ai-55"

        metrics.flush_metrics()
        assert len(fake_cw.calls) == 1
        by_name = {m["MetricName"]: m for m in fake_cw.calls[0]["MetricData"]}
        assert by_name["Requests"]["Value"] == 1.0
        assert by_name["AiAnswers"]["Value"] == 1.0
        assert by_name["AiDegraded"]["Value"] == 1.0

        raw_logs = buf.getvalue()
        assert "secret-llm-key-value-999" not in raw_logs
        assert jwt_token not in raw_logs
        lines = [json.loads(line) for line in raw_logs.strip().splitlines()]
        assert any(
            line.get("path") == "/ai/ask" and line.get("trace_id") == "trace-ai-55"
            for line in lines
        )
    finally:
        logging_config.setup_logging("ai-service")
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_wait_for_database_fails_fast_and_logs_on_permission_error(monkeypatch):
    """Fatal MySQL permission errors (1044/1045/1049) fail immediately and log clearly."""
    from sqlalchemy.exc import OperationalError
    import main

    attempts = 0
    buf = io.StringIO()
    logging_config.setup_logging("ai-service", stream=buf)

    class BrokenEngine:
        def connect(self):
            nonlocal attempts
            attempts += 1
            orig = Exception(1044, "Access denied for user 'shop'@'%' to database 'aidb'")
            raise OperationalError("SELECT 1", {}, orig)

    monkeypatch.setattr(main, "engine", BrokenEngine())
    try:
        try:
            main.wait_for_database(max_retries=5, delay_seconds=1)
            assert False, "Expected RuntimeError on MySQL permission error"
        except RuntimeError as exc:
            assert "errno=1044" in str(exc)

        assert attempts == 1
        records = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
        assert any(
            r["level"] == "ERROR" and "ensure_databases.sql" in r["message"]
            for r in records
        )
    finally:
        logging_config.setup_logging("ai-service")
