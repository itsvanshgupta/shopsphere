"""In-memory per-minute CloudWatch metrics aggregator.

Disabled by default (METRICS_ENABLED != "true") so local runs and tests never hit AWS.
Flushes aggregated counts and 5ms-rounded latency histograms every 60 seconds and on shutdown.
"""

from collections import defaultdict
from datetime import datetime, timezone
import logging
import os
import threading

import boto3
from botocore.config import Config

logger = logging.getLogger("metrics")

FLUSH_INTERVAL_SECONDS = 60
MAX_LATENCY_VALUES_PER_DATUM = 150

# Short timeouts and max_attempts=1 (no retries) so metric flushes never stall shutdown.
_CW_CONFIG = Config(
    retries={"max_attempts": 1, "mode": "standard"},
    connect_timeout=2,
    read_timeout=2,
)


def is_metrics_enabled() -> bool:
    """Return True only when METRICS_ENABLED is explicitly set to 'true'."""
    return os.getenv("METRICS_ENABLED", "false").strip().lower() == "true"


def round_latency_ms(duration_ms: float) -> float:
    """Round latency to the nearest 5 ms to keep CloudWatch Values compact."""
    clamped = max(0.0, float(duration_ms))
    return float(round(clamped / 5.0) * 5)


class MetricsAggregator:
    """Thread-safe per-minute aggregator that flushes metrics to AWS CloudWatch."""

    def __init__(self, service_name: str, flush_interval: int = FLUSH_INTERVAL_SECONDS):
        self.service_name = service_name
        self.flush_interval = flush_interval
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._client = None

        self._requests = 0
        self._errors_5xx = 0
        self._latency_counts: dict[float, int] = defaultdict(int)
        self._business_counts: dict[str, int] = defaultdict(int)

    def configure(self, service_name: str) -> None:
        """Set the Service dimension name reported to CloudWatch."""
        self.service_name = service_name

    def set_client(self, client) -> None:
        """Inject a CloudWatch client (used in unit tests to supply a fake client)."""
        self._client = client

    def reset(self) -> None:
        """Clear all buffered metrics without sending them (helper for unit tests)."""
        with self._lock:
            self._requests = 0
            self._errors_5xx = 0
            self._latency_counts.clear()
            self._business_counts.clear()

    def _get_client(self):
        if self._client is None:
            region = os.getenv("AWS_REGION", "").strip() or None
            self._client = boto3.client("cloudwatch", region_name=region, config=_CW_CONFIG)
        return self._client

    def record_request(self, path: str, status_code: int, duration_ms: float) -> None:
        """Record one HTTP request unless disabled or targeting /health."""
        if not is_metrics_enabled() or path == "/health":
            return

        bucket = round_latency_ms(duration_ms)
        with self._lock:
            self._requests += 1
            if status_code >= 500:
                self._errors_5xx += 1
            self._latency_counts[bucket] += 1

    def record_business(self, metric_name: str, count: int = 1) -> None:
        """Increment a named business counter (e.g., OrdersCreated)."""
        if not is_metrics_enabled():
            return
        with self._lock:
            self._business_counts[metric_name] += count

    def build_metric_data(self) -> list[dict]:
        """Drain buffered counts into CloudWatch PutMetricData entries."""
        with self._lock:
            requests = self._requests
            errors_5xx = self._errors_5xx
            latency_snapshot = dict(self._latency_counts)
            business_snapshot = dict(self._business_counts)

            self._requests = 0
            self._errors_5xx = 0
            self._latency_counts.clear()
            self._business_counts.clear()

        if requests == 0 and not business_snapshot:
            return []

        now = datetime.now(timezone.utc)
        dimensions = [{"Name": "Service", "Value": self.service_name}]
        metric_data: list[dict] = []

        if requests > 0:
            metric_data.append(
                {
                    "MetricName": "Requests",
                    "Dimensions": dimensions,
                    "Timestamp": now,
                    "Value": float(requests),
                    "Unit": "Count",
                }
            )
            metric_data.append(
                {
                    "MetricName": "Errors5xx",
                    "Dimensions": dimensions,
                    "Timestamp": now,
                    "Value": float(errors_5xx),
                    "Unit": "Count",
                }
            )
            sorted_buckets = sorted(latency_snapshot.items())
            for idx in range(0, len(sorted_buckets), MAX_LATENCY_VALUES_PER_DATUM):
                chunk = sorted_buckets[idx : idx + MAX_LATENCY_VALUES_PER_DATUM]
                metric_data.append(
                    {
                        "MetricName": "LatencyMs",
                        "Dimensions": dimensions,
                        "Timestamp": now,
                        "Values": [float(val) for val, _ in chunk],
                        "Counts": [float(cnt) for _, cnt in chunk],
                        "Unit": "Milliseconds",
                    }
                )

        for name, total in sorted(business_snapshot.items()):
            metric_data.append(
                {
                    "MetricName": name,
                    "Dimensions": dimensions,
                    "Timestamp": now,
                    "Value": float(total),
                    "Unit": "Count",
                }
            )

        return metric_data

    def flush(self) -> None:
        """Send buffered metrics to CloudWatch; drop batch and warn on error."""
        if not is_metrics_enabled():
            return

        metric_data = self.build_metric_data()
        if not metric_data:
            return

        namespace = os.getenv("METRICS_NAMESPACE", "ShopSphere").strip() or "ShopSphere"
        try:
            client = self._get_client()
            client.put_metric_data(Namespace=namespace, MetricData=metric_data)
        except Exception as exc:
            logger.warning("Failed to flush CloudWatch metrics; dropping batch (%s)", exc)

    def _flush_loop(self) -> None:
        while not self._stop_event.wait(self.flush_interval):
            self.flush()

    def start_flusher(self) -> None:
        """Start the 60-second background flush thread when metrics are enabled."""
        if not is_metrics_enabled():
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._flush_loop,
            name=f"metrics-flusher-{self.service_name}",
            daemon=True,
        )
        self._thread.start()

    def stop_flusher(self) -> None:
        """Stop the background thread and flush remaining metrics on shutdown."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2)
        if is_metrics_enabled():
            self.flush()


aggregator = MetricsAggregator(service_name="notification-service")


def configure_metrics(service_name: str) -> None:
    """Configure the module-level metrics aggregator for this service."""
    aggregator.configure(service_name)


def record_request(path: str, status_code: int, duration_ms: float) -> None:
    """Record one HTTP request into the service aggregator."""
    aggregator.record_request(path, status_code, duration_ms)


def record_business_metric(metric_name: str, count: int = 1) -> None:
    """Record a service-specific business metric counter."""
    aggregator.record_business(metric_name, count=count)


def flush_metrics() -> None:
    """Flush buffered metrics immediately."""
    aggregator.flush()


def start_metrics_flusher() -> None:
    """Start periodic metric flushing when METRICS_ENABLED=true."""
    aggregator.start_flusher()


def stop_metrics_flusher() -> None:
    """Stop periodic flushing and push any remaining metrics."""
    aggregator.stop_flusher()


def set_cloudwatch_client(client) -> None:
    """Inject a fake or custom CloudWatch client for testing."""
    aggregator.set_client(client)


def reset_metrics() -> None:
    """Reset buffered metrics state for tests."""
    aggregator.reset()
