# Notification Service

Consumes order outcome events from AWS SQS, looks up customer contact details internally from the User Service, logs simulated emails, and stores notification history in MySQL (`notificationdb`).

## Event Flow

- **Consumes:** `order.confirmed` and `order.cancelled` from `SQS_NOTIFICATIONS_URL`
- **User Lookup:** Calls `GET {USER_SERVICE_URL}/internal/users/{id}` with `X-Internal-Key` (falls back to `"Customer"` / `"unknown"` if unavailable)
- **Simulated Delivery:** Logs the email and records `status="SENT"` in `notificationdb` (idempotent by `event_id`)

## Endpoints

- `GET /health` — Returns service health and SQS consumer counters (`consumer_running`, `processed_count`, `failed_count`).
- `GET /notifications?order_id=` — Lists up to 50 latest notifications, newest first (requires JWT).
- `GET /notifications/stats` — Public summary returning `total` and `counts_by_subject_type`.

## How to Run

1. Make sure MySQL (`notificationdb`) and `.env` variables (`DB_*`, `JWT_SECRET`, `AWS_*`, `SQS_NOTIFICATIONS_URL`, `USER_SERVICE_URL`, `INTERNAL_API_KEY`) are configured.
2. Run via Docker Compose from the repository root (`docker compose up -d --build`), or run locally on port `8005`:
   ```powershell
   cd services/notification-service
   pip install -r requirements.txt
   python -m uvicorn main:app --reload --port 8005
   ```
