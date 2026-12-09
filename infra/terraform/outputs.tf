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
