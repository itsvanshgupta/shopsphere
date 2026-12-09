#!/usr/bin/env bash
set -euo pipefail

# Zero-downtime-style deployment script run on EC2 via AWS SSM.
# Usage: bash /opt/shopsphere/scripts/deploy.sh <git-sha>

if [ "$#" -lt 1 ] || [ -z "$1" ]; then
  echo "Usage: $0 <git-sha>"
  exit 1
fi

TARGET_SHA="$1"
APP_DIR="/opt/shopsphere"
REPO_URL="${REPO_URL:-https://github.com/itsvanshgupta/shopsphere.git}"
START_TIME="$(date +%s)"

# Write deployment logs to /var/log/shopsphere-deploy.log when writable.
LOG_FILE="/var/log/shopsphere-deploy.log"
if ! touch "$LOG_FILE" 2>/dev/null; then
  mkdir -p "$APP_DIR"
  LOG_FILE="${APP_DIR}/deploy.log"
  touch "$LOG_FILE"
fi
exec > >(tee -a "$LOG_FILE") 2>&1

echo "=== Starting deploy of ${TARGET_SHA} at $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

if [ ! -d "${APP_DIR}/.git" ]; then
  git clone "$REPO_URL" "$APP_DIR"
fi

cd "$APP_DIR"
git fetch origin main
git checkout -f "$TARGET_SHA"

# Render /opt/shopsphere/.env from AWS SSM Parameter Store.
bash "${APP_DIR}/scripts/render_env.sh"

# Read only the non-secret ECR registry and region from .env for docker login.
ECR_REGISTRY="$(grep -E '^ECR_REGISTRY=' "${APP_DIR}/.env" | head -n1 | cut -d'=' -f2-)"
AWS_REGION="$(grep -E '^AWS_REGION=' "${APP_DIR}/.env" | head -n1 | cut -d'=' -f2-)"
AWS_REGION="${AWS_REGION:-ap-south-1}"

aws ecr get-login-password --region "$AWS_REGION" | \
  docker login --username AWS --password-stdin "$ECR_REGISTRY"

PREV_TAG=""
if [ -f "${APP_DIR}/.deployed_tag" ]; then
  PREV_TAG="$(tr -d '[:space:]' < "${APP_DIR}/.deployed_tag")"
fi

wait_for_healthy() {
  local deadline=$(( $(date +%s) + 180 ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    local cids
    cids="$(docker compose -f docker-compose.prod.yml ps -q)"
    if [ -n "$cids" ]; then
      local all_ready=1
      while IFS= read -r cid; do
        local state
        state="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || echo "missing")"
        if [ "$state" != "healthy" ] && [ "$state" != "running" ]; then
          all_ready=0
          break
        fi
      done <<< "$cids"
      if [ "$all_ready" -eq 1 ]; then
        return 0
      fi
    fi
    sleep 5
  done
  echo "Timed out waiting for containers to become healthy after 180s"
  return 1
}

run_smoke_tests() {
  local endpoints=(
    "http://localhost/health"
    "http://localhost/api/health/user"
    "http://localhost/api/health/product"
    "http://localhost/api/health/order"
    "http://localhost/api/health/payment"
    "http://localhost/api/health/notification"
  )
  for url in "${endpoints[@]}"; do
    local code
    code="$(curl -fsS -o /dev/null -w "%{http_code}" "$url" || echo "000")"
    if [ "$code" != "200" ]; then
      echo "Smoke test failed for ${url} (HTTP ${code})"
      return 1
    fi
    echo "Smoke test OK: ${url} -> 200"
  done
  return 0
}

deploy_tag() {
  local tag="$1"
  export IMAGE_TAG="$tag"
  docker compose -f docker-compose.prod.yml pull
  docker compose -f docker-compose.prod.yml up -d --remove-orphans
  wait_for_healthy
  run_smoke_tests
}

if ! deploy_tag "$TARGET_SHA"; then
  echo "Deploy of ${TARGET_SHA} failed."
  if [ -n "$PREV_TAG" ] && [ "$PREV_TAG" != "$TARGET_SHA" ]; then
    echo "Attempting rollback to ${PREV_TAG}..."
    export IMAGE_TAG="$PREV_TAG"
    docker compose -f docker-compose.prod.yml pull || true
    docker compose -f docker-compose.prod.yml up -d --remove-orphans || true
    echo "ROLLED BACK to ${PREV_TAG}"
  fi
  exit 1
fi

printf '%s\n' "$TARGET_SHA" > "${APP_DIR}/.deployed_tag"
docker image prune -f

ELAPSED=$(( $(date +%s) - START_TIME ))
echo "DEPLOYED ${TARGET_SHA} in ${ELAPSED}s"
