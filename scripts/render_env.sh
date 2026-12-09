#!/usr/bin/env bash
set -euo pipefail

# Restrict file permissions to owner read/write only (600) so secrets stay private.
umask 077

AWS_REGION="${AWS_REGION:-ap-south-1}"
SSM_PATH="/shopsphere/prod"
OUTPUT_FILE="${OUTPUT_FILE:-/opt/shopsphere/.env}"
TMP_FILE="${OUTPUT_FILE}.tmp"

mkdir -p "$(dirname "$OUTPUT_FILE")"

# Read the AWS account ID via the EC2 instance role to build ECR_REGISTRY.
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"

# Fetch all production parameters (including decrypted SecureStrings) without printing them.
PARAMS_JSON="$(aws ssm get-parameters-by-path \
  --path "$SSM_PATH" \
  --recursive \
  --with-decryption \
  --region "$AWS_REGION" \
  --output json)"

printf '%s' "$PARAMS_JSON" | python3 -c '
import json, sys
data = json.load(sys.stdin)
items = sorted(data.get("Parameters", []), key=lambda p: p["Name"])
for p in items:
    key = p["Name"].rsplit("/", 1)[-1]
    val = p["Value"]
    print(f"{key}={val}")
' > "$TMP_FILE"

{
  echo "DB_HOST=mysql"
  echo "DB_PORT=3306"
  echo "ECR_REGISTRY=${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
} >> "$TMP_FILE"

mv "$TMP_FILE" "$OUTPUT_FILE"
echo "Rendered ${OUTPUT_FILE} from ${SSM_PATH} (values hidden)"
