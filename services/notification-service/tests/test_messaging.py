"""SQS consumer and publisher behaviour, checked with a fake SQS client."""

import json

from consumer import SqsConsumer
import sqs_publisher


class FakeSqs:
    def __init__(self, batches=()):
        self.batches = list(batches)
        self.deleted, self.visibility, self.sent = [], [], []
        self.on_empty = lambda: None

    def receive_message(self, **kwargs):
        if not self.batches:
            self.on_empty()
            return {}
        batch = self.batches.pop(0)
        if isinstance(batch, Exception):
            raise batch
        return {"Messages": batch}

    def delete_message(self, **kwargs):
        self.deleted.append(kwargs["ReceiptHandle"])

    def change_message_visibility(self, **kwargs):
        self.visibility.append(kwargs["VisibilityTimeout"])

    def send_message(self, **kwargs):
        self.sent.append(kwargs)
        return {"MessageId": "1"}


def message(receive_count="1", body=None):
    return {
        "ReceiptHandle": "handle",
        "Attributes": {"ApproximateReceiveCount": receive_count},
        "Body": body if body is not None else json.dumps({"event_id": "e1", "trace_id": "t1"}),
    }


def make_consumer(handler, fake, url="https://queue"):
    consumer = SqsConsumer(url, handler, "test")
    consumer._sqs = fake
    return consumer


def test_message_is_deleted_only_after_success():
    fake, seen = FakeSqs(), []
    consumer = make_consumer(seen.append, fake)
    consumer._process_message(message())
    assert seen[0]["event_id"] == "e1"
    assert fake.deleted == ["handle"]
    assert consumer.processed_count == 1


def test_failures_keep_the_message_and_back_off():
    def boom(event):
        raise ValueError("handler failed")

    fake = FakeSqs()
    consumer = make_consumer(boom, fake)
    for count in ("1", "2", "3", "9", "?"):
        consumer._process_message(message(count))
    consumer._process_message(message(body="not json"))
    assert fake.deleted == []
    assert fake.visibility == [4, 8, 16, 60, 4, 4]
    assert consumer.failed_count == 6


def test_poll_loop_survives_receive_errors():
    fake = FakeSqs([RuntimeError("network"), [message()]])
    consumer = make_consumer(lambda event: None, fake)
    consumer._stop_event.wait = lambda seconds: None
    fake.on_empty = consumer._stop_event.set
    consumer._poll_loop()
    assert fake.deleted == ["handle"]


def test_start_and_stop_lifecycle():
    idle = make_consumer(lambda event: None, FakeSqs(), url="")
    idle.start()
    assert idle.running is False

    consumer = make_consumer(lambda event: None, FakeSqs())
    consumer.start()
    assert consumer.running is True
    consumer.stop()
    assert consumer.running is False


def test_publish_event_sends_envelope_with_trace_id(monkeypatch):
    fake = FakeSqs()
    monkeypatch.setattr(sqs_publisher, "_sqs_client", fake)
    sqs_publisher.publish_event("https://queue", "order.created", {"order_id": 7}, "trace-7")
    body = json.loads(fake.sent[0]["MessageBody"])
    assert body["event_type"] == "order.created"
    assert body["trace_id"] == "trace-7"
    assert body["payload"] == {"order_id": 7}
    assert body["event_id"] and body["occurred_at"]


def test_publish_event_without_queue_url_fails():
    try:
        sqs_publisher.publish_event("", "order.created", {}, "t")
    except RuntimeError as exc:
        assert "not configured" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")
