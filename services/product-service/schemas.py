"""Pydantic schemas for Product Service requests and responses."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ProductCreate(BaseModel):
    """Data required to create a new product."""

    name: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="")
    category: str = Field(..., min_length=1, max_length=100)
    price: float = Field(..., gt=0, description="Price must be greater than 0")
    stock: int = Field(..., ge=0, description="Stock cannot be negative")
    image_url: str | None = Field(default=None, max_length=500)


class ProductUpdate(BaseModel):
    """Fields that can be updated on an existing product."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    category: str | None = Field(default=None, min_length=1, max_length=100)
    price: float | None = Field(default=None, gt=0, description="Price must be greater than 0")
    stock: int | None = Field(default=None, ge=0, description="Stock cannot be negative")
    image_url: str | None = Field(default=None, max_length=500)


class StockUpdate(BaseModel):
    """Request body for adjusting stock (e.g., {"change": -2})."""

    change: int


class ProductResponse(BaseModel):
    """Product details returned in API responses."""

    id: int
    external_id: str | None = None
    name: str
    description: str
    category: str
    price: float
    stock: int
    image_url: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CategoryCount(BaseModel):
    """One category name and how many products it has."""

    category: str
    count: int


class ProductListResponse(BaseModel):
    """Paginated list of products returned by GET /products."""

    items: list[ProductResponse]
    total: int
    page: int
    page_size: int
