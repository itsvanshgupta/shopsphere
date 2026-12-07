# Run: uvicorn main:app --reload --port 8003

from fastapi import FastAPI

app = FastAPI(title="order-service")


@app.get("/health")
def health():
    return {"service": "order-service", "status": "ok"}
