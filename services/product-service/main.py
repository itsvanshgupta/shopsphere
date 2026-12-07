# Run: uvicorn main:app --reload --port 8002

from fastapi import FastAPI

app = FastAPI(title="product-service")


@app.get("/health")
def health():
    return {"service": "product-service", "status": "ok"}
