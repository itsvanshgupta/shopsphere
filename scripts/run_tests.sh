#!/usr/bin/env bash
set -uo pipefail

# Prevent Git Bash on Windows from rewriting Linux container paths like /app
export MSYS_NO_PATHCONV=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICES=("user-service" "product-service" "order-service" "payment-service" "notification-service" "ai-service")

ANY_FAILURE=0
TOTAL_PASSED=0
TOTAL_FAILED=0
TOTAL_COVERED=0
TOTAL_STATEMENTS=0

SUMMARY_ROWS=()

for svc in "${SERVICES[@]}"; do
  SVC_PATH="$REPO_ROOT/services/$svc"
  echo ""
  echo "=== Testing $svc ==="

  TMP_OUT=$(mktemp)
  docker run --rm \
    -v "$SVC_PATH:/app" \
    -v shopsphere-pip-cache:/root/.cache/pip \
    -w /app \
    python:3.12-slim \
    sh -c "pip install -q -r requirements.txt -r requirements-dev.txt && pytest -q --cov=. --cov-report=term-missing --cov-report=json:coverage.json" \
    2>&1 | tee "$TMP_OUT"

  EXIT_CODE=${PIPESTATUS[0]}
  if [ "$EXIT_CODE" -ne 0 ]; then
    ANY_FAILURE=1
  fi

  PASSED=$(grep -oE '[0-9]+ passed' "$TMP_OUT" | tail -n1 | awk '{print $1}' || true)
  FAILED=$(grep -oE '[0-9]+ failed' "$TMP_OUT" | tail -n1 | awk '{print $1}' || true)
  ERRORS=$(grep -oE '[0-9]+ error' "$TMP_OUT" | tail -n1 | awk '{print $1}' || true)
  PASSED=${PASSED:-0}
  FAILED=$(( ${FAILED:-0} + ${ERRORS:-0} ))
  rm -f "$TMP_OUT"

  COV_FILE="$SVC_PATH/coverage.json"
  COVERED=0
  STATEMENTS=0
  PCT="0.0"
  if [ -f "$COV_FILE" ]; then
    read -r COVERED STATEMENTS PCT < <(
      python -c "import json; d=json.load(open('$COV_FILE'))['totals']; print(int(d['covered_lines']), int(d['num_statements']), round(float(d['percent_covered']), 1))"
    )
  fi

  TOTAL_PASSED=$((TOTAL_PASSED + PASSED))
  TOTAL_FAILED=$((TOTAL_FAILED + FAILED))
  TOTAL_COVERED=$((TOTAL_COVERED + COVERED))
  TOTAL_STATEMENTS=$((TOTAL_STATEMENTS + STATEMENTS))

  SUMMARY_ROWS+=("$(printf "%-22s | %-6s | %-6s | %s%%" "$svc" "$PASSED" "$FAILED" "$PCT")")
done

if [ "$TOTAL_STATEMENTS" -gt 0 ]; then
  TOTAL_PCT=$(python -c "print(round(($TOTAL_COVERED / $TOTAL_STATEMENTS) * 100, 1))")
else
  TOTAL_PCT="0.0"
fi

echo ""
echo "=== Test & Coverage Summary ==="
printf "%-22s | %-6s | %-6s | %s\n" "Service" "Passed" "Failed" "Coverage"
printf -- "-----------------------+--------+--------+---------\n"
for row in "${SUMMARY_ROWS[@]}"; do
  echo "$row"
done
printf -- "-----------------------+--------+--------+---------\n"
printf "%-22s | %-6s | %-6s | %s%%\n" "TOTAL" "$TOTAL_PASSED" "$TOTAL_FAILED" "$TOTAL_PCT"

if [ "$ANY_FAILURE" -ne 0 ] || [ "$TOTAL_FAILED" -gt 0 ]; then
  exit 1
fi
