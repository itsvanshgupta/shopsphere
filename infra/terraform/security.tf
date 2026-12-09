# Security group and individual ingress/egress rules for the ShopSphere EC2 server.
# Only SSH (port 22) and HTTP (port 80) are allowed inbound; no other ports are open.

resource "aws_security_group" "server" {
  name        = "${var.project}-server-sg"
  description = "Allow SSH and HTTP access to the ShopSphere server"
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${var.project}-server-sg"
  }
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.server.id
  description       = "SSH from my trusted IP only"
  from_port         = 22
  to_port           = 22
  ip_protocol       = "tcp"
  cidr_ipv4         = var.ssh_allowed_cidr
}

resource "aws_vpc_security_group_ingress_rule" "http" {
  security_group_id = aws_security_group.server.id
  description       = "HTTP to Nginx API Gateway"
  from_port         = 80
  to_port           = 80
  ip_protocol       = "tcp"
  cidr_ipv4         = local.http_cidr
}

resource "aws_vpc_security_group_egress_rule" "all_outbound" {
  security_group_id = aws_security_group.server.id
  description       = "Allow all outbound traffic (updates, Docker pulls, AWS APIs)"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}
