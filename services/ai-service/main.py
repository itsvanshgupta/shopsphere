# Run: uvicorn main:app --reload --port 8006

from fastapi import FastAPI

app = FastAPI(title="ai-service")


@app.get("/health")
def health():
    return {"service": "ai-service", "status": "ok"}
