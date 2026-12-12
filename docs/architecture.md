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
        Gateway -->|"/api/ai*"| AIService["AI Service (:8006)"]

        OrderService -->|"HTTP (price & stock)"| ProductService
        NotificationService -->|"Internal HTTP (X-Internal-Key)"| UserService

        UserService --> MySQL[("MySQL 8.4 (:3306)\nuserdb | productdb | orderdb\npaymentdb | notificationdb | aidb")]
        ProductService --> MySQL
        OrderService --> MySQL
        PaymentService --> MySQL
        NotificationService --> MySQL
        AIService --> MySQL
    end

    AIService -->|"HTTPS REST (20s timeout + circuit breaker)"| LLM["External LLM API\n(Gemini / Groq)"]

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

1. All customer requests enter through the Nginx API Gateway on port `8080`, which routes public `/api/*` paths and never exposes internal endpoints like `/internal/users/{id}`. The same gateway serves the web UI from `/`. Product writes are not reachable from outside: order-service changes stock with the internal key.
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

## AWS Production Architecture (Terraform)

```mermaid
flowchart TB
    GH["GitHub Actions\n(main branch)"] -->|"1. OIDC AssumeRoleWithWebIdentity"| OIDC["IAM OIDC Provider\n+ Role (shopsphere-github-actions)"]
    GH -->|"2. Push immutable\nSHA-tagged images"| ECR["7 Private ECR Repos\n(shopsphere/*)"]
    GH -->|"3. ssm:SendCommand\n(AWS-RunShellScript)"| SSM["AWS SSM\n+ Parameter Store (/shopsphere/prod/*)"]

    Admin["Developer / Customer"] -->|"SSH :22 (my /32 IP)\nHTTP :80"| IGW["Internet Gateway"]

    subgraph AWS["AWS Region: ap-south-1"]
        subgraph VPC["VPC (10.0.0.0/16)"]
            IGW --> PubSubnet["Public Subnet (10.0.1.0/24)"]
            subgraph SG["Security Group (shopsphere-server-sg)"]
                EC2["EC2 (Amazon Linux 2023 + Elastic IP)\nIMDSv2 hop limit = 2\nDocker + Compose (Gateway + Services + MySQL)"]
            end
            PubSubnet --> SG
        end

        IAM["IAM Role (shopsphere-ec2-role)\n+ Instance Profile"] -.->|"temporary creds"| EC2
        ECR -->|"pull images"| EC2
        SSM -->|"deploy commands &\nencrypted config"| EC2

        EC2 <-->|"SQS API"| SQS["3 Production SQS Queues\n+ 3 Dead-Letter Queues (-dlq)"]
        EC2 <-->|"data/ (read), backups/ (write)"| S3["Private S3 Bucket\n(SSE-S3, Public Access Blocked,\n30d backup lifecycle)"]
        EC2 -->|"awslogs + Custom & Host Metrics"| CW["Amazon CloudWatch\n8 Log Groups (/shopsphere/prod/*, 7d)\n10 Alarms | Dashboard | Logs Insights"]
        CW -->|"ALARM / OK"| SNS["SNS Topic (shopsphere-alerts)\nEmail Notifications"]
        EC2 -->|"AI RAG REST calls"| ProdLLM["External LLM API\n(Gemini / Groq)"]
    end

    Grafana["Local Grafana OSS (:3000 on Laptop)\nReads CloudWatch via Read-Only AWS Env"] -->|"Queries metrics & Logs Insights"| CW
```

1. All AWS infrastructure lives in `ap-south-1` inside a single VPC (`10.0.0.0/16`) and one public subnet (`10.0.1.0/24`) with an Internet Gateway (skipping a NAT Gateway to save ~$32/month).
2. A security group restricts SSH (`22`) to your `/32` IP and HTTP (`80`) to your allowed CIDR until post-hardening, while allowing outbound traffic for updates and AWS API calls.
3. GitHub Actions authenticates to AWS via OIDC (`shopsphere-github-actions`, locked strictly to `refs/heads/main`) with zero stored AWS keys, pushes immutable commit-SHA images to 7 private ECR repositories, and triggers deploys over AWS SSM (`AWS-RunShellScript`).
4. The EC2 server gets a static Elastic IP, an encrypted 20 GB `gp3` volume, 2 GB swap, Docker, and Docker Compose via `user_data`.
5. The EC2 instance uses `shopsphere-ec2-role` with IMDSv2 `hop_limit = 2` so containers reach temporary credentials, pull ECR images, and read encrypted `/shopsphere/prod/*` secrets via `render_env.sh`.
6. Production deploys run `docker-compose.prod.yml` (`deploy.sh`), ship JSON stdout logs via `awslogs` to 8 Terraform-managed log groups (`/shopsphere/prod/*`), flush custom (`ShopSphere`) and host (`ShopSphere/Host`) metrics to CloudWatch where 10 free-tier alarms notify `alert_email` via SNS, and can be viewed on both the `shopsphere-prod` CloudWatch dashboard and local Grafana (`monitoring/docker-compose.grafana.yml`).
