# Payment Service

Processes payments asynchronously for ShopSphere orders using AWS SQS and stores payment records in MySQL (`paymentdb`).

## Event Flow

- **Consumes:** `order.created` from `SQS_ORDER_CREATED_URL`
- **Publishes:** `payment.completed` or `payment.failed` to `SQS_PAYMENT_RESULT_URL`
- **Gateway Rule:** Orders with `total_amount > PAYMENT_MAX_AMOUNT` (default `1000`) fail with `"Amount exceeds limit"`; others succeed.

## Endpoints

- `GET /health` — Returns service health and SQS consumer counters (`consumer_running`, `processed_count`, `failed_count`).
- `GET /payments/by-order/{order_id}` — Returns the payment record for an order (requires JWT).
- `GET /payments/stats` — Public summary returning `total`, `success_count`, `failed_count`, `total_amount_success`, and `avg_processing_seconds`.

## How to Run

1. Make sure MySQL (`paymentdb`) and `.env` variables (`DB_*`, `JWT_SECRET`, `AWS_*`, `SQS_ORDER_CREATED_URL`, `SQS_PAYMENT_RESULT_URL`, `PAYMENT_MAX_AMOUNT`) are configured.
2. Run via Docker Compose from the repository root (`docker compose up -d --build`), or run locally on port `8004`:
   ```powershell
   cd services/payment-service
   pip install -r requirements.txt
   python -m uvicorn main:app --reload --port 8004
   ```
