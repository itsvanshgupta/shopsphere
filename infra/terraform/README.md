# ShopSphere AWS Infrastructure (Terraform)

Provisions the production AWS infrastructure for ShopSphere in `ap-south-1` using Terraform (`>= 1.9`) and AWS Provider `~> 6.0`.

## What Is Built

- **Network (`network.tf`):** 1 VPC (`10.0.0.0/16` with DNS hostnames), 1 public subnet (`10.0.1.0/24`), 1 Internet Gateway, and a public route table (no NAT Gateway to avoid ~$32/month charges).
- **Security (`security.tf`):** 1 EC2 security group allowing inbound port `22` (SSH from your `/32` IP only), inbound port `80` (HTTP, defaulting to your IP until Day 15 hardening), and all outbound traffic.
- **IAM (`iam.tf`):** Role and instance profile `shopsphere-ec2-role` with least-privilege SQS, S3, ECR pull, and SSM Parameter Store (`/shopsphere/prod/*` + KMS decrypt) permissions plus `CloudWatchAgentServerPolicy` and `AmazonSSMManagedInstanceCore` (no IAM users or static AWS keys).
- **Container Registry (`ecr.tf`):** 7 private ECR repositories (`user-service`, `product-service`, `order-service`, `payment-service`, `notification-service`, `ai-service`, `gateway`) with immutable tags, scan-on-push, AES256 encryption, and lifecycle policies keeping the latest `ecr_keep_images` (`5`) images and expiring untagged images after 1 day.
- **CI/CD OIDC (`github_oidc.tf`):** GitHub Actions OIDC identity provider and `shopsphere-github-actions` role restricted strictly to `main` via exact `StringEquals` matching (supporting both `github_oidc_subject` and the legacy name-only form), granting ECR push + SSM `SendCommand` on the EC2 server without storing AWS access keys in GitHub.

> **GitHub OIDC `sub` Claim Note:** GitHub now embeds permanent numeric owner and repository IDs in the OIDC `sub` claim (for example, `repo:OWNER@OWNER_ID/REPO@REPO_ID:ref:refs/heads/main`), so the old name-only `repo:owner/repo:ref:refs/heads/main` format alone may fail with `Not authorized to perform sts:AssumeRoleWithWebIdentity`. Set `github_oidc_subject` in `terraform.tfvars` to the exact `sub` claim from your GitHub repository (or from a failed OIDC run log) while keeping `StringEquals` free of wildcards.
- **Compute (`ec2.tf`, `user_data.sh.tftpl`):** Amazon Linux 2023 (`x86_64`) EC2 instance (`t3.small` default) with encrypted 20 GB `gp3` volume, IMDSv2 with `hop_limit = 2` (so Docker containers can reach the IAM role), Elastic IP, 2 GB swap, Docker, and Docker Compose `v5.8.0`.
- **Messaging (`sqs.tf`):** 3 production SQS queues (`shopsphere-prod-order-created`, `shopsphere-prod-payment-result`, `shopsphere-prod-notifications`) with 20s long polling and 3 matching `-dlq` dead-letter queues (`maxReceiveCount = 3`).
- **Storage (`s3.tf`):** Private encrypted S3 bucket (`shopsphere-<account-id>-<region>`) blocking all public access and expiring `backups/` objects after 30 days.
- **Monitoring & Alerts (`monitoring.tf`):** 8 CloudWatch log groups (`/shopsphere/prod/*`, 7-day retention), an SNS alert topic (`shopsphere-alerts`) subscribed to `alert_email`, 10 free-tier CloudWatch alarms (3 DLQs, `order-created` age, EC2 status check, EC2 CPU, host memory & disk, `order-service` 5xx & p95 latency), the `shopsphere-prod` CloudWatch dashboard (8 widgets), and 2 saved Logs Insights queries (`Trace by id`, `Errors last hour`).

## Prerequisites & Finding Your IP

1. Generate an SSH key pair (once):
   ```powershell
   ssh-keygen -t ed25519 -f "$HOME\.ssh\shopsphere-key"
   ```
2. Find your current public IPv4 address:
   ```powershell
   (Invoke-RestMethod -Uri "https://checkip.amazonaws.com").Trim() + "/32"
   ```
3. Copy `terraform.tfvars.example` to `terraform.tfvars` and set `ssh_allowed_cidr` (your `/32` IP), `github_repository` (`owner/repo`), `github_oidc_subject`, and `alert_email` (`you@example.com`):
   ```powershell
   cd infra\terraform
   Copy-Item terraform.tfvars.example terraform.tfvars
   ```

## Terraform Commands

```powershell
# Download AWS provider plugins
terraform init

# Format all .tf files cleanly
terraform fmt

# Check syntax and variable/resource references
terraform validate

# Preview changes before creating anything
terraform plan

# Create infrastructure
terraform apply

# Tear down everything when you are done
terraform destroy
```

## Cost Warning

- **Stop the EC2 instance when not in use** (`aws ec2 stop-instances --instance-ids <id>` or AWS Console) so you do not pay hourly EC2 compute charges while idle.
- Note that AWS charges a small hourly fee for an attached/unattached **Elastic IP** even when an instance is stopped (and EBS storage is billed per GB-month). Run `terraform destroy` if you will not use the environment for several days.

## Troubleshooting

- **SSH connection times out:** Your home/ISP IP may have changed. Re-check `checkip.amazonaws.com`, update `ssh_allowed_cidr` in `terraform.tfvars`, and run `terraform apply`.
- **Public key error on `plan`/`apply`:** Confirm `~/.ssh/shopsphere-key.pub` exists or override `public_key_path` in `terraform.tfvars`.
- **Bootstrap didn't finish or Docker command missing:** SSH into the instance and inspect `/var/log/shopsphere-bootstrap.log` and `cloud-init status --wait`.
- **Containers inside EC2 get 403/timeout on AWS SDK calls:** Confirm `http_put_response_hop_limit = 2` in `ec2.tf` so Docker containers can reach IMDSv2.
- **Alarm emails not arriving:** Confirm the SNS subscription email sent to `alert_email` after `terraform apply`.
