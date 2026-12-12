#!/bin/sh
# Override the default rate limits without editing the image (used for load tests).
set -eu
conf=/etc/nginx/nginx.conf

apply() {
  zone="$1"
  rate="$2"
  [ -n "$rate" ] || return 0
  echo "$rate" | grep -Eq '^[0-9]+r/[sm]$' || { echo "Invalid rate for $zone: $rate" >&2; exit 1; }
  sed -i "s#zone=${zone}:10m rate=[0-9]*r/[sm]#zone=${zone}:10m rate=${rate}#" "$conf"
}

apply api_limit "${API_RATE:-}"
apply login_limit "${LOGIN_RATE:-}"
apply ai_limit "${AI_RATE:-}"
