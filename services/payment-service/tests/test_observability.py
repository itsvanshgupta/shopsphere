"""Tests for Payment Service JSON logging, SQS trace_id propagation, and CloudWatch metrics."""

import io
import json
import logging

from consumer import SqsConsumer
import logging_config
import main
import metrics


class FakeCloudWatchClient:
    """In-memory stand-in for boto3 CloudWatch client."""

    def __init__(self, should_fail: bool = False):
        self.calls = []
        self.should_fail = should_fail

    def put_metric_data(self, Namespace, MetricData):
        if self.should_fail:
            raise RuntimeError("CloudWatch failure")
        self.calls.append({"Namespace": Namespace, "MetricData": MetricData})


def test_payment_business_metrics_success_and_failed(monkeypatch):
    """handle_order_created emits PaymentsSucceeded and PaymentsFailed counters."""
    monkeypatch.setenv("METRICS_ENABLED", "true")
    monkeypatch.setenv("PAYMENT_MAX_AMOUNT", "100")
    monkeypatch.setenv("PAYMENT_FLAKY_RATE", "0")
    monkeypatch.setattr(main, "publish_event", lambda *a, **k: "msg-1")

    fake_cw = FakeCloudWatchClient()
    metrics.reset_metrics()
    metrics.set_cloudwatch_client(fake_cw)

    try:
        main.handle_order_created(
            {
                "event_id": "evt-ok",
                "event_type": "order.created",
                "trace_id": "trace-pay-1",
                "payload": {"order_id": 101, "total_amount": "50.00"},
            }
        )
        main.handle_order_created(
            {
                "event_id": "evt-fail",
                "event_type": "order.created",
                "trace_id": "trace-pay-2",
                "payload": {"order_id": 102, "total_amount": "500.00"},
            }
        )
        metrics.flush_metrics()

        assert len(fake_cw.calls) == 1
        by_name = {m["MetricName"]: m for m in fake_cw.calls[0]["MetricData"]}
        assert by_name["PaymentsSucceeded"]["Value"] == 1.0
        assert by_name["PaymentsFailed"]["Value"] == 1.0
    finally:
        metrics.set_cloudwatch_client(None)
        metrics.reset_metrics()


def test_sqs_consumer_logs_contain_trace_id_and_skip_health(monkeypatch, client):
    """Payment consumer propagates trace_id into JSON logs and /health emits no access log."""
    buf = io.StringIO()
    logging_config.setup_logging("payment-service", stream=buf)

    class DummySqs:
        def delete_message(self, **kwargs):
            pass

    monkeypatch.setattr("consumer.boto3.client", lambda *a, **k: DummySqs())

    def _handler(event):
        logging.getLogger("payment-service.test").info("Charging order")

    consumer = SqsConsumer("https://sqs.example/pay", _handler, "pay-consumer")
    try:
        client.get("/health")
        consumer._process_message(
            {
                "ReceiptHandle": "rh-pay",
                "Body": json.dumps({"event_id": "e1", "trace_id": "trace-pay-ctx"}),
                "Attributes": {"ApproximateReceiveCount": "1"},
            }
        )
        assert logging_config.get_trace_id() is None

        lines = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
        assert all(line.get("path") != "/health" for line in lines)
        assert any(line.get("trace_id") == "trace-pay-ctx" for line in lines)
    finally:
        logging_config.setup_logging("payment-service")
