"""Hand-written resilience helpers: CircuitBreaker and retry_with_backoff."""

from collections.abc import Callable
import logging
import math
import os
from pathlib import Path
import random
import threading
import time
from typing import TypeVar

from dotenv import load_dotenv
import httpx

# Load root .env when running locally; inside Docker, env vars are passed directly.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

DEFAULT_FAILURE_THRESHOLD = int(os.getenv("CIRCUIT_FAILURE_THRESHOLD", "5"))
DEFAULT_RECOVERY_SECONDS = int(os.getenv("CIRCUIT_RECOVERY_SECONDS", "30"))

logger = logging.getLogger("resilience")
T = TypeVar("T")


class CircuitOpenError(Exception):
    """Raised immediately when a circuit breaker is OPEN and skips the network call."""

    def __init__(self, name: str, retry_after_seconds: int):
        self.name = name
        self.retry_after_seconds = retry_after_seconds
        super().__init__(
            f"Circuit '{name}' is OPEN; retry after {retry_after_seconds}s"
        )


class UpstreamServiceError(Exception):
    """Raised when a downstream service returns an HTTP 5xx error."""

    def __init__(self, status_code: int, message: str = "Upstream 5xx error"):
        self.status_code = status_code
        super().__init__(f"{message} (status={status_code})")


def _is_dependency_failure(exc: Exception) -> bool:
    """Return True only for dependency problems (timeouts, connection errors, 5xx).

    Normal business responses like 404 (not found) or 409 (out of stock) must NOT
    trip the circuit breaker.
    """
    if isinstance(exc, (httpx.RequestError, UpstreamServiceError, TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500:
        return True
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and status_code >= 500:
        return True
    return False


class CircuitBreaker:
    """Thread-safe manual circuit breaker with CLOSED, OPEN, and HALF_OPEN states."""

    def __init__(
        self,
        name: str,
        failure_threshold: int | None = None,
        recovery_seconds: int | None = None,
    ):
        self.name = name
        self.failure_threshold = (
            failure_threshold
            if failure_threshold is not None
            else int(os.getenv("CIRCUIT_FAILURE_THRESHOLD", str(DEFAULT_FAILURE_THRESHOLD)))
        )
        self.recovery_seconds = (
            recovery_seconds
            if recovery_seconds is not None
            else int(os.getenv("CIRCUIT_RECOVERY_SECONDS", str(DEFAULT_RECOVERY_SECONDS)))
        )

        self._lock = threading.Lock()
        self._state = "CLOSED"
        self._failure_count = 0
        self._opened_at: float | None = None
        self._half_open_in_flight = False

    def _transition(self, new_state: str) -> None:
        """Update state and log every state transition (caller must hold self._lock)."""
        if self._state != new_state:
            logger.warning(
                "Circuit '%s' state change: %s -> %s",
                self.name,
                self._state,
                new_state,
            )
            self._state = new_state

    @property
    def state(self) -> str:
        """Current circuit state (CLOSED, OPEN, or HALF_OPEN)."""
        with self._lock:
            return self._state

    @property
    def seconds_until_retry(self) -> int:
        """Seconds left before an OPEN circuit allows a HALF_OPEN trial call."""
        with self._lock:
            if self._state != "OPEN" or self._opened_at is None:
                return 0
            elapsed = time.monotonic() - self._opened_at
            remaining = self.recovery_seconds - elapsed
            return max(0, math.ceil(remaining))

    def call(self, func: Callable[..., T], *args, **kwargs) -> T:
        """Run func through the circuit breaker, tracking dependency failures."""
        is_half_open_trial = False

        with self._lock:
            if self._state == "OPEN":
                elapsed = time.monotonic() - (self._opened_at or 0.0)
                if elapsed < self.recovery_seconds:
                    retry_after = max(1, math.ceil(self.recovery_seconds - elapsed))
                    raise CircuitOpenError(self.name, retry_after)
                # Recovery time passed -> move to HALF_OPEN for one trial call.
                self._transition("HALF_OPEN")
                self._half_open_in_flight = True
                is_half_open_trial = True
            elif self._state == "HALF_OPEN":
                if self._half_open_in_flight:
                    # Only ONE trial call is allowed while HALF_OPEN.
                    raise CircuitOpenError(self.name, 1)
                self._half_open_in_flight = True
                is_half_open_trial = True

        try:
            result = func(*args, **kwargs)
        except Exception as exc:
            with self._lock:
                if is_half_open_trial:
                    self._half_open_in_flight = False

                if _is_dependency_failure(exc):
                    if self._state == "HALF_OPEN":
                        self._opened_at = time.monotonic()
                        self._transition("OPEN")
                    else:
                        self._failure_count += 1
                        if self._failure_count >= self.failure_threshold:
                            self._opened_at = time.monotonic()
                            self._transition("OPEN")
                else:
                    # A 404 or 409 means the service responded normally.
                    if self._state == "HALF_OPEN":
                        self._failure_count = 0
                        self._opened_at = None
                        self._transition("CLOSED")
                    elif self._state == "CLOSED":
                        self._failure_count = 0
            raise
        except BaseException:
            with self._lock:
                if is_half_open_trial:
                    self._half_open_in_flight = False
            raise

        with self._lock:
            if is_half_open_trial:
                self._half_open_in_flight = False
            self._failure_count = 0
            self._opened_at = None
            if self._state == "HALF_OPEN":
                self._transition("CLOSED")

        return result


def retry_with_backoff(
    func: Callable[[], T],
    attempts: int = 3,
    base_delay: float = 0.2,
    max_delay: float = 2.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
) -> T:
    """Retry func with exponential backoff and random jitter.

    Random jitter spreads out retry timestamps so many clients that failed at the
    same moment do not all retry together and overload a recovering service
    (known as the thundering herd problem).
    """
    for attempt in range(attempts):
        try:
            return func()
        except retry_on as exc:
            if attempt >= attempts - 1:
                raise
            exp_delay = min(base_delay * (2 ** attempt), max_delay)
            # Equal jitter: wait between 50% and 100% of the exponential delay.
            delay = min(exp_delay * (0.5 + random.random() * 0.5), max_delay)
            logger.warning(
                "Retry %d/%d in %.2fs after error: %s",
                attempt + 1,
                attempts - 1,
                delay,
                exc,
            )
            time.sleep(delay)

    raise RuntimeError("retry_with_backoff exited unexpectedly")
