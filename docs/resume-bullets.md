# Resume bullets

Only measured numbers are used. Load figures come from the local stack, so do not describe them as
AWS production figures. Re-check them against [RESUME_NUMBERS.md](RESUME_NUMBERS.md) before using them.

**ShopSphere: Cloud-Native Microservices E-Commerce Platform with GenAI**
*Python, FastAPI, MySQL, AWS (EC2, SQS, S3, IAM, ECR, SSM, CloudWatch), Docker, Nginx, Terraform,
GitHub Actions, Locust, pytest, Gemini API, RAG*

- Built an event-driven shop of 6 microservices behind an Nginx gateway (JWT, rate limiting, request
  tracing) using FastAPI, MySQL and AWS SQS, loaded with 99K+ real orders and 32K+ products.
- Found a database connection-pool bottleneck with Locust load tests and fixed it, taking a
  300-user run from 38.6% errors to 0% and throughput from 36 to 125 requests/s (local stack).
- Added circuit breakers, retries, dead-letter queues and idempotent consumers; 30 orders placed
  during a payment-service outage were all paid after restart.
- Automated delivery with Terraform and GitHub Actions (OIDC, image scanning, automatic rollback),
  and shipped a review-grounded AI assistant that refused 15 of 15 off-topic and injection prompts.

## Be ready to explain

- **AI accuracy:** 92.5% agreement sounds high, but always answering "mixed" scores 90% on the same
  sample. Say so, and explain that the sample is dominated by mixed products.
- **Load tests:** run on a laptop with the load generator on the same machine.
