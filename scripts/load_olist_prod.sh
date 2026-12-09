#!/usr/bin/env bash
set -euo pipefail

# Sync Olist CSV files from S3 and run load_olist.py inside a python:3.12-slim
# container attached to the active Docker Compose network.

APP_DIR="/opt/shopsphere"
ENV_FILE="${APP_DIR}/.env"

if [ ! -f "$ENV_FILE" ]; then
  echo "Missing ${ENV_FILE}; deploy or run render_env.sh first."
  exit 1
fi

S3_BUCKET="$(grep -E '^S3_BUCKET=' "$ENV_FILE" | head -n1 | cut -d'=' -f2-)"
AWS_REGION="$(grep -E '^AWS_REGION=' "$ENV_FILE" | head -n1 | cut -d'=' -f2-)"
AWS_REGION="${AWS_REGION:-ap-south-1}"

mkdir -p "${APP_DIR}/data/olist"
aws s3 sync "s3://${S3_BUCKET}/data/olist/" "${APP_DIR}/data/olist/" --region "$AWS_REGION"

COMPOSE_NET="$(docker network ls --filter 'name=shopsphere-net' --format '{{.Name}}' | head -n1)"
if [ -z "$COMPOSE_NET" ]; then
  echo "Could not find Docker network matching 'shopsphere-net'. Is the stack running?"
  exit 1
fi

echo "Using Docker network: ${COMPOSE_NET}"
docker run --rm \
  --network "$COMPOSE_NET" \
  -v "${APP_DIR}:/work" \
  -w /work \
  python:3.12-slim \
  sh -c "pip install -q -r scripts/requirements-loader.txt && python scripts/load_olist.py"
