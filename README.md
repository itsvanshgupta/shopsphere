# ShopSphere

ShopSphere is a cloud-native, microservices-based e-commerce platform designed to handle user accounts, product catalogs, order processing, payments, customer notifications, and AI-powered shopping assistance. Each domain runs as an independent service behind an API gateway, using asynchronous messaging for reliable order workflows and external LLM integration for smart recommendations.

## Tech Stack

- **Backend Microservices:** Python, FastAPI, Uvicorn, SQLAlchemy 2.x, httpx
- **Databases:** MySQL 8.4 (Docker Compose)
- **Auth & Security:** PyJWT, bcrypt, Bash secret scanning
- **API Gateway & Frontend:** Dedicated `gateway/` and `frontend/` layers
- **Messaging & Cloud:** AWS SQS, Terraform (`infra/terraform/`)
- **AI Integration:** External LLM API
- **CI/CD & Tooling:** GitHub Actions (`.github/workflows/`)

## Dataset

ShopSphere uses the **Brazilian E-Commerce Public Dataset by Olist** from Kaggle to populate realistic products, customers, and historical orders (~100k orders).

1. Download the dataset from Kaggle: `https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce`
2. Extract the CSV files into `data/olist/` (for example, `data/olist/olist_orders_dataset.csv`, `data/olist/olist_products_dataset.csv`, `data/olist/olist_order_items_dataset.csv`, `data/olist/olist_customers_dataset.csv`, `data/olist/product_category_name_translation.csv`).
3. Start `product-service` and `order-service` once so their tables are created, then run:
   ```powershell
   python scripts/load_olist.py
   ```

> Note: The CSV files are large and are **not stored in this repository** (ignored via `.gitignore`).

Status: Day 3 complete
