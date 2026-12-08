"""SQLAlchemy database model for payments."""

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import DateTime, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


def _utc_now_naive() -> datetime:
    """Return current UTC time without tzinfo so MySQL DATETIME comparisons align."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Payment(Base):
    """Represents a payment attempt for an order in the 'payments' table."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    # UNIQUE ensures at most one payment record per order (idempotency guard).
    order_id: Mapped[int] = mapped_column(Integer, unique=True, index=True, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    provider_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    event_occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utc_now_naive, nullable=False
    )
