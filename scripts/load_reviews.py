"""Load Olist customer reviews into aidb.reviews for the ShopSphere AI Service.

Run from the repository root:
    python scripts/load_reviews.py
"""

import csv
import os
from pathlib import Path
import sys
import time

from dotenv import load_dotenv
import pymysql

REPO_ROOT = Path(__file__).resolve().parents[1]
REVIEWS_CSV = REPO_ROOT / "data" / "olist" / "olist_order_reviews_dataset.csv"
ENV_PATH = REPO_ROOT / ".env"

BATCH_SIZE = 2000


def connect_db(database_name: str) -> pymysql.Connection:
    """Open a PyMySQL connection to the requested database."""
    return pymysql.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3307")),
        user=os.getenv("DB_USER", "shop"),
        password=os.getenv("DB_PASSWORD", ""),
        database=database_name,
        charset="utf8mb4",
        autocommit=False,
    )


def table_exists(conn: pymysql.Connection, table_name: str) -> bool:
    """Return True if the table exists in the connected database."""
    with conn.cursor() as cur:
        cur.execute("SHOW TABLES LIKE %s", (table_name,))
        return cur.fetchone() is not None


def load_single_product_order_map(order_conn: pymysql.Connection) -> dict[str, int]:
    """Return {olist_order_id: product_id} ONLY for orders with 1 distinct product.

    Data quality choice: Olist reviews are attached to an order, not to an
    individual line item. If an order had 3 different items, we cannot tell
    which item the customer's review is about, so we only keep single-product
    orders to keep RAG answers accurate.
    """
    sql = """
        SELECT o.olist_order_id, MIN(oi.product_id) AS product_id
        FROM orders o
        JOIN order_items oi ON o.id = oi.order_id
        WHERE o.olist_order_id IS NOT NULL
        GROUP BY o.id, o.olist_order_id
        HAVING COUNT(DISTINCT oi.product_id) = 1
    """
    mapping: dict[str, int] = {}
    with order_conn.cursor() as cur:
        cur.execute(sql)
        for olist_order_id, product_id in cur.fetchall():
            mapping[olist_order_id] = int(product_id)
    return mapping


def load_product_categories(product_conn: pymysql.Connection) -> dict[int, str]:
    """Return {product_id: category} from productdb.products."""
    categories: dict[int, str] = {}
    with product_conn.cursor() as cur:
        cur.execute("SELECT id, category FROM products")
        for product_id, category in cur.fetchall():
            categories[int(product_id)] = category
    return categories


def main() -> None:
    load_dotenv(dotenv_path=ENV_PATH)

    if not REVIEWS_CSV.is_file():
        print(f"Missing reviews CSV at {REVIEWS_CSV}")
        print("Download the Olist dataset from Kaggle and place CSVs in data/olist/.")
        sys.exit(1)

    order_conn = connect_db("orderdb")
    product_conn = connect_db("productdb")
    ai_conn = connect_db("aidb")

    try:
        if (
            not table_exists(order_conn, "orders")
            or not table_exists(order_conn, "order_items")
            or not table_exists(product_conn, "products")
            or not table_exists(ai_conn, "reviews")
        ):
            print("Start product-service, order-service, and ai-service once first, so tables exist.")
            return

        start_time = time.perf_counter()

        print("Loading single-product order mapping from orderdb...")
        order_to_product = load_single_product_order_map(order_conn)
        print(f"Found {len(order_to_product)} single-product Olist orders.")

        print("Loading product categories from productdb...")
        product_categories = load_product_categories(product_conn)

        # Safe re-run: remember existing review IDs already in aidb.reviews.
        existing_ids: set[str] = set()
        with ai_conn.cursor() as cur:
            cur.execute("SELECT olist_review_id FROM reviews")
            for (review_id,) in cur.fetchall():
                existing_ids.add(review_id)

        insert_sql = (
            "INSERT INTO reviews "
            "(olist_review_id, product_id, category, score, title, comment, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)"
        )

        total_in_file = 0
        with_comments = 0
        kept = 0
        skipped = 0
        batch: list[tuple] = []

        with REVIEWS_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                total_in_file += 1

                comment = (row.get("review_comment_message") or "").strip()
                if not comment:
                    skipped += 1
                    continue

                with_comments += 1

                review_id = (row.get("review_id") or "").strip()
                olist_order_id = (row.get("order_id") or "").strip()
                if not review_id or not olist_order_id:
                    skipped += 1
                    continue

                if review_id in existing_ids:
                    skipped += 1
                    continue

                product_id = order_to_product.get(olist_order_id)
                if product_id is None:
                    # Skip multi-product orders or orders missing from orderdb.
                    skipped += 1
                    continue

                category = product_categories.get(product_id)
                if not category:
                    skipped += 1
                    continue

                title = (row.get("review_comment_title") or "").strip()[:255]
                score_raw = (row.get("review_score") or "3").strip()
                try:
                    score = max(1, min(5, int(score_raw)))
                except ValueError:
                    score = 3

                created_at = (row.get("review_creation_date") or "").strip()
                if not created_at:
                    created_at = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())

                existing_ids.add(review_id)
                batch.append(
                    (review_id, product_id, category[:100], score, title, comment, created_at)
                )
                kept += 1

                if len(batch) >= BATCH_SIZE:
                    with ai_conn.cursor() as cur:
                        cur.executemany(insert_sql, batch)
                    ai_conn.commit()
                    print(f"Reviews: inserted batch ({kept} kept so far)")
                    batch.clear()

        if batch:
            with ai_conn.cursor() as cur:
                cur.executemany(insert_sql, batch)
            ai_conn.commit()
            print(f"Reviews: inserted final batch ({kept} kept total)")
            batch.clear()

        with ai_conn.cursor() as cur:
            cur.execute("SELECT COUNT(DISTINCT category) FROM reviews")
            category_count = cur.fetchone()[0] or 0

        elapsed = time.perf_counter() - start_time
        print("\nReviews load complete!")
        print(f"  Reviews in file:           {total_in_file}")
        print(f"  With non-empty comments:   {with_comments}")
        print(f"  Kept (single-product):     {kept}")
        print(f"  Skipped:                   {skipped}")
        print(f"  Categories in aidb:        {category_count}")
        print(f"  Time taken:                {elapsed:.2f}s")
    finally:
        order_conn.close()
        product_conn.close()
        ai_conn.close()


if __name__ == "__main__":
    main()
