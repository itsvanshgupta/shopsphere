"""Generate mixed HTTP traffic against ShopSphere to populate dashboards and alarms.

Usage:
    python scripts/traffic_demo.py
    python scripts/traffic_demo.py --base-url http://localhost:8080/api --minutes 5 --rps 2 --with-ai
"""

import argparse
from collections import Counter
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request

DEMO_EMAIL = "demo@example.com"
DEMO_NAME = "Demo Traffic User"
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "DemoTrafficPass123!")

AI_QUESTIONS = [
    "What do customers say about product quality and delivery?",
    "Are buyers happy with this item overall?",
    "What complaints appear most often in reviews?",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ShopSphere dashboard traffic generator.")
    parser.add_argument(
        "--base-url",
        default="http://localhost:8080/api",
        help="Gateway or service base URL (default: http://localhost:8080/api).",
    )
    parser.add_argument(
        "--minutes",
        type=float,
        default=5.0,
        help="How many minutes to run (default: 5).",
    )
    parser.add_argument(
        "--rps",
        type=float,
        default=2.0,
        help="Target requests per second, max 4 (default: 2).",
    )
    parser.add_argument(
        "--with-ai",
        action="store_true",
        help="Send one AI question every 60 seconds in addition to commerce traffic.",
    )
    args = parser.parse_args()
    if args.rps <= 0 or args.rps > 4:
        parser.error("--rps must be > 0 and <= 4 (keeps within gateway rate limits)")
    if args.minutes <= 0:
        parser.error("--minutes must be > 0")
    return args


def http_json(
    method: str,
    url: str,
    payload: dict | None = None,
    token: str | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict | list | str]:
    """Send an HTTP JSON request with stdlib urllib and return (status_code, body)."""
    headers = {"Accept": "application/json"}
    body_bytes = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body_bytes = json.dumps(payload).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = raw
        return exc.code, parsed
    except Exception as exc:
        return 0, str(exc)


def authenticate(base_url: str) -> str:
    """Register demo@example.com if missing and return a fresh JWT access token."""
    reg_code, _ = http_json(
        "POST",
        f"{base_url}/users/register",
        payload={
            "email": DEMO_EMAIL,
            "full_name": DEMO_NAME,
            "password": DEMO_PASSWORD,
        },
    )
    if reg_code not in (200, 201, 409):
        raise RuntimeError(f"Register failed for {DEMO_EMAIL} (HTTP {reg_code})")

    login_code, login_body = http_json(
        "POST",
        f"{base_url}/users/login",
        payload={"email": DEMO_EMAIL, "password": DEMO_PASSWORD},
    )
    if login_code != 200 or not isinstance(login_body, dict) or "access_token" not in login_body:
        raise RuntimeError(f"Login failed for {DEMO_EMAIL} (HTTP {login_code})")

    return login_body["access_token"]


def fetch_product_ids(base_url: str) -> list[int]:
    """Load real product IDs with available stock so demo orders succeed."""
    code, body = http_json("GET", f"{base_url}/products?page=1&page_size=20")
    if code != 200 or not isinstance(body, dict):
        return []
    items = body.get("items") or []
    in_stock = [int(p["id"]) for p in items if int(p.get("stock", 0)) > 0]
    if in_stock:
        return in_stock
    return [int(p["id"]) for p in items if "id" in p]


def main() -> None:
    args = parse_args()
    base_url = args.base_url.rstrip("/")

    print(f"Authenticating {DEMO_EMAIL} against {base_url}...")
    token = authenticate(base_url)

    product_ids = fetch_product_ids(base_url)
    if not product_ids:
        print("No products returned by /products; load products or restart product-service first.")
        sys.exit(1)

    interval = 1.0 / args.rps
    end_time = time.monotonic() + (args.minutes * 60.0)
    last_ai_ts = -60.0
    status_counts: Counter[int] = Counter()
    endpoint_counts: Counter[str] = Counter()

    print(
        f"Sending mixed traffic for {args.minutes} min at {args.rps} rps "
        f"({len(product_ids)} products found, with_ai={args.with_ai})... Press Ctrl+C to stop."
    )

    step = 0
    try:
        while time.monotonic() < end_time:
            tick_start = time.monotonic()
            pid = random.choice(product_ids)

            if args.with_ai and (tick_start - last_ai_ts) >= 60.0:
                last_ai_ts = tick_start
                code, _ = http_json(
                    "POST",
                    f"{base_url}/ai/ask",
                    payload={
                        "question": random.choice(AI_QUESTIONS),
                        "product_id": pid,
                    },
                    token=token,
                    timeout=25.0,
                )
                status_counts[code] += 1
                endpoint_counts["POST /ai/ask"] += 1
            else:
                # Cycle mix: list, detail, create order (qty 1), stats, occasional 404/409
                choice = step % 10
                if choice in (0, 5):
                    code, _ = http_json("GET", f"{base_url}/products?page=1&page_size=10")
                    endpoint_counts["GET /products"] += 1
                elif choice in (1, 6):
                    code, _ = http_json("GET", f"{base_url}/products/{pid}")
                    endpoint_counts["GET /products/{id}"] += 1
                elif choice in (2, 7):
                    code, _ = http_json(
                        "POST",
                        f"{base_url}/orders",
                        payload={"items": [{"product_id": pid, "quantity": 1}]},
                        token=token,
                    )
                    endpoint_counts["POST /orders (ok)"] += 1
                elif choice in (3, 8):
                    code, _ = http_json("GET", f"{base_url}/orders/stats")
                    endpoint_counts["GET /orders/stats"] += 1
                elif choice == 4:
                    code, _ = http_json("GET", f"{base_url}/products/999999999")
                    endpoint_counts["GET /products/missing (404)"] += 1
                else:
                    code, _ = http_json(
                        "POST",
                        f"{base_url}/orders",
                        payload={"items": [{"product_id": pid, "quantity": 999999}]},
                        token=token,
                    )
                    endpoint_counts["POST /orders (409)"] += 1

                status_counts[code] += 1
                step += 1

            elapsed = time.monotonic() - tick_start
            if elapsed < interval:
                time.sleep(interval - elapsed)
    except KeyboardInterrupt:
        print("\nInterrupted by user; printing summary...")

    total_reqs = sum(status_counts.values())
    print(f"\n=== Traffic Demo Summary ({total_reqs} requests) ===")
    print("Status codes:")
    for code, count in sorted(status_counts.items()):
        label = "network/error" if code == 0 else f"HTTP {code}"
        print(f"  {label:15s}: {count}")
    print("Endpoints:")
    for ep, count in sorted(endpoint_counts.items()):
        print(f"  {ep:30s}: {count}")


if __name__ == "__main__":
    main()
