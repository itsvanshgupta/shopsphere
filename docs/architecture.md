# ShopSphere Architecture

```mermaid
flowchart LR
    Customer["Customer"] --> Frontend["Frontend"]
    Frontend --> Gateway["API Gateway"]

    Gateway --> UserService["User Service (8001)"]
    Gateway --> ProductService["Product Service (8002)"]
    Gateway --> OrderService["Order Service (8003)"]
    Gateway --> PaymentService["Payment Service (8004)"]
    Gateway --> NotificationService["Notification Service (8005)"]
    Gateway --> AIService["AI Service (8006)"]

    OrderService --> SQS["SQS Queue"]
    SQS --> PaymentService
    SQS --> NotificationService

    AIService --> LLM["External LLM API"]
```

1. A customer interacts with the ShopSphere web frontend, which sends all backend requests through a single API Gateway.
2. The API Gateway routes incoming requests to the six microservices: User, Product, Order, Payment, Notification, and AI.
3. When an order is placed, the Order Service sends an event to an SQS Queue so downstream tasks happen asynchronously.
4. The Payment Service and Notification Service read from the SQS Queue to process payments and alert customers independently.
5. The AI Service connects to an external LLM API to provide intelligent product recommendations and shopping assistance.
