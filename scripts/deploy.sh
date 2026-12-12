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

# Read the previous good commit SHA before checking out the new commit.
PREV_TAG=""
if [ -f "${APP_DIR}/.deployed_tag" ]; then
  PREV_TAG="$(tr -d '[:space:]' < "${APP_DIR}/.deployed_tag")"
fi

git fetch origin main
git checkout -f "$TARGET_SHA"

prepare_runtime_env() {
  # Render /opt/shopsphere/.env from AWS SSM Parameter Store.
  bash "${APP_DIR}/scripts/render_env.sh"

  # Read only the non-secret ECR registry and region from .env for docker login.
  ECR_REGISTRY="$(grep -E '^ECR_REGISTRY=' "${APP_DIR}/.env" | head -n1 | cut -d'=' -f2-)"
  AWS_REGION="$(grep -E '^AWS_REGION=' "${APP_DIR}/.env" | head -n1 | cut -d'=' -f2-)"
  AWS_REGION="${AWS_REGION:-ap-south-1}"

  aws ecr get-login-password --region "$AWS_REGION" | \
    docker login --username AWS --password-stdin "$ECR_REGISTRY"
}

prepare_runtime_env

wait_for_healthy() {
  # Wait for all required containers; ai-service is optional and never blocks the shop.
  # A nice-to-have feature must never take the whole shop down (graceful degradation).
  local deadline=$(( $(date +%s) + 180 ))
  local ai_state="missing"
  while [ "$(date +%s)" -lt "$deadline" ]; do
    local cids
    cids="$(docker compose -f docker-compose.prod.yml ps -q)"
    if [ -n "$cids" ]; then
      local all_ready=1
      ai_state="missing"
      while IFS= read -r cid; do
        local svc state
        svc="$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$cid" 2>/dev/null || echo "")"
        state="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || echo "missing")"
        if [ "$svc" = "ai-service" ]; then
          ai_state="$state"
          continue
        fi
        if [ "$state" != "healthy" ] && [ "$state" != "running" ]; then
          all_ready=0
          break
        fi
      done <<< "$cids"
      if [ "$all_ready" -eq 1 ]; then
        if [ "$ai_state" != "healthy" ] && [ "$ai_state" != "running" ] && [ "$ai_state" != "missing" ]; then
          echo "WARNING: optional service ai-service is ${ai_state}; continuing with graceful degradation"
        fi
        return 0
      fi
    fi
    sleep 5
  done
  echo "Timed out waiting for required containers to become healthy after 180s"
  return 1
}

run_smoke_tests() {
  local required_endpoints=(
    "http://localhost/health"
    "http://localhost/api/health/user"
    "http://localhost/api/health/product"
    "http://localhost/api/health/order"
    "http://localhost/api/health/payment"
    "http://localhost/api/health/notification"
  )
  for url in "${required_endpoints[@]}"; do
    local code
    code="$(curl -fsS -o /dev/null -w "%{http_code}" "$url" || echo "000")"
    if [ "$code" != "200" ]; then
      echo "Smoke test failed for ${url} (HTTP ${code})"
      return 1
    fi
    echo "Smoke test OK: ${url} -> 200"
  done

  # Optional AI health check: warn on failure, never roll back the core shop.
  local ai_url="http://localhost/api/health/ai"
  local ai_code
  ai_code="$(curl -fsS -o /dev/null -w "%{http_code}" "$ai_url" || echo "000")"
  if [ "$ai_code" = "200" ]; then
    echo "Smoke test OK (optional): ${ai_url} -> 200"
  else
    echo "WARNING: Optional smoke test failed for ${ai_url} (HTTP ${ai_code}); continuing with graceful degradation"
  fi
  return 0
}

