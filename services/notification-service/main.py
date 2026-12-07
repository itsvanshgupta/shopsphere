# Run: uvicorn main:app --reload --port 8005

from fastapi import FastAPI

app = FastAPI(title="notification-service")


@app.get("/health")
def health():
    return {"service": "notification-service", "status": "ok"}
