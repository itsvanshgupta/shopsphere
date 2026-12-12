# ShopSphere

[![ShopSphere CI/CD](https://github.com/itsvanshgupta/shopsphere/actions/workflows/cicd.yml/badge.svg)](https://github.com/itsvanshgupta/shopsphere/actions/workflows/cicd.yml)

ShopSphere is a cloud-native, microservices-based e-commerce platform designed to handle user accounts, product catalogs, order processing, payments, customer notifications, and AI-powered shopping assistance. Each domain runs as an independent service behind an Nginx API gateway in Docker Compose, using MySQL for persistence and AWS SQS for event-driven order, payment, and notification workflows.

## Tech Stack

- **API Gateway:** Nginx (`nginx:1.27-alpine`) with rate limiting, JSON access logs, and `X-Request-ID` tracing
- **Backend Microservices:** Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2.x, httpx, boto3
- **Databases & Containers:** MySQL 8.4 (`userdb`, `productdb`, `orderdb`, `paymentdb`, `notificationdb`), Docker, Docker Compose
- **Messaging:** AWS SQS Standard Queues + Dead-Letter Queues (DLQs)
- **Auth & Security:** PyJWT, bcrypt, `X-Internal-Key` service auth, non-root containers, Bash secret scanning
- **CI/CD & Tooling:** GitHub Actions (`.github/workflows/`)

## Run Everything

1. Copy `.env.example` to `.env` at the repository root and fill in real values (`DB_ROOT_PASSWORD`, `DB_PASSWORD`, `JWT_SECRET`, `INTERNAL_API_KEY`, AWS keys, and the 3 SQS queue URLs):
   ```powershell
   Copy-Item .env.example .env
   ```
2. Build and start MySQL, all five microservices, and the Nginx API Gateway:
   ```powershell
   docker compose up -d --build
   ```
3. Verify all containers are healthy:
   ```powershell
   docker compose ps
   ```

### Gateway Routes (`http://localhost:8080`)

| Gateway Path | Upstream Target | Notes |
| --- | --- | --- |
| `GET /health` | Nginx Gateway | Returns `{"service":"gateway","status":"ok"}` |
| `GET /api/health/user` | `user-service:8001/health` | User Service health check |
| `GET /api/health/product` | `product-service:8002/health` | Product Service health check |
| `GET /api/health/order` | `order-service:8003/health` | Order Service health + consumer counters |
| `GET /api/health/payment` | `payment-service:8004/health` | Payment Service health + consumer counters |
| `GET /api/health/notification` | `notification-service:8005/health` | Notification Service health + consumer counters |
| `GET /api/health/ai` | `ai-service:8006/health` | AI Service health, model, circuit state & budget |
| `/api/users/*` | `user-service:8001/users/*` | Rate limited (`5r/s`, `burst=10`); `/internal/*` is NOT exposed |
| `/api/products*` | `product-service:8002/products*` | Supports sub-paths and query strings |
| `/api/orders*` | `order-service:8003/orders*` | Supports sub-paths and query strings |
| `/api/payments*` | `payment-service:8004/payments*` | Supports `/by-order/{id}` and `/stats` |
| `/api/notifications*` | `notification-service:8005/notifications*` | Supports `?order_id=` and `/stats` |
| `/api/ai*` | `ai-service:8006/ai*` | Stricter limit (`1r/s`, `burst=5`); RAG `/ask`, `/categories`, `/products/top` |

### Stopping the Stack

- Stop containers while keeping your MySQL database data:
  ```powershell
  docker compose down
  ```
- **Warning:** Running `docker compose down -v` removes named volumes and **permanently deletes all MySQL database data**.

## Messaging & Event Flow

ShopSphere uses an asynchronous Saga-style event flow over three AWS SQS queues (each keeping the same `trace_id` from the gateway's `X-Request-ID` header):

1. `order-service` (`POST /orders`) saves a `PENDING` order and publishes **`order.created`** -> `SQS_ORDER_CREATED_URL` -> `payment-service`.
2. `payment-service` processes the payment (fails if `total_amount > PAYMENT_MAX_AMOUNT`, default `1000`) and publishes **`payment.completed`** or **`payment.failed`** -> `SQS_PAYMENT_RESULT_URL` -> `order-service`.
3. `order-service` marks the order `PAID` (or restores stock and marks `CANCELLED`) and publishes **`order.confirmed`** or **`order.cancelled`** -> `SQS_NOTIFICATIONS_URL` -> `notification-service`.
4. `notification-service` looks up the customer's name/email internally via `GET /internal/users/{id}`, logs the simulated email, and saves it in `notificationdb`.

### Event JSON Examples

**1. `order.created` (`SQS_ORDER_CREATED_URL`):**
```json
{
  "event_id": "550e8400-e29b-41d4-a716-446655440000",
  "event_type": "order.created",
  "occurred_at": "2026-12-08T10:15:30.123456+00:00",
  "trace_id": "a1b2c3d4e5f6",
  "payload": {
    "order_id": 42,
    "user_id": 1,
    "total_amount": "149.99",
    "items": [
      { "product_id": 1, "quantity": 1, "unit_price": "149.99" }
    ]
  }
}
```

**2. `payment.completed` / `payment.failed` (`SQS_PAYMENT_RESULT_URL`):**
```json
{
  "event_id": "7b2e8400-e29b-41d4-a716-446655440111",
  "event_type": "payment.completed",
  "occurred_at": "2026-12-08T10:15:31.050000+00:00",
  "trace_id": "a1b2c3d4e5f6",
  "payload": {
    "order_id": 42,
    "payment_id": 10,
    "amount": "149.99",
    "status": "SUCCESS",
    "reason": null
  }
}
```

**3. `order.confirmed` / `order.cancelled` (`SQS_NOTIFICATIONS_URL`):**
```json
{
  "event_id": "9c3f8400-e29b-41d4-a716-446655440222",
  "event_type": "order.confirmed",
  "occurred_at": "2026-12-08T10:15:31.500000+00:00",
  "trace_id": "a1b2c3d4e5f6",
  "payload": {
    "order_id": 42,
    "user_id": 1,
    "total_amount": "149.99"
  }
}
```

> Note: AWS credentials (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`) and queue URLs are never hardcoded; they are loaded from your root `.env` file.

## Resilience

| Pattern | Where Used | Problem It Solves |
| --- | --- | --- |
| Timeouts | Nginx gateway (`3s`/`15s`), `httpx` clients (`3s`), `boto3` SQS (`3s`/`5s`/`25s`) | Prevents slow or hung downstream dependencies from tying up worker threads forever |
| Retry with backoff and jitter | `retry_with_backoff` (`order-service` -> `product-service`, `notification-service` -> `user-service`) and `SqsConsumer` (`4s`, `8s`, `16s`... up to `60s`) | Recovers from brief glitches while random jitter stops many clients from retrying at the exact same moment |
| Circuit breaker | `CircuitBreaker` (`CLOSED` / `OPEN` / `HALF_OPEN`) in `order-service` and `notification-service` | Fails fast when a dependency is down instead of piling up slow timeouts, while testing recovery safely |
| Dead-letter queue and redrive | AWS SQS DLQs (`*-dlq`) paired with `SqsConsumer` (no delete on failure) | Preserves poison/repeatedly failing messages for inspection and later redrive instead of losing orders |
| Idempotency | `Payment` (`UNIQUE order_id`), `Notification` (`UNIQUE event_id`), `Order` status checks | Safely ignores duplicate deliveries from SQS standard queues (`at-least-once` delivery) without double-charging |
| Fallback | `notification-service` (`"Customer"` / `"unknown"` when `user-service` fails or circuit is open) | Keeps email logging and order notifications flowing gracefully even if User Service is temporarily unreachable |

## Testing

### Unit & Behavioral Tests (`pytest` in Docker)

Each microservice has isolated `pytest` suites using an in-memory SQLite database (`TESTING=1`) and mocked external dependencies (`httpx` / SQS). Run all five suites inside `python:3.12-slim`:

```powershell
.\scripts\run_tests.ps1
```

| Service | Tests | Coverage |
| --- | --- | --- |
| `user-service` | 11 | 83.7% |
| `product-service` | 8 | 82.1% |
| `order-service` | 18 | 75.1% |
| `payment-service` | 5 | 70.3% |
| `notification-service` | 4 | 63.0% |
| **TOTAL** | **46** | **72.8%** |

### End-to-End API Tests (Postman / Newman)

With the Docker Compose stack running on port `8080`, run the Postman collection in Docker (`--delay-request 300` keeps requests under the gateway rate limit):

```powershell
docker run --rm -v "${PWD}/postman:/etc/newman" postman/newman run shopsphere.postman_collection.json -e shopsphere.postman_environment.json --env-var baseUrl=http://host.docker.internal:8080/api --delay-request 300
```

## Dataset

ShopSphere uses the **Brazilian E-Commerce Public Dataset by Olist** from Kaggle to populate realistic products, customers, and historical orders (~100k orders).

1. Download the dataset from Kaggle: `https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce`
2. Extract the CSV files into `data/olist/` (for example, `data/olist/olist_orders_dataset.csv`, `data/olist/olist_products_dataset.csv`, `data/olist/olist_order_items_dataset.csv`, `data/olist/olist_customers_dataset.csv`, `data/olist/product_category_name_translation.csv`).
3. Make sure the stack is running (`docker compose up -d --build` so MySQL on `127.0.0.1:3307` and the service tables exist), then run:
   ```powershell
   python scripts/load_olist.py
   ```

> Note: The CSV files are large and are **not stored in this repository** (ignored via `.gitignore`).

## CI/CD

```mermaid
flowchart LR
    Push["Push / PR"] --> Test["pytest + coverage (6 services)"]
    Push --> Validate["Terraform + Nginx + ShellCheck + Compose + Secrets"]
    Test --> Gate{"Push to main?"}
    Validate --> Gate
    Gate -->|"Yes"| Build["Build & Push 7 SHA Images to ECR"]
    Build --> Deploy["Deploy via AWS SSM (deploy.sh)"]
    Deploy --> Smoke["Health & Smoke Tests"]
    Smoke -->|"Pass"| Done["Save .deployed_tag & Prune"]
    Smoke -->|"Fail"| Rollback["Rollback to Previous Tag & Exit 1"]
```

### Repository Variables (GitHub Secrets: None)

All credentials come from **GitHub OIDC** (`id-token: write`) and **AWS SSM Parameter Store** (`/shopsphere/prod/*`). Only non-secret repository **Variables** (`Settings -> Secrets and variables -> Actions -> Variables`) are configured:

| Variable | Example / Source | Purpose |
| --- | --- | --- |
| `AWS_ROLE_ARN` | `terraform output -raw github_actions_role_arn` | IAM role assumed by GitHub Actions via OIDC |
| `AWS_REGION` | `ap-south-1` | AWS region for ECR and SSM |
| `EC2_INSTANCE_ID` | `terraform output -raw instance_id` | Target EC2 server for `aws ssm send-command` |

> **GitHub Secrets used:** None.

### Production Runbooks (EC2 via SSH or SSM Session Manager)

- **Roll back to a previous commit SHA:**
  ```bash
  cat /opt/shopsphere/.deployed_tag
  sudo -u ec2-user bash /opt/shopsphere/scripts/deploy.sh <previous-git-sha>
  ```
- **Read server & container logs:**
  ```bash
  tail -n 100 /var/log/shopsphere-deploy.log
  cd /opt/shopsphere && docker compose -f docker-compose.prod.yml logs -f --tail=100
  ```
- **Load Olist data in production (syncs CSVs from S3 and runs loader on the Compose network):**
  ```bash
  sudo -u ec2-user bash /opt/shopsphere/scripts/load_olist_prod.sh
  ```
- **Load Olist reviews into `aidb` in production (after CSVs are synced from S3):**
  ```bash
  sudo -u ec2-user bash /opt/shopsphere/scripts/load_reviews_prod.sh
  ```
- **Take a MySQL backup to S3 (`s3://<S3_BUCKET>/backups/<timestamp>.sql.gz`):**
  ```bash
  sudo -u ec2-user bash /opt/shopsphere/scripts/backup_mysql.sh
  ```

## Monitoring

- **Structured JSON Logs (`logging_config.py` + `request_context.py`):** Every Python service emits single-line JSON logs (`ts`, `level`, `service`, `trace_id`, `message`, plus `method`, `path`, `status`, `duration_ms` for HTTP requests). `X-Request-ID` is preserved from incoming requests or generated cleanly, stored in a `contextvar` across HTTP calls and SQS consumers (`consumer.py`), and returned to callers while excluding `/health` and never logging bodies, passwords, tokens, or API keys.
- **Production Log Shipping (`awslogs`):** [docker-compose.prod.yml](docker-compose.prod.yml) uses Docker's non-blocking `awslogs` driver (`max-buffer-size: 4m`, `awslogs-create-group: "false"`) sending container stdout to `/shopsphere/prod/<service>`.
- **Application Metrics (`metrics.py`):** Controlled by `METRICS_ENABLED` (default off locally, `"true"` in production). A thread-safe per-minute aggregator flushes `Requests`, `Errors5xx`, `LatencyMs` (5 ms rounded `Values`/`Counts` histogram for p95), and business metrics (`OrdersCreated`, `PaymentsSucceeded`, `PaymentsFailed`, `AiAnswers`, `AiDegraded`) to CloudWatch namespace `ShopSphere` (dimension `Service=<service>`), dropping batches with a warning on flush failure so requests are never impacted.
- **Host Metrics (`monitoring/cloudwatch-agent.json`):** `amazon-cloudwatch-agent` collects `mem_used_percent` and `disk_used_percent` for `/` every 60s under namespace `ShopSphere/Host` (dimension `InstanceId`). `scripts/deploy.sh` configures the agent and checks log groups with warnings only so monitoring issues never fail a deployment.
- **Traffic Generator (`scripts/traffic_demo.py`):** Generates mixed product, order, error (`404`/`409`), and optional AI (`--with-ai`) traffic for dashboards:
  ```powershell
  python scripts/traffic_demo.py --base-url http://localhost:8080/api --minutes 5 --rps 2 --with-ai
  ```

Status: Day 12 complete

Pipeline check.
