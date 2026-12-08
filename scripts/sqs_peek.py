"""Peek at (and optionally delete) messages from the ShopSphere SQS main queue or DLQ.

Examples:
    python scripts/sqs_peek.py
    python scripts/sqs_peek.py --queue dlq --max 5
    python scripts/sqs_peek.py --queue main --delete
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
    parser = argparse.ArgumentParser(description="Inspect messages in ShopSphere SQS queues.")
    parser.add_argument(
        "--queue",
        choices=["main", "dlq"],
        default="main",
        help="Which queue to inspect (default: main).",
    )
    parser.add_argument(
        "--max",
        type=int,
        default=10,
        help="Maximum number of messages to receive (default: 10).",
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Delete each message after printing it.",
    )
    return parser.parse_args()


def main() -> None:
    load_dotenv(dotenv_path=ENV_PATH)
    args = parse_args()

    if args.max <= 0:
        print("--max must be at least 1")
        sys.exit(1)

    env_var = "SQS_ORDER_CREATED_URL" if args.queue == "main" else "SQS_ORDER_CREATED_DLQ_URL"
    queue_url = os.getenv(env_var, "").strip()
    if not queue_url:
        print(f"Missing {env_var} in {ENV_PATH}")
        sys.exit(1)

    aws_region = os.getenv("AWS_REGION", "").strip() or None
    sqs = boto3.client("sqs", region_name=aws_region)

    print(f"Polling {args.queue} queue (WaitTimeSeconds=5, max={args.max}, delete={args.delete})...")

    seen_ids: set[str] = set()
    printed = 0

    while printed < args.max:
        batch_size = min(10, args.max - printed)
        receive_params = {
            "QueueUrl": queue_url,
            "MaxNumberOfMessages": batch_size,
            "WaitTimeSeconds": 5,
            "AttributeNames": ["ApproximateReceiveCount"],
            "MessageAttributeNames": ["All"],
        }
        if not args.delete:
            # Keep visibility short (5s) when peeking so messages return quickly.
            receive_params["VisibilityTimeout"] = 5

        response = sqs.receive_message(**receive_params)
        messages = response.get("Messages", [])
        if not messages:
            break

        new_in_batch = False
        for msg in messages:
            msg_id = msg["MessageId"]
            if msg_id in seen_ids:
                continue
            seen_ids.add(msg_id)
            new_in_batch = True

            receive_count = msg.get("Attributes", {}).get("ApproximateReceiveCount", "?")
            raw_body = msg.get("Body", "")
            try:
                body_obj = json.loads(raw_body)
            except json.JSONDecodeError:
                body_obj = raw_body

            output = {
                "MessageId": msg_id,
                "ApproximateReceiveCount": receive_count,
                "Body": body_obj,
            }
            print(json.dumps(output, indent=2))

            if args.delete:
                sqs.delete_message(
                    QueueUrl=queue_url,
                    ReceiptHandle=msg["ReceiptHandle"],
                )
                print(f"Deleted message {msg_id}")

            printed += 1
            if printed >= args.max:
                break

        if not new_in_batch:
            break

    print(f"Done. Printed {printed} message(s).")


if __name__ == "__main__":
    main()
