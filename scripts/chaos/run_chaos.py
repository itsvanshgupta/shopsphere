"""Break the LOCAL stack on purpose and check that no order is lost.

    python scripts/chaos/run_chaos.py                 # every experiment
    python scripts/chaos/run_chaos.py --only 1 4      # selected experiments

Uses `docker compose` and your development SQS queues. Never point it at production.
Results are printed and written to docs/chaos-report.md.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request
import uuid

REPO = Path(__file__).resolve().parents[2]
BASE = "http://localhost:8080/api"
PASSWORD = "ChaosTestPass123!"


def compose(*args: str, env: dict | None = None, stdin: str | None = None) -> str:
    result = subprocess.run(
        ["docker", "compose", *args], cwd=REPO, input=stdin, text=True, capture_output=True,
        env={**os.environ, "COMPOSE_BAKE": "false", **(env or {})}, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"docker compose {' '.join(args)} failed: {result.stderr[-600:]}")
    return result.stdout


def recreate(service: str, env: dict | None = None) -> None:
    """Restart one service with extra settings (no env means back to normal)."""
    compose("up", "-d", "--wait", "--no-deps", service, env=env)


def http(method: str, path: str, body: dict | None = None, token: str = "", pace: float = 0.25):
    """Return (status, json, seconds). Paced to stay under the gateway rate limit."""
    time.sleep(pace)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=40) as reply:
            status, raw = reply.status, reply.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    except OSError:
        status, raw = 0, b""
    seconds = time.monotonic() - started
    try:
        return status, json.loads(raw), seconds
    except ValueError:
        return status, {}, seconds


def new_token() -> str:
    """A fresh user per experiment keeps the order lists separate."""
    email = f"chaos-{uuid.uuid4().hex[:12]}@example.com"
    http("POST", "/users/register", {"email": email, "full_name": "Chaos Tester", "password": PASSWORD}, pace=1)
    status, body, _ = http("POST", "/users/login", {"email": email, "password": PASSWORD}, pace=1)
    if status != 200:
        raise RuntimeError(f"login failed with HTTP {status}")
    return body["access_token"]


def cheap_product() -> dict:
    status, body, _ = http("GET", "/products?max_price=100&page_size=50")
    if status != 200:
        raise RuntimeError(f"cannot list products (HTTP {status})")
    return max(body["items"], key=lambda item: item["stock"])


def place_orders(token: str, total: int) -> int:
    product_id = cheap_product()["id"]
    placed = 0
    for _ in range(total):
        status, _, _ = http("POST", "/orders", {"items": [{"product_id": product_id, "quantity": 1}]}, token)
        placed += status == 201
    return placed


def statuses(token: str) -> dict:
    status, body, _ = http("GET", "/orders?page_size=50", token=token)
    found: dict[str, int] = {}
    for order in body.get("items", []) if status == 200 else []:
        found[order["status"]] = found.get(order["status"], 0) + 1
    return found


def wait_until(check, timeout: float = 240.0, every: float = 3.0) -> float | None:
    """Seconds until check() is true, or None if it never was."""
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        if check():
            return round(time.monotonic() - started, 1)
        time.sleep(every)
    return None


def all_paid(token: str, total: int) -> float | None:
    return wait_until(lambda: statuses(token).get("PAID", 0) == total)


def queue_depth(queue_url: str) -> int:
    code = (
        "import boto3,os,sys;q=boto3.client('sqs',region_name=os.environ['AWS_REGION']);"
        "a=q.get_queue_attributes(QueueUrl=sys.argv[1],AttributeNames=['ApproximateNumberOfMessages'])"
        "['Attributes'];print(a['ApproximateNumberOfMessages'])"
    )
    return int(compose("exec", "-T", "payment-service", "python", "-c", code, queue_url).strip())


def redrive(dlq_url: str, main_url: str) -> int:
    """Move order events from the dead-letter queue back to the main queue.

    Messages that are not valid events (old manual test messages) stay where they are.
    """
    code = """
