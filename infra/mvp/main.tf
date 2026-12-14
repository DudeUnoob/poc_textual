data "aws_caller_identity" "current" {}

# ---------- Network (default VPC, no NAT) ----------
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_security_group" "app" {
  name        = "census-mvp"
  description = "HTTP from CloudFront only; no SSH"
  vpc_id      = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "http_from_cloudfront" {
  security_group_id = aws_security_group.app.id
  description       = "HTTP from CloudFront origin-facing prefix list"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront.id
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.app.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

# ---------- IAM for the instance ----------
data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ec2" {
  name               = "census-mvp-ec2"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "ssm_core" {
  role       = aws_iam_role.ec2.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

# The secrets use the AWS-managed aws/ssm key, whose key policy already lets
# principals in this account decrypt through SSM, so no kms:Decrypt is added.
# If you switch to a customer-managed key, add kms:Decrypt on that key.
data "aws_iam_policy_document" "read_params" {
  statement {
    actions   = ["ssm:GetParameter", "ssm:GetParameters"]
    resources = ["arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/census/*"]
  }
}

resource "aws_iam_role_policy" "read_params" {
  name   = "read-census-parameters"
  role   = aws_iam_role.ec2.id
  policy = data.aws_iam_policy_document.read_params.json
}

resource "aws_iam_instance_profile" "ec2" {
  name = "census-mvp-ec2"
  role = aws_iam_role.ec2.name
}

# ---------- EC2 ----------
data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_instance" "app" {
  ami                    = data.aws_ssm_parameter.al2023.value
  instance_type          = var.instance_type
  subnet_id              = sort(data.aws_subnets.default.ids)[0]
  vpc_security_group_ids = [aws_security_group.app.id]
  iam_instance_profile   = aws_iam_instance_profile.ec2.name

  # Settings live in SSM (/census/config/*), not here, so changing them never
  # touches the instance: refresh-env.sh reads them at every service start.
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    repo_url    = var.repo_url
    repo_branch = var.repo_branch
  })
  user_data_replace_on_change = false

  metadata_options {
    http_tokens                 = "required"
    http_endpoint               = "enabled"
    http_put_response_hop_limit = 2 # containers may need IMDS
  }

  root_block_device {
    volume_size = 30
    volume_type = "gp3"
    encrypted   = true
  }

  tags = {
    Name   = "census-mvp"
    Backup = "census"
  }

  # DLM matches volumes by tag, so tag the root volume as well.
  volume_tags = {
    Name   = "census-mvp"
    Backup = "census"
  }

  lifecycle {
    # Do not replace the instance (and its data) when a new AL2023 AMI ships.
    # user_data only runs at first boot, so a newer template would change nothing
    # on this instance but would still stop and start it; deploy.sh carries changes.
    ignore_changes = [ami, user_data]
  }
}

resource "aws_eip" "app" {
  domain   = "vpc"
  instance = aws_instance.app.id
}

# ---------- CloudFront ----------
data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

# Forwards all viewer headers, cookies and query strings except Host.
data "aws_cloudfront_origin_request_policy" "all_viewer_except_host" {
  name = "Managed-AllViewerExceptHostHeader"
}

resource "aws_cloudfront_distribution" "app" {
  enabled         = true
  comment         = "census mvp"
  price_class     = "PriceClass_100"
  is_ipv6_enabled = true

  origin {
    origin_id   = "ec2"
    domain_name = aws_eip.app.public_dns

    custom_origin_config {
      http_port                = 80
      https_port               = 443
      origin_protocol_policy   = "http-only"
      origin_ssl_protocols     = ["TLSv1.2"]
      origin_read_timeout      = 60
      origin_keepalive_timeout = 5
    }
  }

  default_cache_behavior {
    target_origin_id         = "ec2"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    compress                 = true
    cache_policy_id          = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_viewer_except_host.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

# ---------- EBS backups (DLM) ----------
data "aws_iam_policy_document" "dlm_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["dlm.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "dlm" {
  name               = "census-mvp-dlm"
  assume_role_policy = data.aws_iam_policy_document.dlm_assume.json
}

resource "aws_iam_role_policy_attachment" "dlm" {
  role       = aws_iam_role.dlm.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSDataLifecycleManagerServiceRole"
}

resource "aws_dlm_lifecycle_policy" "daily" {
  description        = "census daily EBS snapshots retain 14"
  execution_role_arn = aws_iam_role.dlm.arn
  state              = "ENABLED"

  policy_details {
    resource_types = ["VOLUME"]
    target_tags    = { Backup = "census" }

    schedule {
      name = "daily-keep-14"

      create_rule {
        interval      = 24
        interval_unit = "HOURS"
        times         = ["08:00"]
      }

      retain_rule {
        count = 14
      }

      copy_tags = true
    }
  }
}

# ---------- Optional budget ----------
resource "aws_budgets_budget" "monthly" {
  count        = var.alert_email == "" ? 0 : 1
  name         = "census-mvp-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}

# ---------- App settings (non-secret) ----------
# refresh-env.sh turns these into .env at every service start; change one, then
# run ./deploy.sh to restart. CloudFront's URL is here (not in user_data) because
# the instance can't depend on the distribution: the distribution's origin is its EIP.
locals {
  app_config = merge({
    portkey_model            = var.portkey_model
    portkey_comparison_model = var.portkey_comparison_model
    portkey_base_url         = var.portkey_base_url
    public_url               = "https://${aws_cloudfront_distribution.app.domain_name}"
    signup_domains           = join(",", var.signup_domains)
  }, var.mail_from == "" ? {} : { mail_from = var.mail_from })
}

resource "aws_ssm_parameter" "config" {
  for_each = local.app_config
  name     = "/census/config/${each.key}"
  type     = "String"
  value    = each.value
}

# ---------- Sign-up email (Amazon SES) ----------
# Sign-up and password-reset links are sent from var.mail_from through SES with the
# instance role. Creating the identity makes SES email a verification link to that
# address; nothing is sent until someone clicks it. A new SES account is in the
# sandbox: it can only send to verified addresses until production access is
# granted (see README, "Sign-up email").
resource "aws_sesv2_email_identity" "sender" {
  count          = var.mail_from == "" ? 0 : 1
  email_identity = var.mail_from
}

data "aws_iam_policy_document" "send_mail" {
  count = var.mail_from == "" ? 0 : 1
  statement {
    actions   = ["ses:SendEmail"]
    resources = [aws_sesv2_email_identity.sender[0].arn]
    condition {
      test     = "StringEquals"
      variable = "ses:FromAddress"
      values   = [var.mail_from]
    }
  }
}

resource "aws_iam_role_policy" "send_mail" {
  count  = var.mail_from == "" ? 0 : 1
  name   = "send-signup-mail"
  role   = aws_iam_role.ec2.id
  policy = data.aws_iam_policy_document.send_mail[0].json
}
