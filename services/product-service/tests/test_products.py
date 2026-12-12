"""Behavioral tests for the ShopSphere Product Service."""


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"service": "product-service", "status": "ok"}


def test_create_product_success(client):
    response = client.post(
        "/products",
        json={
            "name": "Mechanical Keyboard",
            "description": "Tactile 75% keyboard",
            "category": "Electronics",
            "price": 89.50,
            "stock": 25,
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["name"] == "Mechanical Keyboard"
    assert data["price"] == 89.50
    assert data["stock"] == 25
    assert "id" in data


def test_create_product_validation_rejects_bad_price_and_stock(client):
    bad_price = client.post(
        "/products",
        json={"name": "Free Item", "category": "Books", "price": 0, "stock": 5},
    )
    assert bad_price.status_code == 422

    negative_price = client.post(
        "/products",
        json={"name": "Bad Price", "category": "Books", "price": -10, "stock": 5},
    )
    assert negative_price.status_code == 422

    negative_stock = client.post(
        "/products",
        json={"name": "Bad Stock", "category": "Books", "price": 10, "stock": -1},
    )
    assert negative_stock.status_code == 422


def test_list_products_pagination_and_max_page_size(client):
    for i in range(1, 6):
        client.post(
            "/products",
            json={
                "name": f"Product {i}",
                "category": "Books",
                "price": 10.0 + i,
                "stock": 10,
            },
        )

    page1 = client.get("/products?page=1&page_size=2")
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 5
    assert len(body1["items"]) == 2
    assert body1["items"][0]["name"] == "Product 1"

    page3 = client.get("/products?page=3&page_size=2")
    assert page3.status_code == 200
    assert len(page3.json()["items"]) == 1

    too_large = client.get("/products?page_size=51")
    assert too_large.status_code == 422


def test_list_products_filters_category_search_and_price_range(client):
    items = [
        {"name": "Smart Watch", "category": "Electronics", "price": 150.0, "stock": 5},
        {"name": "USB Cable", "category": "Electronics", "price": 12.0, "stock": 50},
        {"name": "Running Shoes", "category": "Fashion", "price": 80.0, "stock": 20},
        {"name": "Cotton T-Shirt", "category": "Fashion", "price": 25.0, "stock": 40},
    ]
    for item in items:
        client.post("/products", json=item)

    by_category = client.get("/products?category=Fashion").json()
    assert by_category["total"] == 2

    by_search = client.get("/products?search=watch").json()
    assert by_search["total"] == 1
    assert by_search["items"][0]["name"] == "Smart Watch"

    by_price = client.get("/products?min_price=20&max_price=100").json()
    assert by_price["total"] == 2
    names = {p["name"] for p in by_price["items"]}
    assert names == {"Running Shoes", "Cotton T-Shirt"}


def test_get_product_not_found_returns_404(client):
    response = client.get("/products/99999")
    assert response.status_code == 404


def test_update_and_delete_product(client, sample_product):
    pid = sample_product["id"]

    updated = client.put(
        f"/products/{pid}",
        json={"name": "Updated Headphones", "price": 135.0},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Updated Headphones"
    assert updated.json()["price"] == 135.0

    deleted = client.delete(f"/products/{pid}")
    assert deleted.status_code == 200

    after_delete = client.get(f"/products/{pid}")
    assert after_delete.status_code == 404


def test_patch_stock_reduces_stock_and_blocks_negative_with_409(client, sample_product):
    pid = sample_product["id"]

    # Initial stock is 10 -> reduce by 3 -> 7
    ok = client.patch(f"/products/{pid}/stock", json={"change": -3})
    assert ok.status_code == 200
    assert ok.json()["stock"] == 7

    # Reducing by 8 would go below 0 -> 409 and stock stays 7
    conflict = client.patch(f"/products/{pid}/stock", json={"change": -8})
    assert conflict.status_code == 409

    fetched = client.get(f"/products/{pid}")
    assert fetched.status_code == 200
    assert fetched.json()["stock"] == 7


def test_product_writes_require_internal_key(client, sample_product):
    pid = sample_product["id"]
    for headers in ({"X-Internal-Key": ""}, {"X-Internal-Key": "wrong"}):
        assert client.post("/products", headers=headers, json={"name": "x", "category": "c", "price": 1, "stock": 1}).status_code == 403
        assert client.put(f"/products/{pid}", headers=headers, json={"price": 1}).status_code == 403
        assert client.patch(f"/products/{pid}/stock", headers=headers, json={"change": 5}).status_code == 403
        assert client.delete(f"/products/{pid}", headers=headers).status_code == 403
    unchanged = client.get(f"/products/{pid}").json()
    assert (unchanged["price"], unchanged["stock"]) == (120.0, 10)


def test_categories_and_price_sorting(client):
    for name, category, price in [("A", "toys", 30), ("B", "toys", 10), ("C", "books", 20)]:
        client.post("/products", json={"name": name, "category": category, "price": price, "stock": 1})

    assert client.get("/products/categories").json() == [
        {"category": "toys", "count": 2},
        {"category": "books", "count": 1},
    ]
    cheap = [p["name"] for p in client.get("/products?sort=price_asc").json()["items"]]
    assert cheap == ["B", "C", "A"]
    dear = [p["name"] for p in client.get("/products?sort=price_desc").json()["items"]]
    assert dear == ["A", "C", "B"]
    assert client.get("/products?sort=bogus").status_code == 422


def test_database_outage_returns_503(client):
    from sqlalchemy.exc import OperationalError

    from database import get_db
    from main import app

    def broken_db():
        raise OperationalError("SELECT 1", {}, Exception("server has gone away"))

    app.dependency_overrides[get_db] = broken_db
    try:
        response = client.get("/products")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
