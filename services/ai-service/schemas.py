"""Pydantic schemas for AI Service requests and responses."""

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    """Question asked by a customer about ShopSphere products or reviews."""

    question: str = Field(..., min_length=3, max_length=500)
    product_id: int | None = Field(default=None, gt=0)
    category: str | None = Field(default=None, min_length=1, max_length=100)


class ReviewSource(BaseModel):
    """Snippet of a retrieved customer review returned alongside the answer."""

    review_id: str
    product_id: int
    score: int
    text: str


class RetrievalStats(BaseModel):
    """Aggregate review metrics for the searched product or category scope."""

    review_count: int
    avg_score: float
    low_star_share: float
    matched_count: int


class AskResponse(BaseModel):
    """Structured RAG response returned by POST /ai/ask."""

    answer: str
    sentiment: str
    confidence: str
    citations: list[str] = []
    sources: list[ReviewSource]
    stats: RetrievalStats
    model: str
    latency_ms: int
    cached: bool
    degraded: bool


class CategoryStat(BaseModel):
    """Review count and average rating for one product category."""

    category: str
    review_count: int
    avg_score: float


class TopProductStat(BaseModel):
    """Review count and average rating for one top-reviewed product."""

    product_id: int
    category: str
    review_count: int
    avg_score: float
