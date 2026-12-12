# CloudWatch Log Groups, SNS Alerts, 10 Free-Tier Alarms, Dashboard, and Logs Insights Queries.

locals {
  log_group_services = toset([
    "user-service",
    "product-service",
    "order-service",
    "payment-service",
    "notification-service",
    "ai-service",
    "gateway",
    "mysql",
  ])
}

# One log group per container with 7-day retention so logs stay inside free-tier storage.
# docker-compose.prod.yml sets awslogs-create-group = "false" and writes to these groups.
resource "aws_cloudwatch_log_group" "services" {
  for_each = local.log_group_services

  name              = "/${var.project}/prod/${each.key}"
  retention_in_days = 7
}

# SNS topic and email subscription for alarm alerts (confirm the subscription email after apply).
resource "aws_sns_topic" "alerts" {
  name = "${var.project}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# ---------------------------------------------------------------------------
# CloudWatch Alarms
# Exactly 10 alarms total (3 DLQ + 1 Queue Age + 1 EC2 Status + 1 EC2 CPU +
# 1 Host Mem + 1 Host Disk + 1 Order 5xx + 1 Order p95 Latency) — the AWS
# CloudWatch free-tier limit is 10 standard-resolution alarm metrics.
# ---------------------------------------------------------------------------

# 1-3 (3 alarms): Alert immediately if any dead-letter queue receives a failed message.
resource "aws_cloudwatch_metric_alarm" "dlq_visible" {
  for_each = local.sqs_queues

  alarm_name          = "${var.project}-prod-dlq-${each.key}-messages"
  alarm_description   = "One or more failed messages landed in ${each.key} DLQ."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"

  dimensions = {
    QueueName = aws_sqs_queue.dlq[each.key].name
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}

# 4: Alert if messages sit unprocessed in order-created queue for more than 5 minutes.
resource "aws_cloudwatch_metric_alarm" "order_created_age" {
  alarm_name          = "${var.project}-prod-order-created-queue-age"
  alarm_description   = "Oldest message in order-created queue is older than 300 seconds."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateAgeOfOldestMessage"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  comparison_operator = "GreaterThanThreshold"
  threshold           = 300
  treat_missing_data  = "notBreaching"

  dimensions = {
    QueueName = aws_sqs_queue.main["order-created"].name
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}

# 5: Alert if the EC2 instance fails AWS system or instance status checks.
resource "aws_cloudwatch_metric_alarm" "ec2_status_check" {
  alarm_name          = "${var.project}-prod-ec2-status-check-failed"
  alarm_description   = "EC2 instance failed system or instance health checks."
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    InstanceId = aws_instance.server.id
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}

# 6: Alert when EC2 CPU utilization stays above 80% for 10 minutes.
resource "aws_cloudwatch_metric_alarm" "ec2_high_cpu" {
  alarm_name          = "${var.project}-prod-ec2-high-cpu"
  alarm_description   = "EC2 average CPU utilization exceeded 80% for 10 minutes."
  namespace           = "AWS/EC2"
  metric_name         = "CPUUtilization"
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  comparison_operator = "GreaterThanThreshold"
  threshold           = 80
  treat_missing_data  = "notBreaching"

  dimensions = {
    InstanceId = aws_instance.server.id
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}

# 7: Alert when CloudWatch agent reports host memory usage above 85% for 10 minutes.
resource "aws_cloudwatch_metric_alarm" "host_high_memory" {
  alarm_name          = "${var.project}-prod-host-high-memory"
  alarm_description   = "EC2 host memory usage exceeded 85% for 10 minutes."
  namespace           = "ShopSphere/Host"
  metric_name         = "mem_used_percent"
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  comparison_operator = "GreaterThanThreshold"
  threshold           = 85
  treat_missing_data  = "notBreaching"

  dimensions = {
    InstanceId = aws_instance.server.id
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}

# 8: Alert when CloudWatch agent reports root disk usage above 80% for 10 minutes.
# How to verify exact dimensions in the AWS Console:
#   Open CloudWatch -> All metrics -> ShopSphere/Host -> "InstanceId, device, fstype, path"
#   and check the values emitted for "/" (Amazon Linux 2023 on t3.small uses nvme0n1p1 and xfs).
resource "aws_cloudwatch_metric_alarm" "host_high_disk" {
  alarm_name          = "${var.project}-prod-host-high-disk"
  alarm_description   = "Root volume (/) disk usage exceeded 80% for 10 minutes."
  namespace           = "ShopSphere/Host"
  metric_name         = "disk_used_percent"
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  comparison_operator = "GreaterThanThreshold"
  threshold           = 80
  treat_missing_data  = "notBreaching"

  dimensions = {
    InstanceId = aws_instance.server.id
    path       = "/"
    device     = "nvme0n1p1"
    fstype     = "xfs"
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}

# 9: Alert if order-service emits 5 or more HTTP 5xx errors in a 5-minute window.
resource "aws_cloudwatch_metric_alarm" "order_service_5xx" {
  alarm_name          = "${var.project}-prod-order-service-5xx"
  alarm_description   = "order-service had 5 or more 5xx errors within 5 minutes."
  namespace           = "ShopSphere"
  metric_name         = "Errors5xx"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 5
  treat_missing_data  = "notBreaching"

  dimensions = {
    Service = "order-service"
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}

# 10: Alert if order-service p95 latency stays above 1500 ms for 3 out of 5 minutes.
resource "aws_cloudwatch_metric_alarm" "order_service_high_latency" {
  alarm_name          = "${var.project}-prod-order-service-high-latency"
  alarm_description   = "order-service p95 latency exceeded 1500 ms for 3 of 5 minutes."
  namespace           = "ShopSphere"
  metric_name         = "LatencyMs"
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 3
  comparison_operator = "GreaterThanThreshold"
  threshold           = 1500
  treat_missing_data  = "notBreaching"

  dimensions = {
    Service = "order-service"
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}

# ---------------------------------------------------------------------------
# CloudWatch Dashboard (8 widgets)
# ---------------------------------------------------------------------------
resource "aws_cloudwatch_dashboard" "prod" {
  dashboard_name = "${var.project}-prod"

  dashboard_body = jsonencode({
    widgets = [
      {
        type   = "metric"
        x      = 0
        y      = 0
        width  = 12
        height = 6
        properties = {
          title  = "Requests per Minute by Service"
          region = var.region
          view   = "timeSeries"
          stat   = "Sum"
          period = 60
          metrics = [
            ["ShopSphere", "Requests", "Service", "user-service"],
            ["...", "product-service"],
            ["...", "order-service"],
            ["...", "payment-service"],
            ["...", "notification-service"],
            ["...", "ai-service"],
          ]
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 0
        width  = 12
        height = 6
        properties = {
          title  = "HTTP 5xx Errors per Minute by Service"
          region = var.region
          view   = "timeSeries"
          stat   = "Sum"
          period = 60
          metrics = [
            ["ShopSphere", "Errors5xx", "Service", "user-service"],
            ["...", "product-service"],
            ["...", "order-service"],
            ["...", "payment-service"],
            ["...", "notification-service"],
            ["...", "ai-service"],
          ]
        }
      },
      {
        type   = "metric"
        x      = 0
        y      = 6
        width  = 12
        height = 6
        properties = {
          title  = "p95 Latency (ms) by Service"
          region = var.region
          view   = "timeSeries"
          stat   = "p95"
          period = 60
          metrics = [
            ["ShopSphere", "LatencyMs", "Service", "user-service"],
            ["...", "product-service"],
            ["...", "order-service"],
            ["...", "payment-service"],
            ["...", "notification-service"],
            ["...", "ai-service"],
          ]
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 6
        width  = 12
        height = 6
        properties = {
          title  = "Orders Created & Payment Outcomes"
          region = var.region
          view   = "timeSeries"
          stat   = "Sum"
          period = 60
          metrics = [
            ["ShopSphere", "OrdersCreated", "Service", "order-service"],
            ["ShopSphere", "PaymentsSucceeded", "Service", "payment-service"],
            ["ShopSphere", "PaymentsFailed", "Service", "payment-service"],
          ]
        }
      },
      {
        type   = "metric"
        x      = 0
        y      = 12
        width  = 12
        height = 6
        properties = {
          title  = "SQS Queue Depth & Oldest Message Age"
          region = var.region
          view   = "timeSeries"
          stat   = "Maximum"
          period = 60
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.main["order-created"].name],
            ["...", aws_sqs_queue.main["payment-result"].name],
            ["...", aws_sqs_queue.main["notifications"].name],
            ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.main["order-created"].name, { yAxis = "right" }],
            ["...", aws_sqs_queue.main["payment-result"].name, { yAxis = "right" }],
            ["...", aws_sqs_queue.main["notifications"].name, { yAxis = "right" }],
          ]
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 12
        width  = 12
        height = 6
        properties = {
          title  = "Dead-Letter Queue Messages"
          region = var.region
          view   = "timeSeries"
          stat   = "Maximum"
          period = 60
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.dlq["order-created"].name],
            ["...", aws_sqs_queue.dlq["payment-result"].name],
            ["...", aws_sqs_queue.dlq["notifications"].name],
          ]
        }
      },
      {
        type   = "metric"
        x      = 0
        y      = 18
        width  = 12
        height = 6
        properties = {
          title  = "EC2 CPU, Memory & Root Disk (%)"
          region = var.region
          view   = "timeSeries"
          stat   = "Average"
          period = 60
          metrics = [
            ["AWS/EC2", "CPUUtilization", "InstanceId", aws_instance.server.id, { period = 300 }],
            ["ShopSphere/Host", "mem_used_percent", "InstanceId", aws_instance.server.id],
            ["ShopSphere/Host", "disk_used_percent", "InstanceId", aws_instance.server.id, "path", "/", "device", "nvme0n1p1", "fstype", "xfs"],
          ]
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 18
        width  = 12
        height = 6
        properties = {
          title  = "AI Answers & Degraded Fallbacks"
          region = var.region
          view   = "timeSeries"
          stat   = "Sum"
          period = 60
          metrics = [
            ["ShopSphere", "AiAnswers", "Service", "ai-service"],
            ["ShopSphere", "AiDegraded", "Service", "ai-service"],
          ]
        }
      },
    ]
  })
}

# ---------------------------------------------------------------------------
# Saved CloudWatch Logs Insights Queries
# ---------------------------------------------------------------------------
resource "aws_cloudwatch_query_definition" "trace_by_id" {
  name            = "Trace by id"
  log_group_names = [for lg in aws_cloudwatch_log_group.services : lg.name]

  query_string = <<-EOQ
    fields @timestamp, service, level, message, method, path, status, duration_ms
    | filter trace_id = "REPLACE_WITH_TRACE_ID"
    | sort @timestamp asc
    | limit 200
  EOQ
}

resource "aws_cloudwatch_query_definition" "errors_last_hour" {
  name            = "Errors last hour"
  log_group_names = [for lg in aws_cloudwatch_log_group.services : lg.name]

  query_string = <<-EOQ
    fields @timestamp, service, level, trace_id, message, path, status
    | filter level = "ERROR"
    | sort @timestamp desc
    | limit 100
  EOQ
}