ensure_databases() {
  # Design choice (Database setup order):
  # An already-initialized MySQL volume skips /docker-entrypoint-initdb.d/init.sql.
  # Starting all containers together lets new services (like ai-service) boot and crash
  # before new databases or grants exist. So we start ONLY MySQL first, wait until it is
  # healthy, run ensure_databases.sql, and abort deployment immediately if that fails.
  echo "Starting MySQL container first (before backend services)..."
  if ! docker compose -f docker-compose.prod.yml up -d mysql; then
    echo "ERROR: Failed to start MySQL container."
    return 1
  fi

  local deadline=$(( $(date +%s) + 120 ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    local cid
    cid="$(docker compose -f docker-compose.prod.yml ps -q mysql)"
    if [ -n "$cid" ]; then
      local state
      state="$(docker inspect --format '{{.State.Health.Status}}' "$cid" 2>/dev/null || echo "missing")"
      if [ "$state" = "healthy" ]; then
        echo "MySQL is healthy; running infra/mysql/ensure_databases.sql..."
        # Use MYSQL_ROOT_PASSWORD already inside the container (never logged on host CLI).
        # shellcheck disable=SC2016
        if ! docker exec -i "$cid" \
          sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root' \
          < "${APP_DIR}/infra/mysql/ensure_databases.sql"; then
          echo "ERROR: Database setup failed while running infra/mysql/ensure_databases.sql."
          return 1
        fi
        echo "databases ensured"
        return 0
      fi
    fi
    sleep 3
  done

  echo "ERROR: Timed out waiting for MySQL to become healthy before database setup."
  return 1
}

ensure_cloudwatch_agent() {
  # Install and configure the CloudWatch host agent on EC2.
  # Any failure here only warns so monitoring setup never blocks an app deploy.
  local cfg_src="${APP_DIR}/monitoring/cloudwatch-agent.json"
  local cfg_dest="/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json"
  local cw_ctl="/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl"

  if [ ! -f "$cfg_src" ]; then
    echo "WARNING: ${cfg_src} not found; skipping CloudWatch agent setup."
    return 0
  fi

  if [ ! -x "$cw_ctl" ] && ! rpm -q amazon-cloudwatch-agent >/dev/null 2>&1; then
    echo "Installing amazon-cloudwatch-agent..."
    if ! sudo dnf install -y amazon-cloudwatch-agent; then
      echo "WARNING: Failed to install amazon-cloudwatch-agent; continuing deployment."
      return 0
    fi
  fi

  if ! sudo install -D -m 0644 "$cfg_src" "$cfg_dest"; then
    echo "WARNING: Failed to copy CloudWatch agent config; continuing deployment."
    return 0
  fi

  if ! sudo "$cw_ctl" -a fetch-config -m ec2 -s -c "file:${cfg_dest}"; then
    echo "WARNING: Failed to start/restart amazon-cloudwatch-agent; continuing deployment."
    return 0
  fi

  echo "CloudWatch agent configured and running."
  return 0
}

check_log_groups() {
  # Warn if expected CloudWatch Log Groups do not exist (awslogs-create-group is false).
  local expected_groups=(
    "/shopsphere/prod/mysql"
    "/shopsphere/prod/user-service"
    "/shopsphere/prod/product-service"
    "/shopsphere/prod/order-service"
    "/shopsphere/prod/payment-service"
    "/shopsphere/prod/notification-service"
    "/shopsphere/prod/ai-service"
    "/shopsphere/prod/gateway"
  )
  local existing
  if ! existing="$(aws logs describe-log-groups \
    --log-group-name-prefix "/shopsphere/prod/" \
    --region "$AWS_REGION" \
    --query "logGroups[].logGroupName" \
    --output text 2>/dev/null)"; then
    echo "WARNING: Could not verify CloudWatch log groups in ${AWS_REGION}; continuing deployment."
    return 0
  fi

  local group
  for group in "${expected_groups[@]}"; do
    if ! grep -Fxq "$group" < <(printf '%s\n' "$existing" | tr '\t' '\n'); then
      echo "WARNING: CloudWatch log group missing: ${group} (create via Terraform)"
    fi
  done
  return 0
}

deploy_tag() {
  local tag="$1"
  export IMAGE_TAG="$tag"
  # Note: because deploy_tag is called inside 'if ! ...', bash disables set -e here.
  # Every critical step checks '|| return 1' explicitly so any error triggers rollback.
  docker compose -f docker-compose.prod.yml pull || return 1
  ensure_databases || return 1
  ensure_cloudwatch_agent
  check_log_groups
  echo "Starting all services..."
  docker compose -f docker-compose.prod.yml up -d --remove-orphans || return 1
  wait_for_healthy || return 1
  run_smoke_tests || return 1
}

rollback_to_commit() {
  local prev_sha="$1"
  # Design choice (Atomic rollback): restoring only IMAGE_TAG leaves new docker-compose.prod.yml
  # definitions in place (which can reference new services, env vars, or nginx routes). Checking
  # out the previous commit, re-rendering .env, logging into ECR, and running with --remove-orphans
  # restores code, compose config, and images together and removes newly added containers.
  echo "Attempting rollback to ${prev_sha}..."
  git checkout -f "$prev_sha" || return 1
  prepare_runtime_env || return 1
  export IMAGE_TAG="$prev_sha"
  docker compose -f docker-compose.prod.yml pull || true
  ensure_databases || return 1
  docker compose -f docker-compose.prod.yml up -d --remove-orphans || return 1
  wait_for_healthy || return 1
  run_smoke_tests || return 1
  return 0
}

if ! deploy_tag "$TARGET_SHA"; then
  echo "Deploy of ${TARGET_SHA} failed."
  if [ -z "$PREV_TAG" ]; then
    echo "No previous deployed commit recorded in .deployed_tag; rollback skipped, manual action needed."
  elif [ "$PREV_TAG" = "$TARGET_SHA" ]; then
    echo "Previous deployed commit matches ${TARGET_SHA}; no earlier version to roll back to, manual action needed."
  else
    if rollback_to_commit "$PREV_TAG"; then
      echo "ROLLED BACK to ${PREV_TAG}"
    else
      echo "ROLLBACK FAILED, manual action needed"
    fi
  fi
  exit 1
fi

printf '%s\n' "$TARGET_SHA" > "${APP_DIR}/.deployed_tag"
docker image prune -f

ELAPSED=$(( $(date +%s) - START_TIME ))
echo "DEPLOYED ${TARGET_SHA} in ${ELAPSED}s"
