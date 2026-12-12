# Load test report

**Date:** 2026-12-12

## Setup

- **Where:** the local Docker Compose stack on a laptop (Docker given 12 CPUs and 7.4 GB RAM).
  These are **not** `t3.small` production numbers; the EC2 test is still to be done.
- **Tool:** Locust, running on the same machine, so it competes for CPU with the services.
- **Data:** Olist catalog (32,971 products) and about 99,500 orders in MySQL.
- **Queues:** real AWS SQS development queues.
- **Traffic mix:** about 80% browsing and search, 10% new orders, 10% order status and statistics.
  Each user waits 1 to 3 seconds between requests. AI calls are excluded.
- **Gateway rate limits** were raised for the test, because all virtual users share one IP.
- Each step ran for 2 minutes. This is shorter than the 5 minutes in the specification.

Run it again with:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\load\run_load_test.ps1 -Label myrun
```

## First run (before the fix)

| Users | Requests | Req/s | p50 | p95 | p99 | Errors |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 608 | 5.1 | 16 ms | 150 ms | 370 ms | 0% |
| 50 | 2,980 | 24.9 | 14 ms | 120 ms | 390 ms | 0% |
| 100 | 5,860 | 48.9 | 15 ms | 130 ms | 380 ms | 0% |
| 300 | 4,297 | 35.9 | 330 ms | 15,000 ms | 15,000 ms | **38.6%** |

## The bottleneck

At 300 users `product-service` stopped answering and was marked unhealthy. Its log showed
`QueuePool limit of size 5 overflow 10 reached, connection timed out`.

FastAPI runs normal (`def`) endpoints in up to 40 threads, but SQLAlchemy's default pool allows
only 15 database connections. Threads queued for a connection, requests hit the gateway's
15 second timeout, and even `/health` could not get a thread. MySQL itself was not the limit
(it peaked at 38 connections).

**Fix:** every service now uses `pool_size=10`, `max_overflow=30`, `pool_timeout=10`
(`DB_POOL_SIZE` and `DB_MAX_OVERFLOW` can override them).

## Before and after (300 users)

| Metric | Before | After |
|---|---:|---:|
| Requests served in 2 minutes | 4,297 | 14,935 |
| Throughput | 35.9 req/s | 124.7 req/s |
| p50 | 330 ms | 140 ms |
| p95 | 15,000 ms | 530 ms |
| p99 | 15,000 ms | 830 ms |
| Errors | 38.6% | 0% |

## What can honestly be claimed

- **100 concurrent users** with p95 of 130 ms and no errors (meets the "p95 under 500 ms, errors
  under 1%" target).
- **300 concurrent users** with no errors after the fix, at p95 530 ms, just over the latency target.
- `POST /orders` is the slowest path (p95 930 ms at 300 users) because it calls product-service
  twice per item and then publishes to SQS in another region of the network before answering.
