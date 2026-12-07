# User Service

Handles user registration, password hashing with `bcrypt`, JWT login authentication, and user profile lookups backed by MySQL (`userdb`).

## Endpoints

- `GET /health` — Returns service health status (`{"service": "user-service", "status": "ok"}`).
- `POST /users/register` — Registers a new user (minimum 8-character password, returns `409` if email already exists).
- `POST /users/login` — Verifies credentials and returns a JWT bearer `access_token`.
- `GET /users/me` — Returns the currently authenticated user's profile (requires `Authorization: Bearer <token>`).
- `GET /users/{user_id}` — Returns basic public user info (`id`, `full_name`) for other ShopSphere services.

## How to Run

1. Copy `.env.example` to `.env` at the repository root and set your passwords and `JWT_SECRET`.
2. Start MySQL from the repository root:
   ```powershell
   docker compose up -d
   ```
3. Install dependencies and start the service on port `8001`:
   ```powershell
   cd services/user-service
   pip install -r requirements.txt
   python -m uvicorn main:app --reload --port 8001
   ```
4. Open Swagger UI at `http://localhost:8001/docs`.
