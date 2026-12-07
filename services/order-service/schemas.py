"""Pydantic schemas for Order Service requests and responses."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class OrderItemCreate(BaseModel):
    """A product and quantity requested by the customer."""

    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0)


class OrderCreate(BaseModel):
    """Request body for placing a new order."""

    items: list[OrderItemCreate] = Field(..., min_length=1)


class OrderItemResponse(BaseModel):
    """One line item returned as part of an order."""

    id: int
    product_id: int
    quantity: int
    unit_price: float
    freight_value: float

    model_config = ConfigDict(from_attributes=True)


class OrderResponse(BaseModel):
    """Full order details including all line items."""

    id: int
    olist_order_id: str | None = None
    user_id: int | None = None
    customer_ref: str | None = None
    status: str
    total_amount: float
    created_at: datetime
    items: list[OrderItemResponse] = []

    model_config = ConfigDict(from_attributes=True)


class OrderListResponse(BaseModel):
    """Paginated list of orders for the logged-in user."""

    items: list[OrderResponse]
    total: int
    page: int
    page_size: int


class MonthlyOrderStat(BaseModel):
    """Order count for one calendar month (YYYY-MM)."""

    month: str
    orders: int


class OrderStatsResponse(BaseModel):
    """Aggregate order and revenue statistics across the orders table."""

    total_orders: int
    total_revenue: float
    orders_by_status: dict[str, int]
    orders_per_month: list[MonthlyOrderStat]
