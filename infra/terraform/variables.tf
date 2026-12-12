# Input variables for ShopSphere AWS infrastructure.

variable "region" {
  description = "AWS region where all resources will be created."
  type        = string
  default     = "ap-south-1"
}

variable "project" {
  description = "Project prefix used for resource names and tags."
  type        = string
  default     = "shopsphere"
}

variable "instance_type" {
  description = "EC2 instance type (restricted to free-plan-eligible sizes)."
  type        = string
  default     = "t3.small"

  validation {
    condition = contains([
      "t3.micro",
      "t3.small",
      "t4g.micro",
      "t4g.small",
      "c7i-flex.large",
      "m7i-flex.large",
    ], var.instance_type)
    error_message = "instance_type must be one of: t3.micro, t3.small, t4g.micro, t4g.small, c7i-flex.large, m7i-flex.large."
  }
}

variable "ssh_allowed_cidr" {
  description = "Single IPv4 CIDR allowed to SSH (port 22), e.g. 203.0.113.10/32."
  type        = string

  validation {
    condition = (
      can(regex("^([0-9]{1,3}\\.){3}[0-9]{1,3}/32$", var.ssh_allowed_cidr)) &&
      can(cidrhost(var.ssh_allowed_cidr, 0))
    )
    error_message = "ssh_allowed_cidr must be a valid single-IP CIDR ending in /32 (e.g. 1.2.3.4/32)."
  }
}

variable "http_allowed_cidr" {
  description = "IPv4 CIDR allowed to reach HTTP port 80. Defaults to ssh_allowed_cidr when null."
  type        = string
  default     = null
  nullable    = true

  # I will open it to 0.0.0.0/0 only after my security hardening on Day 15.
  validation {
    condition     = var.http_allowed_cidr == null ? true : can(cidrsubnet(var.http_allowed_cidr, 0, 0))
    error_message = "http_allowed_cidr must be null or a valid IPv4 CIDR block."
  }
}

variable "public_key_path" {
  description = "Path to the SSH public key uploaded to EC2."
  type        = string
  default     = "~/.ssh/shopsphere-key.pub"
}

variable "volume_size_gb" {
  description = "Size of the encrypted gp3 root EBS volume in GB (max 30)."
  type        = number
  default     = 20

  validation {
    condition     = var.volume_size_gb >= 8 && var.volume_size_gb <= 30
    error_message = "volume_size_gb must be between 8 and 30 GB."
  }
}

variable "compose_version" {
  description = "Docker Compose plugin release tag installed on the EC2 server."
  type        = string
  # v5.8.0 was released on 2026-11-17 on github.com/docker/compose/releases,
  # making it the latest stable release that is at least 2 weeks old (v5.8.1 is newer).
  default = "v5.8.0"
}

variable "github_repository" {
  description = "GitHub repository allowed to deploy via OIDC, in owner/repo format."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must be in 'owner/repo' format (e.g. alice/shopsphere)."
  }
}

variable "github_oidc_subject" {
  description = "Exact GitHub OIDC sub claim including permanent owner and repository IDs."
  type        = string
  default     = null
  nullable    = true
  # GitHub now puts the permanent owner and repository IDs inside the OIDC "sub"
  # claim, for example repo:OWNER@OWNER_ID/REPO@REPO_ID:ref:refs/heads/main,
  # so the old name-only form no longer matches.
}

variable "ecr_keep_images" {
  description = "Number of recent images to keep per ECR repository."
  type        = number
  default     = 5

  validation {
    condition     = var.ecr_keep_images >= 1
    error_message = "ecr_keep_images must be at least 1."
  }
}

variable "alert_email" {
  description = "Email address subscribed to CloudWatch alarm alerts via SNS."
  type        = string

  validation {
    condition     = strcontains(var.alert_email, "@")
    error_message = "alert_email must contain an '@' symbol (e.g. you@example.com)."
  }
}
