#!/usr/bin/env bash
set -euo pipefail

# Dump all 5 ShopSphere MySQL databases, compress with gzip, and upload to S3.
umask 077

APP_DIR="/opt/shopsphere"
ENV_FILE="${APP_DIR}/.env"

if [ ! -f "$ENV_FILE" ]; then
  echo "Missing ${ENV_FILE}; run render_env.sh first."
  exit 1
fi

DB_ROOT_PASSWORD="$(grep -E '^DB_ROOT_PASSWORD=' "$ENV_FILE" | head -n1 | cut -d'=' -f2-)"
S3_BUCKET="$(grep -E '^S3_BUCKET=' "$ENV_FILE" | head -n1 | cut -d'=' -f2-)"
AWS_REGION="$(grep -E '^AWS_REGION=' "$ENV_FILE" | head -n1 | cut -d'=' -f2-)"
AWS_REGION="${AWS_REGION:-ap-south-1}"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="/tmp/shopsphere-backup-${TIMESTAMP}.sql.gz"

trap 'rm -f "$BACKUP_FILE"' EXIT

# Pass MYSQL_PWD via docker exec -e so the password never appears in process args.
docker exec -e MYSQL_PWD="$DB_ROOT_PASSWORD" shopsphere-mysql \
  mysqldump -u root --single-transaction \
  --databases userdb productdb orderdb paymentdb notificationdb | gzip > "$BACKUP_FILE"

aws s3 cp "$BACKUP_FILE" "s3://${S3_BUCKET}/backups/${TIMESTAMP}.sql.gz" --region "$AWS_REGION"
echo "Backup uploaded to s3://${S3_BUCKET}/backups/${TIMESTAMP}.sql.gz"
