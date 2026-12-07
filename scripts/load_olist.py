"""Load the Olist Brazilian E-Commerce CSV dataset into productdb and orderdb.

Run from the repository root:
    python scripts/load_olist.py
"""

from collections import defaultdict
import csv
from decimal import Decimal
import os
from pathlib import Path
import random
import statistics
import sys
import time

from dotenv import load_dotenv
import pymysql

# Paths relative to this file (scripts/load_olist.py -> repo root)
REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data" / "olist"
ENV_PATH = REPO_ROOT / ".env"

BATCH_SIZE = 5000
RANDOM_SEED = 42

REQUIRED_FILES = [
    "olist_products_dataset.csv",
    "product_category_name_translation.csv",
    "olist_orders_dataset.csv",
    "olist_customers_dataset.csv",
    "olist_order_items_dataset.csv",
]


def connect_db(database_name: str) -> pymysql.Connection:
    """Open a PyMySQL connection to the specified database."""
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
    """Return True if the given table exists in the connected database."""
    with conn.cursor() as cur:
        cur.execute("SHOW TABLES LIKE %s", (table_name,))
        return cur.fetchone() is not None


def check_required_files() -> None:
    """Verify that all required Olist CSV files exist in data/olist/."""
    missing = [name for name in REQUIRED_FILES if not (DATA_DIR / name).is_file()]
    if missing:
        print(f"Missing CSV file(s) in {DATA_DIR}:")
        for name in missing:
            print(f"  - {name}")
        print("Download the Olist dataset from Kaggle and place the CSVs in data/olist/.")
        sys.exit(1)


def load_category_translations() -> dict[str, str]:
    """Read Portuguese -> English product category translations."""
    translations: dict[str, str] = {}
    path = DATA_DIR / "product_category_name_translation.csv"
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            pt_name = (row.get("product_category_name") or "").strip()
            en_name = (row.get("product_category_name_english") or "").strip()
            if pt_name and en_name:
                translations[pt_name] = en_name
    return translations


def collect_product_prices() -> tuple[dict[str, float], float]:
    """Compute average price per product and global median price from order items."""
    prices_by_product: dict[str, list[float]] = defaultdict(list)
    all_prices: list[float] = []
    path = DATA_DIR / "olist_order_items_dataset.csv"

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            pid = (row.get("product_id") or "").strip()
            price_raw = (row.get("price") or "").strip()
            if not pid or not price_raw:
                continue
            price = float(price_raw)
            prices_by_product[pid].append(price)
            all_prices.append(price)

    avg_prices = {
        pid: round(sum(vals) / len(vals), 2)
        for pid, vals in prices_by_product.items()
    }
    median_price = round(statistics.median(all_prices), 2) if all_prices else 10.00
    return avg_prices, median_price


def build_product_description(row: dict[str, str]) -> str:
    """Build a short plain-English description from weight and dimension columns."""
    weight = (row.get("product_weight_g") or "").strip()
    length = (row.get("product_length_cm") or "").strip()
    height = (row.get("product_height_cm") or "").strip()
    width = (row.get("product_width_cm") or "").strip()

    parts = []
    if weight:
        parts.append(f"Weight: {weight}g")
    if length and height and width:
        parts.append(f"Dimensions (LxHxW): {length} x {height} x {width} cm")

    return ", ".join(parts) if parts else "Imported Olist catalog product."


def map_order_status(raw_status: str) -> str:
    """Map Olist order status strings to ShopSphere order statuses."""
    cleaned = raw_status.strip().lower()
    if cleaned == "delivered":
        return "DELIVERED"
    if cleaned == "shipped":
        return "SHIPPED"
    if cleaned in ("canceled", "unavailable"):
        return "CANCELLED"
    return "PENDING"


