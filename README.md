# ShopSphere

ShopSphere is a cloud-native, microservices-based e-commerce platform designed to handle user accounts, product catalogs, order processing, payments, customer notifications, and AI-powered shopping assistance. Each domain runs as an independent service behind an API gateway, using asynchronous messaging for reliable order workflows and external LLM integration for smart recommendations.

## Tech Stack

- **Backend Microservices:** Python, FastAPI, Uvicorn
- **API Gateway & Frontend:** Dedicated `gateway/` and `frontend/` layers
- **Messaging & Cloud:** AWS SQS, Terraform (`infra/terraform/`)
- **AI Integration:** External LLM API
- **CI/CD & Tooling:** GitHub Actions (`.github/workflows/`), Bash secret scanning

Status: Day 1 complete
