"""Tests for JSON logging, SQS trace_id context propagation, and CloudWatch metrics."""

import io
import json
import logging

from consumer import SqsConsumer
import logging_config
import main
import metrics
import product_client


class FakeCloudWatchClient:
    """In-memory stand-in for boto3 CloudWatch client."""

    def __init__(self, should_fail: bool = False):
        self.calls = []
        self.should_fail = should_fail

    def put_metric_data(self, Namespace, MetricData):
        if self.should_fail:
            raise RuntimeError("CloudWatch error")
        self.calls.append({"Namespace": Namespace, "MetricData": MetricData})


def test_orders_created_business_metric_and_rounding(monkeypatch, client, make_auth_headers):
    """Successful POST /orders records Requests + OrdersCreated, never /health."""
    monkeypatch.setenv("METRICS_ENABLED", "true")
    monkeypatch.setattr(
        main,
        "get_product",
        lambda pid: {"id": pid, "name": "Mug", "price": "19.50", "stock": 10},
    )
    monkeypatch.setattr(main, "change_stock", lambda pid, chg: {"id": pid, "stock": 9})
    monkeypatch.setattr(main, "publish_event", lambda *args, **kwargs: "msg-1")

    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)

    try:
        client.get("/health")
        resp = client.post(
            "/orders",
            json={"items": [{"product_id": 1, "quantity": 1}]},
            headers={**make_auth_headers(1), "X-Request-ID": "trace-ord-1"},
        )
        assert resp.status_code == 201

        metrics.flush_metrics()
        assert len(fake_cw.calls) == 1
        by_name = {m["MetricName"]: m for m in fake_cw.calls[0]["MetricData"]}
        assert by_name["Requests"]["Value"] == 1.0
        assert by_name["OrdersCreated"]["Value"] == 1.0
        assert by_name["OrdersCreated"]["Dimensions"] == [
            {"Name": "Service", "Value": "order-service"}
        ]
    finally:
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_metrics_latency_buckets_chunked_under_150_values(monkeypatch):
    """More than 150 unique 5ms latency buckets are chunked to stay within CloudWatch's limit."""
    monkeypatch.setenv("METRICS_ENABLED", "true")
    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)

    try:
        for idx in range(165):
            metrics.record_request("/orders", 200, float(idx * 5))
        metrics.flush_metrics()

        latency_datums = [
            m for m in fake_cw.calls[0]["MetricData"] if m["MetricName"] == "LatencyMs"
        ]
        assert len(latency_datums) == 2
        assert all(len(d["Values"]) <= 150 for d in latency_datums)
    finally:
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_sqs_consumer_sets_trace_id_in_json_logs(monkeypatch):
    """While SqsConsumer processes a message, logs automatically include its trace_id."""
    buf = io.StringIO()
    logging_config.setup_logging("order-service", stream=buf)

    class DummySqs:
        def delete_message(self, **kwargs):
            pass

    monkeypatch.setattr("consumer.boto3.client", lambda *a, **k: DummySqs())

    def _handler(event):
        logging.getLogger("order-service.test").info("Handling order payment result")

    consumer = SqsConsumer("https://sqs.example/q", _handler, "test-consumer")
    try:
        consumer._process_message(
            {
                "ReceiptHandle": "rh-1",
                "Body": json.dumps(
                    {
                        "event_id": "evt-1",
                        "trace_id": "trace-sqs-999",
                        "payload": {"order_id": 1},
                    }
                ),
                "Attributes": {"ApproximateReceiveCount": "1"},
            }
        )
        # trace_id must be reset once the message finishes.
        assert logging_config.get_trace_id() is None

        lines = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
        assert any(
            line.get("trace_id") == "trace-sqs-999"
            and line.get("message") == "Handling order payment result"
            for line in lines
        )
    finally:
        logging_config.setup_logging("order-service")


def test_order_logs_never_leak_jwt_token(client, make_auth_headers):
    """Authorization Bearer tokens must never be logged by request middleware."""
    buf = io.StringIO()
    logging_config.setup_logging("order-service", stream=buf)
    headers = make_auth_headers(5)
    jwt_token = headers["Authorization"].split(" ", 1)[1]

    try:
        resp = client.get("/orders", headers={**headers, "X-Request-ID": "trace-jwt-check"})
        assert resp.status_code == 200
        raw_logs = buf.getvalue()
        assert jwt_token not in raw_logs
        assert "trace-jwt-check" in raw_logs
    finally:
        logging_config.setup_logging("order-service")
