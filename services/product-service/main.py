# Run: python -m uvicorn main:app --reload --port 8002

"""FastAPI entry point for the ShopSphere Product Service."""

from contextlib import asynccontextmanager
import logging
import os
import time
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, status, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, inspect, text, update
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from database import Base, SessionLocal, engine, get_db
from logging_config import setup_logging
from metrics import configure_metrics, start_metrics_flusher, stop_metrics_flusher
from models import Product
from request_context import RequestContextMiddleware
from schemas import (
    CategoryCount,
    ProductCreate,
    ProductListResponse,
    ProductResponse,
    ProductUpdate,
    StockUpdate,
)
from security import require_internal_key
from seed import seed_products

setup_logging("product-service")
configure_metrics("product-service")
logger = logging.getLogger("product-service")


# MySQL errnos 1044/1045 (access denied) and 1049 (unknown DB) are fatal config errors;
# retrying will not fix missing grants, so log clearly and stop instead of looping.
FATAL_MYSQL_ERRNOS = {1044, 1045, 1049}


def wait_for_database(max_retries: int = 5, delay_seconds: int = 3) -> None:
    """Try connecting to MySQL up to max_retries times before failing."""
    for attempt in range(1, max_retries + 1):
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except SQLAlchemyError as exc:
            orig = getattr(exc, "orig", None)
            errno = orig.args[0] if getattr(orig, "args", None) else None
            if errno in FATAL_MYSQL_ERRNOS:
                logger.error(
                    "Database permission or missing database error (errno=%s): %s. "
                    "Verify DB credentials/grants and run infra/mysql/ensure_databases.sql.",
                    errno,
                    exc,
                )
                raise RuntimeError(
                    f"Database permission/configuration error (errno={errno})"
                ) from exc
            if attempt == max_retries:
                logger.error(
                    "Could not connect to MySQL after %s attempts: %s",
                    max_retries,
                    exc,
                )
                raise RuntimeError(
                    f"Could not connect to MySQL after {max_retries} attempts"
                ) from exc
            logger.warning(
                "MySQL not ready (attempt %s/%s): %s. Retrying in %ss...",
                attempt,
                max_retries,
                exc,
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

# The web UI is served by the gateway (same origin), so only explicitly listed
# origins get CORS access. Tokens travel in the Authorization header, not cookies.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "http://localhost:8080").split(",")
        if origin.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)
app.add_middleware(RequestContextMiddleware)


@app.exception_handler(OperationalError)
def database_unavailable_handler(request: Request, exc: OperationalError) -> JSONResponse:
    """A database outage is temporary: tell the caller to retry instead of a bare 500."""
    logger.error("Database unavailable: %s", exc.orig)
    return JSONResponse(
        status_code=503,
        content={"detail": "Database unavailable, please try again"},
        headers={"Retry-After": "5"},
    )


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
    sort: Literal["default", "price_asc", "price_desc", "newest"] = "default",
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
    ordering = {
        "default": (Product.id,),
        "price_asc": (Product.price, Product.id),
        "price_desc": (Product.price.desc(), Product.id),
        "newest": (Product.created_at.desc(), Product.id.desc()),
    }[sort]
    items = query.order_by(*ordering).offset(offset).limit(page_size).all()

    return ProductListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


# Must be defined before /products/{product_id} so "categories" is not read as an ID.
@app.get("/products/categories", response_model=list[CategoryCount])
def list_categories(db: Session = Depends(get_db)):
    """Return every category with its product count, biggest first."""
    rows = (
        db.query(Product.category, func.count(Product.id))
        .group_by(Product.category)
        .order_by(func.count(Product.id).desc(), Product.category)
        .all()
    )
    return [CategoryCount(category=name, count=count) for name, count in rows]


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
    dependencies=[Depends(require_internal_key)],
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


@app.put(
    "/products/{product_id}",
    response_model=ProductResponse,
    dependencies=[Depends(require_internal_key)],
)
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


@app.delete("/products/{product_id}", dependencies=[Depends(require_internal_key)])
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


@app.patch(
    "/products/{product_id}/stock",
    response_model=ProductResponse,
    dependencies=[Depends(require_internal_key)],
)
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
