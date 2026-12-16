locals {
  production  = "census-workbench-prod"
  bucket      = "${local.production}-${data.aws_caller_identity.current.account_id}-${var.region}"
  bucket_arn  = "arn:aws:s3:::${local.bucket}"
  db_networks = { a = "172.31.240.0/24", b = "172.31.241.0/24" }
}

resource "aws_subnet" "db" {
  for_each          = local.db_networks
  vpc_id            = data.aws_vpc.default.id
  availability_zone = "${var.region}${each.key}"
  cidr_block        = each.value
  tags              = { Name = "${local.production}-db-${each.key}", Environment = "production" }
  lifecycle { prevent_destroy = true }
}

resource "aws_route_table" "db" {
  vpc_id = data.aws_vpc.default.id
  route  = []
  tags   = { Name = "${local.production}-private", Environment = "production" }
  lifecycle { prevent_destroy = true }
}

resource "aws_route_table_association" "db" {
  for_each       = aws_subnet.db
  subnet_id      = each.value.id
  route_table_id = aws_route_table.db.id
}

resource "aws_db_subnet_group" "prod" {
  name        = local.production
  description = "Production Census Workbench private RDS"
  subnet_ids  = [for subnet in aws_subnet.db : subnet.id]
  depends_on  = [aws_route_table_association.db]
}

resource "aws_security_group" "db" {
  name        = local.production
  description = "Production Census Workbench RDS"
  vpc_id      = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "postgres" {
  security_group_id            = aws_security_group.db.id
  referenced_security_group_id = aws_security_group.app.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_egress_rule" "db" {
  security_group_id = aws_security_group.db.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_db_instance" "prod" {
  identifier                  = local.production
  engine                      = "postgres"
  engine_version              = "16.16"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  storage_type                = "gp3"
  storage_encrypted           = true
  db_name                     = "census_prod"
  username                    = "census_owner"
  manage_master_user_password = true
  db_subnet_group_name        = aws_db_subnet_group.prod.name
  vpc_security_group_ids      = [aws_security_group.db.id]
  publicly_accessible         = false
  multi_az                    = false
  backup_retention_period     = 7
  copy_tags_to_snapshot       = true
  deletion_protection         = true
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket" "prod" {
  bucket        = local.bucket
  force_destroy = false
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_public_access_block" "prod" {
  bucket                  = aws_s3_bucket.prod.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "prod" {
  bucket = aws_s3_bucket.prod.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "prod" {
  bucket = aws_s3_bucket.prod.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_iam_role_policy" "production" {
  name = "WorkbenchProduction"
  role = aws_iam_role.ec2.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetBucketVersioning"], Resource = local.bucket_arn },
      { Effect = "Allow", Action = ["s3:GetObjectVersion", "s3:PutObject"], Resource = "${local.bucket_arn}/live/*" },
      { Effect = "Allow", Action = ["s3:DeleteObjectVersion"], Resource = ["${local.bucket_arn}/live/batch/*", "${local.bucket_arn}/live/run/*"] },
      { Effect = "Allow", Action = ["ssm:GetParameter"], Resource = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/census/production/db_url" },
      { Effect = "Deny", Action = "s3:*", Resource = "${local.bucket_arn}/live/rehearsal/*" }
    ]
  })
}