import boto3, json, os, sys
q = boto3.client('sqs', region_name=os.environ['AWS_REGION'])
moved = 0
while True:
    batch = q.receive_message(QueueUrl=sys.argv[1], MaxNumberOfMessages=10, WaitTimeSeconds=5).get('Messages', [])
    if not batch:
        break
    for m in batch:
        try:
            json.loads(m['Body'])['event_type']
        except (ValueError, KeyError, TypeError):
            continue
        q.send_message(QueueUrl=sys.argv[2], MessageBody=m['Body'])
        q.delete_message(QueueUrl=sys.argv[1], ReceiptHandle=m['ReceiptHandle'])
        moved += 1
print(moved)
"""
    return int(compose("exec", "-T", "payment-service", "python", "-c", code, dlq_url, main_url).strip())


def env_value(name: str) -> str:
    for line in (REPO / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError(f"{name} is missing from .env")


# --- Experiments: each returns (passed, list of observations) ------------------------

def stop_payment_service():
    token = new_token()
    compose("stop", "payment-service")
    try:
        placed = place_orders(token, 30)
        waiting = statuses(token)
    finally:
        compose("start", "payment-service")
    recovery = all_paid(token, placed)
    return placed == 30 and recovery is not None, [
        f"Orders accepted while payment-service was stopped: {placed}/30",
        f"Status while stopped: {waiting}",
        f"All {placed} orders PAID {recovery} s after restart" if recovery is not None else f"Unpaid: {statuses(token)}",
        f"Orders lost: {placed - statuses(token).get('PAID', 0)}",
    ]


def pause_product_service():
    token = new_token()
    product_id = cheap_product()["id"]
    order = {"items": [{"product_id": product_id, "quantity": 1}]}
    compose("pause", "product-service")
    try:
        calls = [http("POST", "/orders", order, token) for _ in range(8)]
        _, health, _ = http("GET", "/health/order")
    finally:
        compose("unpause", "product-service")
    recovery = wait_until(lambda: http("POST", "/orders", order, token)[0] == 201, timeout=90)
    codes = [status for status, _, _ in calls]
    times = [round(seconds, 2) for _, _, seconds in calls]
    opened = health.get("product_circuit", {}).get("state") == "OPEN"
    return opened and recovery is not None and set(codes) == {503}, [
        f"HTTP codes while paused: {codes}",
        f"Response times (s): {times}",
        f"Circuit state after the calls: {health.get('product_circuit')}",
        f"First successful order {recovery} s after unpause",
    ]


def payment_fails_randomly():
    token = new_token()
    recreate("payment-service", {"PAYMENT_FLAKY_RATE": "0.3"})
    try:
        placed = place_orders(token, 20)
        recovery = all_paid(token, placed)
        failures = compose("logs", "payment-service").count("SIMULATED FAILURE")
        final = statuses(token)
    finally:
        recreate("payment-service")
    return placed == 20 and recovery is not None, [
        "30% of payment attempts raise a simulated gateway timeout",
        f"Simulated failures seen in logs: {failures}",
        f"Final statuses: {final} (all paid after {recovery} s more)",
    ]


def poison_messages_and_redrive():
    main_url, dlq_url = env_value("SQS_ORDER_CREATED_URL"), env_value("SQS_ORDER_CREATED_DLQ_URL")
    token = new_token()
    already_parked = queue_depth(dlq_url)
    recreate("payment-service", {"PAYMENT_FLAKY_RATE": "1"})
    try:
        placed = place_orders(token, 5)
        parked = wait_until(lambda: queue_depth(dlq_url) >= already_parked + placed, timeout=300, every=5)
        before = statuses(token)
    finally:
        recreate("payment-service")
    moved = 0

    def redrive_and_check() -> bool:
        # A queue's message count is approximate, so late arrivals are redriven too.
        nonlocal moved
        moved += redrive(dlq_url, main_url)
        return statuses(token).get("PAID", 0) == placed

    recovery = wait_until(redrive_and_check)
    return placed == 5 and parked is not None and recovery is not None, [
        f"{placed} orders placed while every payment attempt failed",
        f"Messages reached the dead-letter queue after {parked} s (status then: {before})",
        f"Messages moved back with redrive: {moved}",
        f"All orders PAID {recovery} s after redrive",
    ]


def queue_unreachable():
    token = new_token()
    product = cheap_product()
    bad_url = env_value("SQS_ORDER_CREATED_URL") + "-does-not-exist"
    recreate("order-service", {"SQS_ORDER_CREATED_URL": bad_url})
    try:
        status, body, seconds = http("POST", "/orders", {"items": [{"product_id": product["id"], "quantity": 2}]}, token)
        final = statuses(token)
    finally:
        recreate("order-service")
    _, after, _ = http("GET", f"/products/{product['id']}")
    return status == 503 and final == {"CANCELLED": 1} and after["stock"] == product["stock"], [
        f"Order request returned HTTP {status} in {seconds:.1f} s: {body.get('detail')}",
        f"Order status: {final}",
        f"Stock before {product['stock']}, after {after['stock']}",
    ]


def restart_mysql():
    token = new_token()
    compose("stop", "mysql")
    try:
        during, _, _ = http("GET", "/products?page_size=1")
    finally:
        compose("start", "mysql")
    recovery = wait_until(lambda: http("GET", "/products?page_size=1")[0] == 200, timeout=120, every=1)
    placed = place_orders(token, 3)
    paid = all_paid(token, placed)
    return recovery is not None and placed == 3 and paid is not None, [
        f"Catalog request while MySQL was stopped: HTTP {during}",
        f"Catalog answered again {recovery} s after MySQL started",
        f"New orders paid: {statuses(token)}",
    ]


def stop_ai_service():
    token = new_token()
    compose("stop", "ai-service")
    try:
        ai_status, ai_body, _ = http("POST", "/ai/ask", {"question": "Is delivery on time?"}, token, pace=1.5)
        placed = place_orders(token, 3)
        paid = all_paid(token, placed)
    finally:
        compose("start", "ai-service")
    return ai_status == 503 and placed == 3 and paid is not None, [
        f"/api/ai while stopped: HTTP {ai_status} {ai_body}",
        f"Shop kept working: {placed} orders placed and paid",
    ]


EXPERIMENTS = [
    ("Payment service stopped during 30 orders", "Orders wait in SQS and all get paid after restart.", stop_payment_service),
    ("Product service frozen", "The circuit breaker opens and order calls fail fast with 503.", pause_product_service),
    ("30% random payment failures", "SQS retries until every order is paid.", payment_fails_randomly),
    ("Poison messages and redrive", "Messages land in the DLQ and complete after redrive.", poison_messages_and_redrive),
    ("Order queue unreachable", "The order is cancelled cleanly and stock is restored.", queue_unreachable),
    ("MySQL restarted", "Services reconnect without being restarted.", restart_mysql),
    ("AI service stopped", "The shop keeps working and /api/ai returns a JSON 503.", stop_ai_service),
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", type=int, help="experiment numbers, starting at 1")
    args = parser.parse_args()

    started = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    report = ["# Chaos test report", "", f"Run: {started}, local Docker stack with real AWS SQS development queues.", ""]
    failed = []
    for number, (title, hypothesis, experiment) in enumerate(EXPERIMENTS, start=1):
        if args.only and number not in args.only:
            continue
        print(f"\n=== {number}. {title} ===", flush=True)
        try:
            passed, notes = experiment()
        except Exception as error:  # report it and continue with the next experiment
            passed, notes = False, [f"Experiment crashed: {error}"]
        for note in notes:
            print("  " + note, flush=True)
        print("  RESULT:", "PASS" if passed else "FAIL", flush=True)
        if not passed:
            failed.append(number)
        report += [f"## {number}. {title}", "", f"**Hypothesis:** {hypothesis}", "",
                   *[f"- {note}" for note in notes], "", f"**Result:** {'PASS' if passed else 'FAIL'}", ""]

    report += ["## Not covered here", "",
               "The bad-deploy rollback drill needs the EC2 server, so it has not been run.", ""]
    if not args.only:
        (REPO / "docs" / "chaos-report.md").write_text("\n".join(report), encoding="utf-8")
    print("\nFailed experiments:", failed or "none")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
