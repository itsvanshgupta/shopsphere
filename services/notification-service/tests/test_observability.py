"""Tests for Notification Service JSON logging, SQS trace_id context, and metrics."""

import io
import json
import logging

from consumer import SqsConsumer
import logging_config
import metrics


class FakeCloudWatchClient:
    """In-memory stand-in for boto3 CloudWatch client."""

    def __init__(self, should_fail: bool = False):
        self.calls = []
        self.should_fail = should_fail

    def put_metric_data(self, Namespace, MetricData):
        if self.should_fail:
            raise RuntimeError("CloudWatch error")
        self.calls.append({"Namespace": Namespace, "MetricData": MetricData})


def test_notification_consumer_propagates_trace_id_and_excludes_health(monkeypatch, client):
    """Consumer binds trace_id into contextvar and /health produces no access logs/metrics."""
    monkeypatch.setenv("METRICS_ENABLED", "true")
    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)

    buf = io.StringIO()
    logging_config.setup_logging("notification-service", stream=buf)

    class DummySqs:
        def delete_message(self, **kwargs):
            pass

    monkeypatch.setattr("consumer.boto3.client", lambda *a, **k: DummySqs())

    def _handler(event):
        logging.getLogger("notification-service.test").info("Sending notification")

    consumer = SqsConsumer("https://sqs.example/notif", _handler, "notif-consumer")
    try:
        client.get("/health")
        metrics.flush_metrics()
        assert fake_cw.calls == []

        consumer._process_message(
            {
                "ReceiptHandle": "rh-n1",
                "Body": json.dumps({"event_id": "en1", "trace_id": "trace-notif-42"}),
                "Attributes": {"ApproximateReceiveCount": "1"},
            }
        )
        assert logging_config.get_trace_id() is None

        lines = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
        assert all(line.get("path") != "/health" for line in lines)
        assert any(line.get("trace_id") == "trace-notif-42" for line in lines)
    finally:
        logging_config.setup_logging("notification-service")
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()
