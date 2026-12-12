"""FastAPI middleware for request trace_id propagation, JSON access logs, and metrics."""

import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from logging_config import get_trace_id, reset_trace_id, set_trace_id, trace_id_var
from metrics import record_request

access_logger = logging.getLogger("http.access")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Read or create X-Request-ID, keep trace_id in contextvar, log access, and record metrics."""

    async def dispatch(self, request: Request, call_next) -> Response:
        incoming_id = (request.headers.get("X-Request-ID") or "").strip()
        trace_id = incoming_id or str(uuid.uuid4())
        token = set_trace_id(trace_id)
        start = time.perf_counter()
        status_code = 500

        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = trace_id
            return response
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            path = request.url.path

            # Skip health checks so periodic probes do not flood logs or metrics.
            if path != "/health":
                record_request(path=path, status_code=status_code, duration_ms=duration_ms)
                access_logger.info(
                    "%s %s -> %s (%.2fms)",
                    request.method,
                    path,
                    status_code,
                    duration_ms,
                    extra={
                        "method": request.method,
                        "path": path,
                        "status": status_code,
                        "duration_ms": duration_ms,
                    },
                )

            reset_trace_id(token)
