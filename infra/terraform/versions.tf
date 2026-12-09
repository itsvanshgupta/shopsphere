# Terraform and provider version constraints for ShopSphere AWS infrastructure.
# Using local state for now so everything runs with zero extra AWS setup.
# For team/production use, add a remote S3 backend block here, for example:
#
#   backend "s3" {
#     bucket       = "shopsphere-terraform-state"
#     key          = "prod/terraform.tfstate"
#     region       = "ap-south-1"
#     use_lockfile = true
#   }

terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}
