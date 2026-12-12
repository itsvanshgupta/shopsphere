#!/usr/bin/env bash
# Fail if anything that looks like a real key is in a file git would publish.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# AWS access key id, OpenAI-style key, Google API key, Groq key, private key block.
PATTERN='AKIA[0-9A-Z]{16}|(^|[^A-Za-z])sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,}|BEGIN [A-Z ]*PRIVATE KEY'

# Tracked and untracked files, but not ignored ones (.env stays private and local).
MATCHES=$(git ls-files -z --cached --others --exclude-standard \
  | xargs -0 grep -IlE "$PATTERN" -- 2>/dev/null \
  | grep -v '^scripts/check_secrets.sh$' || true)

if [ -n "$MATCHES" ]; then
  echo "WARNING: possible secrets in these files (values are not printed):"
  echo "$MATCHES"
  exit 1
fi

echo "OK: no secret patterns found."
