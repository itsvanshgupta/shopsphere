# ShopSphere

ShopSphere is a cloud-native, microservices-based e-commerce platform designed to handle user accounts, product catalogs, order processing, payments, customer notifications, and AI-powered shopping assistance. Each domain runs as an independent service behind an Nginx API gateway in Docker Compose, using MySQL for persistence and asynchronous messaging for downstream workflows in upcoming phases.

## Tech Stack

- **API Gateway:** Nginx (`nginx:1.27-alpine`) with rate limiting, JSON access logs, and `X-Request-ID` tracing
- **Backend Microservices:** Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2.x, httpx
- **Databases & Containers:** MySQL 8.4, Docker, Docker Compose
- **Auth & Security:** PyJWT, bcrypt, non-root containers, Bash secret scanning
- **Messaging & Cloud (upcoming):** AWS SQS, Terraform (`infra/terraform/`)
- **CI/CD & Tooling:** GitHub Actions (`.github/workflows/`)

## Run Everything

1. Copy `.env.example` to `.env` at the repository root and set real values for `DB_ROOT_PASSWORD`, `DB_PASSWORD`, and `JWT_SECRET`:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Build and start MySQL, all three microservices, and the Nginx API Gateway:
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
| `GET /api/health/order` | `order-service:8003/health` | Order Service health check |
| `/api/users/*` | `user-service:8001/users/*` | Rate limited (`5r/s`, `burst=10`) |
| `/api/products*` | `product-service:8002/products*` | Supports sub-paths and query strings |
| `/api/orders*` | `order-service:8003/orders*` | Supports sub-paths and query strings |

### Stopping the Stack

- Stop containers while keeping your MySQL database data:
  ```powershell
  docker compose down
  ```
- **Warning:** Running `docker compose down -v` removes named volumes and **permanently deletes all MySQL database data**.

## Dataset

ShopSphere uses the **Brazilian E-Commerce Public Dataset by Olist** from Kaggle to populate realistic products, customers, and historical orders (~100k orders).

1. Download the dataset from Kaggle: `https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce`
2. Extract the CSV files into `data/olist/` (for example, `data/olist/olist_orders_dataset.csv`, `data/olist/olist_products_dataset.csv`, `data/olist/olist_order_items_dataset.csv`, `data/olist/olist_customers_dataset.csv`, `data/olist/product_category_name_translation.csv`).
3. Make sure the stack is running (`docker compose up -d --build` so MySQL on `127.0.0.1:3307` and the service tables exist), then run:
   ```powershell
   python scripts/load_olist.py
   ```

> Note: The CSV files are large and are **not stored in this repository** (ignored via `.gitignore`).

Status: Day 4 complete
