# Run: uvicorn main:app --reload --port 8001

from fastapi import FastAPI

app = FastAPI(title="user-service")


@app.get("/health")
def health():
    return {"service": "user-service", "status": "ok"}
