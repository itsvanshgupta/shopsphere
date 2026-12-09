# Private S3 bucket for ShopSphere datasets and database backups.
# - data/    will hold the Olist CSV files
# - backups/ will hold database dumps (automatically deleted after 30 days)

resource "aws_s3_bucket" "data" {
  bucket = local.bucket_name

  tags = {
    Name = local.bucket_name
  }
}

# Block every form of public access so data and backups stay completely private.
resource "aws_s3_bucket_public_access_block" "data" {
  bucket = aws_s3_bucket.data.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Encrypt all objects at rest using AES-256 (SSE-S3).
resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Disable ACLs so the AWS account always owns every uploaded object.
resource "aws_s3_bucket_ownership_controls" "data" {
  bucket = aws_s3_bucket.data.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

# Automatically delete old backups under backups/ after 30 days to save storage costs.
resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id

  rule {
    id     = "expire-backups-after-30-days"
    status = "Enabled"

    filter {
      prefix = "backups/"
    }

    expiration {
      days = 30
    }
  }
}