def load_products(product_conn: pymysql.Connection) -> dict[str, int]:
    """Insert Olist products in batches and return {external_id: product_id}."""
    translations = load_category_translations()
    avg_prices, median_price = collect_product_prices()
    rng = random.Random(RANDOM_SEED)

    # Check any already-inserted external_ids so partial runs stay safe.
    existing_external_ids: set[str] = set()
    with product_conn.cursor() as cur:
        cur.execute("SELECT external_id FROM products WHERE external_id IS NOT NULL")
        for (ext_id,) in cur.fetchall():
            existing_external_ids.add(ext_id)

    insert_sql = (
        "INSERT INTO products "
        "(external_id, name, description, category, price, stock, image_url) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)"
    )

    batch: list[tuple] = []
    inserted_count = 0
    path = DATA_DIR / "olist_products_dataset.csv"

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            olist_pid = (row.get("product_id") or "").strip()
            if not olist_pid or olist_pid in existing_external_ids:
                continue

            raw_cat = (row.get("product_category_name") or "").strip()
            if not raw_cat:
                category = "uncategorized"
            else:
                category = translations.get(raw_cat, raw_cat)

            category_title = category.replace("_", " ").title()
            name = f"{category_title} Item {olist_pid[:6]}"[:255]
            description = build_product_description(row)
            price = avg_prices.get(olist_pid, median_price)
            if price <= 0:
                price = median_price if median_price > 0 else 1.00
            stock = rng.randint(50, 500)

            batch.append((olist_pid, name, description, category[:100], price, stock, None))

            if len(batch) >= BATCH_SIZE:
                with product_conn.cursor() as cur:
                    cur.executemany(insert_sql, batch)
                product_conn.commit()
                inserted_count += len(batch)
                print(f"Products: inserted batch ({inserted_count} total)")
                batch.clear()

    if batch:
        with product_conn.cursor() as cur:
            cur.executemany(insert_sql, batch)
        product_conn.commit()
        inserted_count += len(batch)
        print(f"Products: inserted batch ({inserted_count} total)")
        batch.clear()

    product_map: dict[str, int] = {}
    with product_conn.cursor() as cur:
        cur.execute("SELECT id, external_id FROM products WHERE external_id IS NOT NULL")
        for db_id, ext_id in cur.fetchall():
            product_map[ext_id] = db_id

    return product_map


def load_customers_map() -> dict[str, str]:
    """Read customer_id -> customer_unique_id mapping from olist_customers_dataset.csv."""
    customers: dict[str, str] = {}
    path = DATA_DIR / "olist_customers_dataset.csv"
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cid = (row.get("customer_id") or "").strip()
            uid = (row.get("customer_unique_id") or "").strip()
            if cid and uid:
                customers[cid] = uid
    return customers


def load_orders(order_conn: pymysql.Connection) -> dict[str, int]:
    """Insert Olist orders in batches and return {olist_order_id: order_id}."""
    customers_map = load_customers_map()

    insert_sql = (
        "INSERT INTO orders "
        "(olist_order_id, user_id, customer_ref, status, total_amount, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s)"
    )

    batch: list[tuple] = []
    inserted_count = 0
    path = DATA_DIR / "olist_orders_dataset.csv"

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            olist_order_id = (row.get("order_id") or "").strip()
            if not olist_order_id:
                continue

            customer_id = (row.get("customer_id") or "").strip()
            customer_ref = customers_map.get(customer_id) or None
            status_val = map_order_status(row.get("order_status") or "")
            created_at = (row.get("order_purchase_timestamp") or "").strip()

            batch.append((olist_order_id, None, customer_ref, status_val, Decimal("0.00"), created_at))

            if len(batch) >= BATCH_SIZE:
                with order_conn.cursor() as cur:
                    cur.executemany(insert_sql, batch)
                order_conn.commit()
                inserted_count += len(batch)
                print(f"Orders: inserted batch ({inserted_count} total)")
                batch.clear()

    if batch:
        with order_conn.cursor() as cur:
            cur.executemany(insert_sql, batch)
        order_conn.commit()
        inserted_count += len(batch)
        print(f"Orders: inserted batch ({inserted_count} total)")
        batch.clear()

    order_map: dict[str, int] = {}
    with order_conn.cursor() as cur:
        cur.execute("SELECT id, olist_order_id FROM orders WHERE olist_order_id IS NOT NULL")
        for db_id, ext_id in cur.fetchall():
            order_map[ext_id] = db_id

    return order_map


