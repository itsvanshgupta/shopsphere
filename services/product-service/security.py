"""Guard for product write endpoints: only trusted services may change the catalog."""

import hmac
import os

from fastapi import Header, HTTPException, status


def require_internal_key(
    x_internal_key: str | None = Header(default=None, alias="X-Internal-Key"),
) -> None:
    """Reject the request unless it carries the shared INTERNAL_API_KEY."""
    expected = os.getenv("INTERNAL_API_KEY", "")
    if (
        not expected
        or not x_internal_key
        or not hmac.compare_digest(x_internal_key.encode(), expected.encode())
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing internal API key",
        )
