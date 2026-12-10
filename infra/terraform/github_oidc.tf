# GitHub Actions OIDC identity provider and least-privilege deployment role.
# Why OIDC replaces stored AWS keys: GitHub signs a short-lived JWT per workflow
# run, and AWS exchanges it for temporary credentials that expire automatically.
# No long-lived AWS_ACCESS_KEY_ID or AWS_SECRET_ACCESS_KEY is stored in GitHub.

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

resource "aws_iam_role" "github_actions" {
  name = "${var.project}-github-actions"

  # Trust ONLY the main branch of our exact GitHub repository (no wildcards).
  # Supports both the new ID-stamped OIDC sub claim and the legacy name-only form.
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Federated = aws_iam_openid_connect_provider.github.arn
        }
        Action = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:sub" = distinct(compact([
              var.github_oidc_subject,
              "repo:${var.github_repository}:ref:refs/heads/main",
            ]))
          }
        }
      }
    ]
  })
}

# Permissions for GitHub Actions to push images to our 6 ECR repositories
# and run deployment commands on the EC2 server via AWS SSM (without SSH).
resource "aws_iam_role_policy" "github_actions" {
  name = "${var.project}-github-actions-policy"
  role = aws_iam_role.github_actions.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:InitiateLayerUpload",
          "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload",
          "ecr:PutImage",
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
          "ecr:DescribeImages",
        ]
        Resource = [for repo in aws_ecr_repository.services : repo.arn]
      },
      {
        Effect = "Allow"
        Action = ["ssm:SendCommand"]
        Resource = [
          "arn:aws:ssm:${var.region}::document/AWS-RunShellScript",
          aws_instance.server.arn,
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "ssm:GetCommandInvocation",
          "ssm:ListCommandInvocations",
        ]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["ec2:DescribeInstances"]
        Resource = "*"
      }
    ]
  })
}
