# SSH key pair, EC2 server instance, and Elastic IP.

resource "aws_key_pair" "deployer" {
  key_name   = "${var.project}-key"
  public_key = file(pathexpand(var.public_key_path))
}

resource "aws_instance" "server" {
  ami                    = data.aws_ssm_parameter.al2023_ami.value
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.server.id]
  key_name               = aws_key_pair.deployer.key_name
  iam_instance_profile   = aws_iam_instance_profile.ec2_profile.name

  # Warning: changing user_data later will destroy and rebuild the server and erase its data,
  # so do not edit user_data after the first apply unless that is intended.
  user_data_replace_on_change = true

  root_block_device {
    volume_type = "gp3"
    volume_size = var.volume_size_gb
    encrypted   = true
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    compose_version = var.compose_version
  })

  # Enforce IMDSv2 (http_tokens = "required") for security.
  # Hop limit 2 is needed so that Docker containers can reach the instance role
  # credentials; with the default of 1 containers cannot (Docker bridge adds 1 hop).
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  tags = {
    Name = "${var.project}-prod-server"
  }

  # The AMI is looked up as "latest", and without this a new Amazon Linux
  # release would make Terraform destroy and rebuild my server.
  lifecycle {
    ignore_changes = [ami]
  }
}

# Elastic IP keeps the same public IP after stop/start, which CI/CD needs.
resource "aws_eip" "server" {
  domain   = "vpc"
  instance = aws_instance.server.id

  tags = {
    Name = "${var.project}-prod-eip"
  }
}
