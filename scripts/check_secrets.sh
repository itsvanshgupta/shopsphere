#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

MATCHES=$(grep -rnE \
  --exclude-dir=.git \
  --exclude-dir=venv \
  --exclude-dir=node_modules \
  --exclude-dir=__pycache__ \
  --exclude="check_secrets.sh" \
  "AKIA|sk-" "$REPO_ROOT" || true)

if [ -n "$MATCHES" ]; then
  echo "WARNING: Potential secrets detected (matched 'AKIA' or 'sk-'):"
  echo "$MATCHES"
  exit 1
fi

echo "OK: No secret patterns ('AKIA' or 'sk-') found."
