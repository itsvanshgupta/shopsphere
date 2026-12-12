# Product Service

Manages ShopSphere's product catalog, search and filtering, inventory stock updates, and initial sample product seeding backed by MySQL (`productdb`). Supports optional `external_id` mapping for imported Olist catalog items.

## Endpoints

- `GET /health` — Returns service health status (`{"service": "product-service", "status": "ok"}`).
- `GET /products` — Lists products with pagination (`page`, `page_size` up to 50) and optional filters (`category`, `search`, `min_price`, `max_price`).
- `GET /products/{id}` — Returns a single product by ID.
- `POST /products` — Creates a new product (`price > 0`, `stock >= 0`).
- `PUT /products/{id}` — Updates an existing product.
- `DELETE /products/{id}` — Deletes a product by ID.

All write routes (`POST`, `PUT`, `DELETE`, `PATCH`) require the `X-Internal-Key` header and are blocked at the gateway.
- `PATCH /products/{id}/stock` — Atomically adjusts stock (`{"change": -2}`), returning `409` if stock would drop below `0`.

## How to Run

1. Copy `.env.example` to `.env` at the repository root and set your database passwords.
2. Start MySQL from the repository root:
   ```powershell
   docker compose up -d
   ```
3. Install dependencies and start the service on port `8002`:
   ```powershell
   cd services/product-service
   pip install -r requirements.txt
   python -m uvicorn main:app --reload --port 8002
   ```
4. Open Swagger UI at `http://localhost:8002/docs`.
