"""HTTP client for communicating with the Product Service."""

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException, status
import httpx

from resilience import (
    CircuitBreaker,
    CircuitOpenError,
    UpstreamServiceError,
    retry_with_backoff,
)

# Load PRODUCT_SERVICE_URL from the repository root .env file when running locally.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

PRODUCT_SERVICE_URL = os.getenv("PRODUCT_SERVICE_URL", "http://localhost:8002").rstrip("/")
REQUEST_TIMEOUT_SECONDS = 3.0

# Shared circuit breaker protecting calls to Product Service.
product_circuit = CircuitBreaker(name="product-service")


class ProductServiceUnavailableError(Exception):
    """Raised when Product Service is down or its circuit breaker is OPEN."""

    def __init__(self, retry_after_seconds: int):
        self.retry_after_seconds = retry_after_seconds
        super().__init__(
            f"Product service unavailable (retry after {retry_after_seconds}s)"
        )


def get_product(product_id: int) -> dict:
    """Fetch product details with 3-attempt backoff retry and circuit breaker."""
    url = f"{PRODUCT_SERVICE_URL}/products/{product_id}"

    def _fetch() -> dict:
        response = httpx.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
        if response.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Product {product_id} not found",
            )
        if response.status_code >= 500:
            raise UpstreamServiceError(
                response.status_code, "Product Service returned 5xx"
            )
        if response.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unexpected error from Product Service",
            )
        return response.json()

    try:
        return product_circuit.call(
            lambda: retry_with_backoff(
                _fetch,
                attempts=3,
                retry_on=(httpx.RequestError, UpstreamServiceError),
            )
        )
    except CircuitOpenError as exc:
        raise ProductServiceUnavailableError(exc.retry_after_seconds) from exc
    except (httpx.RequestError, UpstreamServiceError) as exc:
        retry_after = max(1, product_circuit.seconds_until_retry or 5)
        raise ProductServiceUnavailableError(retry_after) from exc


def change_stock(product_id: int, change: int) -> dict:
    """Adjust product stock on Product Service (negative to reserve, positive to restore).

    Important safety rule: we ONLY retry on httpx.ConnectError (when TCP
    connection could not be established at all). We NEVER retry after a read
    timeout or HTTP 5xx, because Product Service may have already applied the
    stock update and retrying could deduct or add stock twice.
    """
    url = f"{PRODUCT_SERVICE_URL}/products/{product_id}/stock"

    def _patch() -> dict:
        response = httpx.patch(
            url,
            json={"change": change},
            headers={"X-Internal-Key": os.getenv("INTERNAL_API_KEY", "")},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if response.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Product {product_id} not found",
            )
        if response.status_code == status.HTTP_409_CONFLICT:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient stock for product {product_id}",
            )
        if response.status_code >= 500:
            raise UpstreamServiceError(
                response.status_code, "Product Service returned 5xx"
            )
        if response.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unexpected error from Product Service",
            )
        return response.json()

    try:
        return product_circuit.call(
            lambda: retry_with_backoff(
                _patch,
                attempts=3,
                retry_on=(httpx.ConnectError,),
            )
        )
    except CircuitOpenError as exc:
        raise ProductServiceUnavailableError(exc.retry_after_seconds) from exc
    except (httpx.RequestError, UpstreamServiceError) as exc:
        retry_after = max(1, product_circuit.seconds_until_retry or 5)
        raise ProductServiceUnavailableError(retry_after) from exc
