# ShopSphere

[![ShopSphere CI/CD](https://github.com/itsvanshgupta/shopsphere/actions/workflows/cicd.yml/badge.svg)](https://github.com/itsvanshgupta/shopsphere/actions/workflows/cicd.yml)

An event-driven online shop built as six microservices behind an Nginx gateway, loaded with the real
[Olist Brazilian E-Commerce dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)
(about 99,000 orders and 33,000 products). It has a web UI, an AI assistant that answers questions
from customer reviews, infrastructure in Terraform, and CI/CD to AWS EC2.

## Measured results

| What | Result | Details |
|---|---|---|
| Load, 100 concurrent users | p95 130 ms, 0% errors | [load test](docs/load-test-report.md) (local stack, not the server) |
| Load, 300 concurrent users | 38.6% errors before a connection-pool fix, 0% after; p95 530 ms | [load test](docs/load-test-report.md) |
| Failure handling | Services stopped or broken on purpose | [chaos report](docs/chaos-report.md) |
| AI sentiment agreement | 92.5% (37/40), majority-class baseline 90% | [evaluation](docs/ai-evaluation.md) |
| AI guardrails | 15 of 15 off-topic and injection prompts refused | [evaluation](docs/ai-evaluation.md) |

## Architecture

```mermaid
flowchart LR
  B[Browser] --> GW[Nginx gateway + web UI]
  GW --> US[user] & PS[product] & OS[order] & PAY[payment] & NS[notification] & AI[ai]
  OS -- order.created --> Q1[(SQS + DLQ)] --> PAY
  PAY -- payment result --> Q2[(SQS + DLQ)] --> OS
  OS -- confirmed / cancelled --> Q3[(SQS + DLQ)] --> NS
  OS -. price and stock .-> PS
  NS -. internal call .-> US
  AI -. HTTPS .-> LLM[(LLM API)]
  US & PS & OS & PAY & NS & AI --> DB[(MySQL, one database per service)]
```

More diagrams, including the AWS layout: [docs/architecture.md](docs/architecture.md).

**Stack:** Python 3.12, FastAPI, SQLAlchemy, MySQL 8.4, AWS SQS, Nginx, Docker Compose,
plain HTML/CSS/JavaScript, Terraform, GitHub Actions (OIDC, ECR, SSM), CloudWatch, Grafana,
pytest, Newman, Locust.

## Run it locally

You need Docker Desktop, and AWS SQS queues with a key that may use them.

```powershell
Copy-Item .env.example .env          # then fill in real values
docker compose up -d --build --wait
python scripts/load_olist.py         # after downloading the CSVs into data/olist/
python scripts/load_reviews.py       # reviews for the AI assistant
```

Open <http://localhost:8080>. The API is under <http://localhost:8080/api>.

`docker compose down` keeps your data. `docker compose down -v` **deletes the database**.

### API routes

| Route | Service | Notes |
|---|---|---|
| `/api/users/*` | user | `register` and `login` are limited to 1 request/s |
| `/api/products*` | product | Read-only from outside. Writes need the internal key |
| `/api/orders*` | order | |
| `/api/payments*` | payment | |
| `/api/notifications*` | notification | |
| `/api/ai*` | ai | Stricter rate limit |
| `/api/health/<name>` | each | |

## How an order works

1. `POST /api/orders` reads the real price from product-service, reserves stock, saves the order as
   `PENDING`, publishes `order.created` and answers at once.
2. payment-service charges it (orders over `PAYMENT_MAX_AMOUNT` are declined) and publishes the result.
3. order-service marks it `PAID`, or `CANCELLED` and gives the stock back.
4. notification-service records the message to the customer (email is simulated).

The gateway's `X-Request-ID` travels through every log line and queue message.

## Resilience

| Pattern | Where |
|---|---|
| Timeouts | gateway and every outbound call |
| Retry with backoff and jitter | service-to-service reads, LLM calls, queue redelivery |
| Circuit breaker | order to product, notification to user, AI to LLM |
| Dead-letter queues | all three queues, after 3 failed receives |
| Idempotent consumers | unique `order_id` and `event_id`, status checks |
| Graceful degradation | the shop works without the AI service |

## Testing

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_tests.ps1     # pytest in python:3.12-slim
python scripts\chaos\run_chaos.py                                  # break the local stack on purpose
powershell -ExecutionPolicy Bypass -File scripts\load\run_load_test.ps1
docker run --rm -v "${PWD}/postman:/etc/newman" postman/newman run shopsphere.postman_collection.json -e shopsphere.postman_environment.json --env-var baseUrl=http://host.docker.internal:8080/api --delay-request 400
```

`scripts/tests/test_deploy.sh` checks the deploy and rollback paths with fake `docker` and `aws`
commands; CI runs it on every push.

## CI/CD

```mermaid
flowchart LR
  P[Push] --> T[Tests] & V[Lint, validate, secret scan] & S[Image scan]
  T & V & S --> M{main?}
  M -- yes --> B[Push 7 images to ECR] --> R{Server running?}
  R -- yes --> D[Deploy over SSM + smoke tests] -- fail --> RB[Roll back]
  R -- no --> K[Skip with a warning]
```

GitHub holds no secrets, only three repository variables: `AWS_REGION`, `AWS_ROLE_ARN`,
`EC2_INSTANCE_ID`. Production settings are in SSM Parameter Store under `/shopsphere/prod/`.

## AWS, operations and monitoring

- Infrastructure: [infra/terraform](infra/terraform/README.md)
- Metrics, alarms and Grafana: [monitoring](monitoring/README.md)
- On the server: `cat /opt/shopsphere/.deployed_tag`,
  `sudo -u ec2-user bash /opt/shopsphere/scripts/deploy.sh <sha>`,
  `tail -n 100 /var/log/shopsphere-deploy.log`, `scripts/load_olist_prod.sh`,
  `scripts/load_reviews_prod.sh`, `scripts/backup_mysql.sh`
- Security model and open items: [docs/security.md](docs/security.md)

## Limits

- Payments and emails are simulated.
- The site is served over HTTP, restricted to the owner's IP address.
- Production load testing and the bad-deploy drill on the real server are not done yet.
