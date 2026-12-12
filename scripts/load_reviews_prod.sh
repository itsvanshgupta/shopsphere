#!/usr/bin/env bash
set -euo pipefail

# Run load_reviews.py inside a python:3.12-slim container attached to the
# active Docker Compose network (assumes Olist CSVs are already synced from S3).

APP_DIR="/opt/shopsphere"
ENV_FILE="${APP_DIR}/.env"
REVIEWS_CSV="${APP_DIR}/data/olist/olist_order_reviews_dataset.csv"

if [ ! -f "$ENV_FILE" ]; then
  echo "Missing ${ENV_FILE}; deploy or run render_env.sh first."
  exit 1
fi

if [ ! -f "$REVIEWS_CSV" ]; then
  echo "Missing ${REVIEWS_CSV}; run load_olist_prod.sh (or aws s3 sync) first."
  exit 1
fi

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
  sh -c "pip install -q -r scripts/requirements-loader.txt && python scripts/load_reviews.py"
