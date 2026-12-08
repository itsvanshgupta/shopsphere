# ShopSphere Architecture

```mermaid
flowchart LR
    Customer["Customer"] -->|"HTTP :8080"| Gateway["Nginx API Gateway (:8080)"]

    subgraph DockerNetwork["Docker Network (shopsphere-net)"]
        Gateway -->|"/api/users/*"| UserService["User Service (:8001)"]
        Gateway -->|"/api/products*"| ProductService["Product Service (:8002)"]
        Gateway -->|"/api/orders*"| OrderService["Order Service (:8003)"]

        OrderService -->|"HTTP (price & stock)"| ProductService

        UserService --> MySQL[("MySQL 8.4 (:3306)\nuserdb | productdb | orderdb")]
        ProductService --> MySQL
        OrderService --> MySQL
    end

    OrderService -->|"order.created event"| SQS["AWS SQS Queue\n(order-created)"]
    SQS -->|"after max retries"| DLQ["AWS SQS Dead-Letter Queue\n(order-created-dlq)"]
    SQS -->|"upcoming"| PaymentService["Payment Service (upcoming)"]
    SQS -->|"upcoming"| NotificationService["Notification Service (upcoming)"]
```

1. All customer traffic enters through the Nginx API Gateway on port `8080`, which routes requests to the services inside `shopsphere-net`.
2. When an order is created, the Order Service checks prices and reserves stock via the Product Service, saves the order in `orderdb`, and publishes an `order.created` event to AWS SQS.
3. The AWS SQS queue decouples order creation from slower downstream work so future Payment and Notification services can process orders asynchronously.
4. If SQS publishing fails after retries, the Order Service cancels the order, restores product stock, and returns HTTP `503`.
5. If a consumer fails repeatedly on a message, SQS automatically moves it to the Dead-Letter Queue (DLQ) for safe inspection instead of losing it.
