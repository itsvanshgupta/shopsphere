# Production AWS SQS standard queues and dead-letter queues (DLQs).
# Note: these are the production queues; the queues I made by hand are for local development.

locals {
  sqs_queues = toset([
    "order-created",
    "payment-result",
    "notifications",
  ])
}

# Dead-letter queues keep failed messages for 14 days so we can inspect and redrive them.
resource "aws_sqs_queue" "dlq" {
  for_each = local.sqs_queues

  name                      = "${var.project}-prod-${each.key}-dlq"
  message_retention_seconds = 1209600 # 14 days
}

# Main queues with 20-second long polling and 4-day message retention.
resource "aws_sqs_queue" "main" {
  for_each = local.sqs_queues

  name                       = "${var.project}-prod-${each.key}"
  visibility_timeout_seconds = 30
  message_retention_seconds  = 345600 # 4 days
  receive_wait_time_seconds  = 20
}

# Send a message to its matching DLQ after 3 failed delivery attempts.
resource "aws_sqs_queue_redrive_policy" "main" {
  for_each = local.sqs_queues

  queue_url = aws_sqs_queue.main[each.key].id
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq[each.key].arn
    maxReceiveCount     = 3
  })
}
