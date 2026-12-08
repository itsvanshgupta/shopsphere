# Order Service

Creates and tracks customer orders, verifies product prices and stock via the Product Service, and exposes order statistics backed by MySQL (`orderdb`).

## Endpoints

- `GET /health` — Returns service health status (`{"service": "order-service", "status": "ok"}`).
- `POST /orders` — Creates a new order (requires JWT). Looks up real prices from Product Service, reduces stock, saves the order, and publishes an `order.created` event to AWS SQS (cancels the order and restores stock with `503` if SQS fails).
- `GET /orders` — Lists the logged-in user's orders, newest first, with `page` and `page_size` (max 50).
- `GET /orders/stats` — Public summary returning `total_orders`, `total_revenue`, `orders_by_status`, and `orders_per_month`.
- `GET /orders/{id}` — Returns one order with its line items (`403` if owned by another user; imported Olist orders are readable by any logged-in user).

## How to Run

1. Make sure `MYSQL` is running (`docker compose up -d`) and `.env` has `DB_*`, `JWT_SECRET`, and `PRODUCT_SERVICE_URL=http://localhost:8002`.
2. Start `product-service` on port `8002` (and `user-service` on port `8001` for login tokens).
3. Install dependencies and start Order Service on port `8003`:
   ```powershell
   cd services/order-service
   pip install -r requirements.txt
   python -m uvicorn main:app --reload --port 8003
   ```
4. Open Swagger UI at `http://localhost:8003/docs`.
