output "app_url" {
  value = "https://${aws_cloudfront_distribution.app.domain_name}"
}

output "instance_id" {
  value = aws_instance.app.id
}

output "elastic_ip" {
  value = aws_eip.app.public_ip
}

output "mail_sender" {
  value = var.mail_from == "" ? "not configured (sign-up links are written to the web log)" : "${var.mail_from} (SES; must be verified: check that inbox)"
}