def load_order_items(
    order_conn: pymysql.Connection,
    order_map: dict[str, int],
    product_map: dict[str, int],
) -> None:
    """Insert Olist order items in batches and update each order's total_amount."""
    insert_sql = (
        "INSERT INTO order_items "
        "(order_id, product_id, quantity, unit_price, freight_value) "
        "VALUES (%s, %s, %s, %s, %s)"
    )

    batch: list[tuple] = []
    inserted_count = 0
    path = DATA_DIR / "olist_order_items_dataset.csv"

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            olist_order_id = (row.get("order_id") or "").strip()
            olist_product_id = (row.get("product_id") or "").strip()

            order_id = order_map.get(olist_order_id)
            product_id = product_map.get(olist_product_id)
            if order_id is None or product_id is None:
                continue

            unit_price = Decimal((row.get("price") or "0").strip())
            freight_value = Decimal((row.get("freight_value") or "0").strip() or "0")

            batch.append((order_id, product_id, 1, unit_price, freight_value))

            if len(batch) >= BATCH_SIZE:
                with order_conn.cursor() as cur:
                    cur.executemany(insert_sql, batch)
                order_conn.commit()
                inserted_count += len(batch)
                print(f"Order items: inserted batch ({inserted_count} total)")
                batch.clear()

    if batch:
        with order_conn.cursor() as cur:
            cur.executemany(insert_sql, batch)
        order_conn.commit()
        inserted_count += len(batch)
        print(f"Order items: inserted batch ({inserted_count} total)")
        batch.clear()

    # Calculate each imported order's total_amount = sum(unit_price + freight_value).
    print("Updating order totals...")
    update_totals_sql = """
        UPDATE orders o
        JOIN (
            SELECT order_id, SUM(unit_price + freight_value) AS calc_total
            FROM order_items
            GROUP BY order_id
        ) item_sums ON o.id = item_sums.order_id
        SET o.total_amount = item_sums.calc_total
        WHERE o.olist_order_id IS NOT NULL
    """
    with order_conn.cursor() as cur:
        cur.execute(update_totals_sql)
    order_conn.commit()


def main() -> None:
    load_dotenv(dotenv_path=ENV_PATH)
    check_required_files()

    product_conn = connect_db("productdb")
    order_conn = connect_db("orderdb")

    try:
        # Make sure both services have created their database tables first.
        if (
            not table_exists(product_conn, "products")
            or not table_exists(order_conn, "orders")
            or not table_exists(order_conn, "order_items")
        ):
            print("Start product-service and order-service once first, so they create the tables")
            return

        # Make sure the loader is safe to run more than once.
        with order_conn.cursor() as cur:
            cur.execute("SELECT 1 FROM orders WHERE olist_order_id IS NOT NULL LIMIT 1")
            if cur.fetchone() is not None:
                print("Already loaded")
                return

        start_time = time.perf_counter()

        print("Loading products from Olist CSV...")
        product_map = load_products(product_conn)

        print("Loading orders from Olist CSV...")
        order_map = load_orders(order_conn)

        print("Loading order items from Olist CSV...")
        load_order_items(order_conn, order_map, product_map)

        with product_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM products")
            total_products = cur.fetchone()[0]

        with order_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM orders")
            total_orders, total_revenue = cur.fetchone()
            cur.execute("SELECT COUNT(*) FROM order_items")
            total_items = cur.fetchone()[0]

        elapsed = time.perf_counter() - start_time
        print("\nLoad complete!")
        print(f"  Products:    {total_products}")
        print(f"  Orders:      {total_orders}")
        print(f"  Order items: {total_items}")
        print(f"  Revenue:     ${total_revenue:,.2f}")
        print(f"  Time taken:  {elapsed:.2f}s")
    finally:
        product_conn.close()
        order_conn.close()


if __name__ == "__main__":
    main()
