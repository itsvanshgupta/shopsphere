"""Demo SQS consumer showing normal processing (--mode ok) and DLQ retries (--mode fail).

Examples:
    python scripts/sqs_consumer_demo.py --mode ok
    python scripts/sqs_consumer_demo.py --mode fail
"""

import argparse
import json
import os
from pathlib import Path
import sys

import boto3
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = REPO_ROOT / ".env"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Demo consumer for ShopSphere SQS main queue.")
    parser.add_argument(
        "--mode",
        choices=["ok", "fail"],
        required=True,
        help="ok: delete after processing; fail: simulate failure so SQS retries and moves to DLQ.",
    )
    return parser.parse_args()


def extract_order_id(raw_body: str) -> str:
    """Safely read payload.order_id from the SQS JSON message body."""
    try:
        data = json.loads(raw_body)
        order_id = data.get("payload", {}).get("order_id")
        return str(order_id) if order_id is not None else "unknown"
    except (json.JSONDecodeError, AttributeError):
        return "unknown"


def main() -> None:
    load_dotenv(dotenv_path=ENV_PATH)
    args = parse_args()

    queue_url = os.getenv("SQS_ORDER_CREATED_URL", "").strip()
    if not queue_url:
        print(f"Missing SQS_ORDER_CREATED_URL in {ENV_PATH}")
        sys.exit(1)

    aws_region = os.getenv("AWS_REGION", "").strip() or None
    sqs = boto3.client("sqs", region_name=aws_region)

    print(f"Starting SQS consumer demo in '{args.mode}' mode. Press Ctrl+C to stop.")

    try:
        while True:
            response = sqs.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=1,
                WaitTimeSeconds=10,
                AttributeNames=["ApproximateReceiveCount"],
            )
            messages = response.get("Messages", [])
            if not messages:
                continue

            for msg in messages:
                msg_id = msg["MessageId"]
                receipt_handle = msg["ReceiptHandle"]
                receive_count = msg.get("Attributes", {}).get("ApproximateReceiveCount", "?")
                order_id = extract_order_id(msg.get("Body", ""))

                print(
                    f"Received message_id={msg_id} | "
                    f"order_id={order_id} | "
                    f"ApproximateReceiveCount={receive_count}"
                )

                if args.mode == "ok":
                    print("processed")
                    sqs.delete_message(
                        QueueUrl=queue_url,
                        ReceiptHandle=receipt_handle,
                    )
                else:
                    # Simulate a consumer crash: do not delete, and shorten visibility to 5s
                    # so SQS retries quickly until maxReceiveCount moves it to the DLQ.
                    print("simulated failure, not deleting")
                    sqs.change_message_visibility(
                        QueueUrl=queue_url,
                        ReceiptHandle=receipt_handle,
                        VisibilityTimeout=5,
                    )
    except KeyboardInterrupt:
        print("\nConsumer stopped.")


if __name__ == "__main__":
    main()
