# Useful values printed after terraform apply.

output "public_ip" {
  description = "Static Elastic IP address of the ShopSphere EC2 server."
  value       = aws_eip.server.public_ip
}

output "instance_id" {
  description = "EC2 instance ID."
  value       = aws_instance.server.id
}

output "ssh_command" {
  description = "Ready-to-run SSH command to connect to the EC2 server."
  value       = "ssh -i ${trimsuffix(var.public_key_path, ".pub")} ec2-user@${aws_eip.server.public_ip}"
}

output "sqs_main_queue_urls" {
  description = "URLs of the 3 production main SQS queues."
  value       = { for name, queue in aws_sqs_queue.main : name => queue.url }
}

output "sqs_dlq_urls" {
  description = "URLs of the 3 production dead-letter queues."
  value       = { for name, queue in aws_sqs_queue.dlq : name => queue.url }
}

output "s3_bucket_name" {
  description = "Name of the private S3 bucket for Olist data and DB backups."
  value       = aws_s3_bucket.data.bucket
}

output "instance_role_name" {
  description = "Name of the IAM role attached to the EC2 instance."
  value       = aws_iam_role.ec2_role.name
}

output "ecr_registry" {
  description = "Base ECR registry hostname for docker login and image tags."
  value       = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com"
}

output "ecr_repository_urls" {
  description = "Full ECR repository URLs for each service and the gateway."
  value       = { for name, repo in aws_ecr_repository.services : name => repo.repository_url }
}

output "github_actions_role_arn" {
  description = "ARN of the IAM role assumed by GitHub Actions via OIDC."
  value       = aws_iam_role.github_actions.arn
}

output "cloudwatch_dashboard_name" {
  description = "Name of the CloudWatch production monitoring dashboard."
  value       = aws_cloudwatch_dashboard.prod.dashboard_name
}

output "sns_topic_arn" {
  description = "ARN of the SNS topic used for CloudWatch alarm email notifications."
  value       = aws_sns_topic.alerts.arn
}

output "cloudwatch_log_group_names" {
  description = "Map of service names to their CloudWatch log group names."
  value       = { for name, lg in aws_cloudwatch_log_group.services : name => lg.name }
}
