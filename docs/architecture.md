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
```

1. All customer traffic enters through a single public entry point: the Nginx API Gateway on port `8080`.
2. The microservices and MySQL run inside the private `shopsphere-net` Docker network and are not exposed directly to the public.
3. Nginx routes `/api/users/`, `/api/products`, and `/api/orders` to the matching FastAPI container while enforcing rate limits and attaching `X-Request-ID`.
4. The Order Service calls the Product Service directly over the Docker network to fetch real prices and reserve stock before saving an order.
5. Each service reads and writes only its own database (`userdb`, `productdb`, `orderdb`) inside MySQL.
