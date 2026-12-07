# Use a lightweight official Python 3.12 image
FROM python:3.12-slim

# Store application files in /app
WORKDIR /app

# Print Python logs immediately without buffering
ENV PYTHONUNBUFFERED=1

# Copy requirements first so Docker caches installed packages between code edits
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Create a non-root user for better container security
RUN useradd --create-home --shell /bin/bash appuser

# Copy service source code and give ownership to appuser
COPY --chown=appuser:appuser . .

# Switch from root to the non-root user
USER appuser

# Document the port this service listens on
EXPOSE 8001

# Start FastAPI with Uvicorn listening on all container network interfaces
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001"]
