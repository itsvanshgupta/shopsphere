"""Pydantic schemas for Payment Service responses."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class PaymentResponse(BaseModel):
    """Payment record returned by GET /payments/by-order/{order_id}."""

    id: int
    order_id: int
    amount: float
    status: str
    reason: str | None = None
    provider_ref: str
    event_occurred_at: datetime
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaymentStatsResponse(BaseModel):
    """Aggregate payment metrics returned by GET /payments/stats."""

    total: int
    success_count: int
    failed_count: int
    total_amount_success: float
    avg_processing_seconds: float
