"""Reusable AWS SQS event publisher for ShopSphere microservices."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import uuid

import boto3
from botocore.config import Config
from dotenv import load_dotenv

# Load root .env when running locally; inside Docker, env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

AWS_REGION = os.getenv("AWS_REGION", "")

# Configure automatic retries (up to 3 attempts) and short network timeouts.
_SQS_CONFIG = Config(
    retries={"max_attempts": 3, "mode": "standard"},
    connect_timeout=3,
    read_timeout=5,
)

# Create the boto3 SQS client once at startup and reuse it across requests.
# boto3 reads AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY from environment variables.
_sqs_client = boto3.client(
    "sqs",
    region_name=AWS_REGION or None,
    config=_SQS_CONFIG,
)


def publish_event(queue_url: str, event_type: str, payload: dict, trace_id: str) -> dict:
    """Publish a JSON event to the given SQS queue URL and return SQS metadata.

    Note: SQS standard queues guarantee at-least-once delivery, so a message
    may occasionally arrive twice. Downstream consumers must handle duplicates
    safely (idempotency) using the unique event_id field.
    """
    if not queue_url:
        raise RuntimeError("SQS queue URL is not configured")

    event = {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "trace_id": trace_id,
        "payload": payload,
    }

    return _sqs_client.send_message(
        QueueUrl=queue_url,
        MessageBody=json.dumps(event),
        MessageAttributes={
            "event_type": {
                "DataType": "String",
                "StringValue": event_type,
            },
            "trace_id": {
                "DataType": "String",
                "StringValue": trace_id,
            },
        },
    )
