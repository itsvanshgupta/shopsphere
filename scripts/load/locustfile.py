"""Load test: mostly browsing, some ordering, a little reporting. AI is excluded.

Run it with scripts/load/run_load_test.ps1, which also raises the gateway rate limits.
"""

import random
import uuid

from locust import HttpUser, between, task

PASSWORD = "LoadTestPass123!"
SEARCH_WORDS = ["Toys", "Auto", "Health", "Sports", "Garden"]


class Shopper(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        """Each virtual user registers and logs in exactly once."""
        email = f"load-{uuid.uuid4().hex}@example.com"
        self.client.post("/api/users/register", name="POST /users/register",
                         json={"email": email, "full_name": "Load Tester", "password": PASSWORD})
        reply = self.client.post("/api/users/login", name="POST /users/login",
                                 json={"email": email, "password": PASSWORD})
        self.headers = {"Authorization": f"Bearer {reply.json()['access_token']}"}
        self.order_ids = []

    @task(40)
    def list_products(self):
        self.client.get(f"/api/products?page={random.randint(1, 100)}&page_size=20", name="GET /products")

    @task(32)
    def view_product(self):
        self.client.get(f"/api/products/{random.randint(100, 30000)}", name="GET /products/{id}")

    @task(8)
    def search_products(self):
        self.client.get(f"/api/products?search={random.choice(SEARCH_WORDS)}&page_size=10",
                        name="GET /products?search")

    @task(10)
    def create_order(self):
        body = {"items": [{"product_id": random.randint(100, 30000), "quantity": 1}]}
        with self.client.post("/api/orders", json=body, headers=self.headers, name="POST /orders",
                              catch_response=True) as reply:
            if reply.status_code == 201:
                self.order_ids.append(reply.json()["id"])
                reply.success()
            elif reply.status_code == 409:  # sold out is a correct answer, not a failure
                reply.success()

    @task(5)
    def order_status(self):
        if self.order_ids:
            self.client.get(f"/api/orders/{random.choice(self.order_ids)}", headers=self.headers,
                            name="GET /orders/{id}")

    @task(3)
    def order_stats(self):
        self.client.get("/api/orders/stats", name="GET /orders/stats")

    @task(2)
    def payment_stats(self):
        self.client.get("/api/payments/stats", name="GET /payments/stats")
