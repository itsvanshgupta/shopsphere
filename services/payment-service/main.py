# Run: uvicorn main:app --reload --port 8004

from fastapi import FastAPI

app = FastAPI(title="payment-service")


@app.get("/health")
def health():
    return {"service": "payment-service", "status": "ok"}
