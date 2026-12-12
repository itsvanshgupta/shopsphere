# Run: python -m uvicorn main:app --reload --port 8002

"""FastAPI entry point for the ShopSphere Product Service."""

from contextlib import asynccontextmanager
import logging
import os
import time

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import Base, SessionLocal, engine, get_db
from logging_config import setup_logging
from metrics import configure_metrics, start_metrics_flusher, stop_metrics_flusher
from models import Product
from request_context import RequestContextMiddleware
from schemas import (
    ProductCreate,
    ProductListResponse,
    ProductResponse,
    ProductUpdate,
    StockUpdate,
)
from seed import seed_products

setup_logging("product-service")
configure_metrics("product-service")
logger = logging.getLogger("product-service")


def wait_for_database(max_retries: int = 5, delay_seconds: int = 3) -> None:
    """Try connecting to MySQL up to max_retries times before failing."""
    for attempt in range(1, max_retries + 1):
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except SQLAlchemyError as exc:
            if attempt == max_retries:
                raise RuntimeError(
                    f"Could not connect to MySQL after {max_retries} attempts"
                ) from exc
            logger.warning(
                "MySQL not ready (attempt %s/%s). Retrying in %ss...",
                attempt,
                max_retries,
                delay_seconds,
            )
            time.sleep(delay_seconds)


def ensure_external_id_column() -> None:
    """Add external_id column if the products table was created before Day 3."""
    inspector = inspect(engine)
    columns = [col["name"] for col in inspector.get_columns("products")]
    if "external_id" not in columns:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE products "
                    "ADD COLUMN external_id VARCHAR(64) NULL UNIQUE AFTER id"
                )
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run startup checks, create tables, and seed initial sample products."""
    if os.getenv("TESTING") != "1":
        wait_for_database(max_retries=5, delay_seconds=3)
    Base.metadata.create_all(bind=engine)
    ensure_external_id_column()

    # Seed sample products once when the products table is empty (skipped during tests).
    if os.getenv("TESTING") != "1":
        db = SessionLocal()
        try:
            seed_products(db)
        finally:
            db.close()
        start_metrics_flusher()

    try:
        yield
    finally:
        if os.getenv("TESTING") != "1":
            stop_metrics_flusher()


app = FastAPI(title="ShopSphere Product Service", lifespan=lifespan)

# Development only: allow all origins so frontend/local tools can call this API easily.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestContextMiddleware)


@app.get("/health")
def health():
    """Health check endpoint used to verify the service is running."""
    return {"service": "product-service", "status": "ok"}


@app.get("/products", response_model=ProductListResponse)
def list_products(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    category: str | None = None,
    search: str | None = None,
    min_price: float | None = Query(default=None, ge=0),
    max_price: float | None = Query(default=None, ge=0),
    db: Session = Depends(get_db),
):
    """List products with optional filtering by category, name search, price, and pagination."""
    query = db.query(Product)

    if category:
        query = query.filter(Product.category == category)
    if search:
        # ilike matches product names containing the search text (case-insensitive).
        query = query.filter(Product.name.ilike(f"%{search}%"))
    if min_price is not None:
        query = query.filter(Product.price >= min_price)
    if max_price is not None:
        query = query.filter(Product.price <= max_price)

    total = query.count()
    offset = (page - 1) * page_size
    items = query.order_by(Product.id).offset(offset).limit(page_size).all()

    return ProductListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@app.get("/products/{product_id}", response_model=ProductResponse)
def get_product(product_id: int, db: Session = Depends(get_db)):
    """Fetch a single product by its ID."""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )
    return product


@app.post(
    "/products",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_product(payload: ProductCreate, db: Session = Depends(get_db)):
    """Create a new product in the catalog."""
    product = Product(
        name=payload.name,
        description=payload.description,
        category=payload.category,
        price=payload.price,
        stock=payload.stock,
        image_url=payload.image_url,
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


@app.put("/products/{product_id}", response_model=ProductResponse)
def update_product(
    product_id: int,
    payload: ProductUpdate,
    db: Session = Depends(get_db),
):
    """Update one or more fields of an existing product."""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(product, field, value)

    db.commit()
    db.refresh(product)
    return product


@app.delete("/products/{product_id}")
def delete_product(product_id: int, db: Session = Depends(get_db)):
    """Delete a product from the catalog."""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )

    db.delete(product)
    db.commit()
    return {"message": "Product deleted", "id": product_id}


@app.patch("/products/{product_id}/stock", response_model=ProductResponse)
def adjust_stock(
    product_id: int,
    payload: StockUpdate,
    db: Session = Depends(get_db),
):
    """Safely increase or decrease stock in a single atomic SQL UPDATE."""
    if payload.change == 0:
        product = db.get(Product, product_id)
        if not product:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Product not found",
            )
        return product

    # This single UPDATE checks (stock + change >= 0) inside MySQL itself,
    # preventing race conditions if two order requests arrive at the exact same time.
    stmt = (
        update(Product)
        .where(Product.id == product_id)
        .where(Product.stock + payload.change >= 0)
        .values(stock=Product.stock + payload.change)
    )
    result = db.execute(stmt)
    db.commit()

    if result.rowcount == 0:
        existing = db.get(Product, product_id)
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Product not found",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Insufficient stock",
        )

    updated_product = db.get(Product, product_id)
    db.refresh(updated_product)
    return updated_product
