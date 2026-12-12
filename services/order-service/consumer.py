"""Reusable background AWS SQS consumer using long polling."""

from collections.abc import Callable
import json
import logging
import os
from pathlib import Path
import threading

import boto3
from botocore.config import Config
from dotenv import load_dotenv

from request_context import reset_trace_id, set_trace_id

# Load root .env when running locally; inside Docker, env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

AWS_REGION = os.getenv("AWS_REGION", "")

# Use the same retry and connect_timeout Config pattern as sqs_publisher.py.
# read_timeout=25 allows 20-second SQS long polling to complete without timing out early.
_SQS_CONFIG = Config(
    retries={"max_attempts": 3, "mode": "standard"},
    connect_timeout=3,
    read_timeout=25,
)


class SqsConsumer:
    """Polls an SQS queue in a background thread and passes messages to a handler."""

    def __init__(self, queue_url: str, handler: Callable[[dict], None], name: str):
        self.queue_url = (queue_url or "").strip()
        self.handler = handler
        self.name = name
        self.logger = logging.getLogger(f"sqs-consumer.{name}")

        self.processed_count = 0
        self.failed_count = 0
        self.running = False

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._sqs = boto3.client(
            "sqs",
            region_name=AWS_REGION or None,
            config=_SQS_CONFIG,
        )

    def start(self) -> None:
        """Start the consumer polling loop in a background daemon thread."""
        if not self.queue_url:
            self.logger.warning(
                "SQS consumer '%s' skipped: queue URL is not configured", self.name
            )
            return

        if self._thread is not None and self._thread.is_alive():
            return

        self._stop_event.clear()
        self.running = True
        self._thread = threading.Thread(
            target=self._poll_loop,
            name=f"sqs-consumer-{self.name}",
            daemon=True,
        )
        self._thread.start()
        self.logger.info("SQS consumer '%s' started", self.name)

    def stop(self) -> None:
        """Signal the background polling thread to stop cleanly."""
        self.running = False
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2)
        self.logger.info("SQS consumer '%s' stopped", self.name)

    def _poll_loop(self) -> None:
        """Continuously long-poll SQS until stop() is called."""
        while not self._stop_event.is_set():
            try:
                response = self._sqs.receive_message(
                    QueueUrl=self.queue_url,
                    MaxNumberOfMessages=5,
                    WaitTimeSeconds=20,
                    AttributeNames=["ApproximateReceiveCount"],
                    MessageAttributeNames=["All"],
                )
            except Exception:
                self.logger.exception(
                    "Error polling SQS queue in consumer '%s'; retrying in 5s",
                    self.name,
                )
                self._stop_event.wait(5)
                continue

            for msg in response.get("Messages", []):
                if self._stop_event.is_set():
                    break
                self._process_message(msg)

    def _process_message(self, msg: dict) -> None:
        """Parse one SQS message, run the handler, and delete only on success."""
        receive_count = msg.get("Attributes", {}).get("ApproximateReceiveCount", "?")
        event_id = "unknown"
        trace_id = "unknown"
        ctx_token = None

        try:
            body = json.loads(msg.get("Body", ""))
            event_id = body.get("event_id", "unknown")
            raw_trace_id = body.get("trace_id")
            if raw_trace_id:
                trace_id = str(raw_trace_id)
                ctx_token = set_trace_id(trace_id)

            self.handler(body)

            # Delete ONLY after the handler finishes with no exception.
            self._sqs.delete_message(
                QueueUrl=self.queue_url,
                ReceiptHandle=msg["ReceiptHandle"],
            )
            self.processed_count += 1
        except Exception:
            # Do NOT delete on error so SQS retries and eventually moves to the DLQ.
            self.failed_count += 1
            self.logger.exception(
                "Consumer '%s' failed handling message "
                "(event_id=%s, trace_id=%s, receive_count=%s)",
                self.name,
                event_id,
                trace_id,
                receive_count,
            )

            # Set exponential backoff visibility timeout: 4s, 8s, 16s... capped at 60s.
            try:
                count_int = max(1, int(receive_count))
            except (TypeError, ValueError):
                count_int = 1
            delay = min((2 ** count_int) * 2, 60)

            try:
                self._sqs.change_message_visibility(
                    QueueUrl=self.queue_url,
                    ReceiptHandle=msg["ReceiptHandle"],
                    VisibilityTimeout=delay,
                )
                self.logger.info(
                    "Consumer '%s' set visibility timeout to %ss for retry "
                    "(event_id=%s, receive_count=%s)",
                    self.name,
                    delay,
                    event_id,
                    count_int,
                )
            except Exception:
                self.logger.exception(
                    "Consumer '%s' failed to update visibility timeout (event_id=%s)",
                    self.name,
                    event_id,
                )
        finally:
            if ctx_token is not None:
                reset_trace_id(ctx_token)
