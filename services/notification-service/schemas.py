"""Pydantic schemas for Notification Service responses."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class NotificationResponse(BaseModel):
    """Notification record returned by GET /notifications."""

    id: int
    event_id: str
    order_id: int
    user_id: int | None = None
    channel: str
    recipient: str
    subject: str
    body: str
    status: str
    trace_id: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class NotificationStatsResponse(BaseModel):
    """Aggregate notification counts returned by GET /notifications/stats."""

    total: int
    counts_by_subject_type: dict[str, int]
