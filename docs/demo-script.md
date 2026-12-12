# Demo video script (about 4 minutes)

| Time | Show | Say |
|---|---|---|
| 0:00 | Home page | What ShopSphere is and the data behind it |
| 0:30 | [Architecture diagram](architecture.md) | Six services, one database each, three queues |
| 1:00 | Add to cart, place an order, watch it become `PAID` | The order answers at once; payment and notification follow through SQS |
| 1:40 | `docker compose stop payment-service`, place an order, then `start` | The order waits in the queue and nothing is lost |
| 2:20 | Ask the Store | Answers cite real reviews; off-topic questions are refused |
| 2:50 | Insights and Status pages, CloudWatch or Grafana | How the system is observed |
| 3:20 | A GitHub Actions run | Tests, scans, images, deploy, rollback |
| 3:45 | [Load test report](load-test-report.md) | The bottleneck you found and fixed |
