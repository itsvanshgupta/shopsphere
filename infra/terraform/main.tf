# AWS Provider configuration, shared tags, and lookup data sources.

provider "aws" {
  region = var.region

  # Automatically attach these tags to every AWS resource created by Terraform.
  default_tags {
    tags = {
      Project     = var.project
      Environment = "prod"
      ManagedBy   = "terraform"
    }
  }
}

# Current AWS account ID (used to build globally unique bucket names and SQS ARNs).
data "aws_caller_identity" "current" {}

# Available Availability Zones in the chosen region (we use the first one).
data "aws_availability_zones" "available" {
  state = "available"
}

# Latest Amazon Linux 2023 x86_64 AMI ID fetched dynamically from AWS SSM Parameter Store.
data "aws_ssm_parameter" "al2023_ami" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

locals {
  # Fall back to ssh_allowed_cidr until HTTP is opened publicly after Day 15 hardening.
  http_cidr   = coalesce(var.http_allowed_cidr, var.ssh_allowed_cidr)
  bucket_name = "${var.project}-${data.aws_caller_identity.current.account_id}-${var.region}"
}
