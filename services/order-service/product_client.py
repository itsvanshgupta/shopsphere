"""HTTP client for communicating with the Product Service."""

import os
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import HTTPException, status

# Load PRODUCT_SERVICE_URL from the repository root .env file when running locally.
_resolved_path = Path(__file__).resolve()
if len(_resolved_path.parents) > 2:
    ENV_PATH = _resolved_path.parents[2] / ".env"
    if ENV_PATH.is_file():
        load_dotenv(dotenv_path=ENV_PATH)

PRODUCT_SERVICE_URL = os.getenv("PRODUCT_SERVICE_URL", "http://localhost:8002").rstrip("/")
REQUEST_TIMEOUT_SECONDS = 3.0


def get_product(product_id: int) -> dict:
    """Fetch product details (including the real server-side price) from Product Service."""
    url = f"{PRODUCT_SERVICE_URL}/products/{product_id}"
    try:
        response = httpx.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Product Service is unavailable or timed out",
        ) from exc

    if response.status_code == status.HTTP_404_NOT_FOUND:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Product {product_id} not found",
        )

    if response.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unexpected error from Product Service",
        )

    return response.json()


def change_stock(product_id: int, change: int) -> dict:
    """Adjust product stock on Product Service (negative to reserve, positive to restore)."""
    url = f"{PRODUCT_SERVICE_URL}/products/{product_id}/stock"
    try:
        response = httpx.patch(
            url,
            json={"change": change},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Product Service is unavailable or timed out",
        ) from exc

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

    if response.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unexpected error from Product Service",
        )

    return response.json()
