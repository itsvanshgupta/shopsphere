"""SQLAlchemy database models for AI reviews, answer cache, and daily LLM budget."""

from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


def _utc_now_naive() -> datetime:
    """Return current UTC time without tzinfo so MySQL and SQLite comparisons align."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Review(Base):
    """Customer review imported from Olist (single-product orders only)."""

    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    olist_review_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    product_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    category: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )


class AnswerCache(Base):
    """Cached RAG answers keyed by normalized question + scope (24-hour TTL)."""

    __tablename__ = "answer_cache"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    cache_key: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    answer_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utc_now_naive, nullable=False
    )


class UsageDaily(Base):
    """Tracks daily LLM API call counts to enforce AI_DAILY_BUDGET."""

    __tablename__ = "usage_daily"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
