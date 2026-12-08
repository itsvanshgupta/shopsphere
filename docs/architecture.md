# ShopSphere Architecture

```mermaid
flowchart LR
    Customer["Customer"] -->|"HTTP :8080"| Gateway["Nginx API Gateway (:8080)"]

    subgraph DockerNetwork["Docker Network (shopsphere-net)"]
        Gateway -->|"/api/users/*"| UserService["User Service (:8001)"]
        Gateway -->|"/api/products*"| ProductService["Product Service (:8002)"]
        Gateway -->|"/api/orders*"| OrderService["Order Service (:8003)"]
        Gateway -->|"/api/payments*"| PaymentService["Payment Service (:8004)"]
        Gateway -->|"/api/notifications*"| NotificationService["Notification Service (:8005)"]
        Gateway -.->|"planned"| AIService["AI Service (:8006, upcoming)"]

        OrderService -->|"HTTP (price & stock)"| ProductService
        NotificationService -->|"Internal HTTP (X-Internal-Key)"| UserService

        UserService --> MySQL[("MySQL 8.4 (:3306)\nuserdb | productdb | orderdb\npaymentdb | notificationdb")]
        ProductService --> MySQL
        OrderService --> MySQL
        PaymentService --> MySQL
        NotificationService --> MySQL
    end

    OrderService -->|"order.created"| Q1["SQS: order-created"]
    Q1 -->|"retries exhausted"| DLQ1["DLQ: order-created-dlq"]
    Q1 --> PaymentService

    PaymentService -->|"payment.completed / payment.failed"| Q2["SQS: payment-result"]
    Q2 -->|"retries exhausted"| DLQ2["DLQ: payment-result-dlq"]
    Q2 --> OrderService

    OrderService -->|"order.confirmed / order.cancelled"| Q3["SQS: notifications"]
    Q3 -->|"retries exhausted"| DLQ3["DLQ: notifications-dlq"]
    Q3 --> NotificationService
```

1. All customer requests enter through the Nginx API Gateway on port `8080`, which routes public `/api/*` paths and never exposes internal endpoints like `/internal/users/{id}`.
2. When a user places an order, the Order Service checks prices and reserves stock via the Product Service, saves the order as `PENDING`, and publishes `order.created` to the first SQS queue.
3. The Payment Service consumes `order.created` idempotently (keyed by `order_id`), charges or rejects the order (`PAYMENT_MAX_AMOUNT`), and publishes `payment.completed` or `payment.failed` to `SQS_PAYMENT_RESULT_URL`.
4. The Order Service consumes the payment result, marks the order `PAID` (publishing `order.confirmed`) or restores stock and marks it `CANCELLED` (publishing `order.cancelled`) to `SQS_NOTIFICATIONS_URL`.
5. The Notification Service consumes notification events idempotently (keyed by `event_id`), fetches user contact info over the internal network with `X-Internal-Key`, and logs/records the email.
6. Every SQS queue is backed by a Dead-Letter Queue (DLQ) so messages that fail repeatedly are preserved for inspection while keeping the original `trace_id` end-to-end.

## Circuit Breaker State Machine

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN: consecutive dependency failures >= threshold
    OPEN --> HALF_OPEN: recovery_seconds elapsed
    HALF_OPEN --> CLOSED: trial call succeeds
    HALF_OPEN --> OPEN: trial call fails
```
