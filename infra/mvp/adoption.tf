import {
  to = aws_subnet.db["a"]
  id = "subnet-002624ee5812ba5c4"
}
import {
  to = aws_subnet.db["b"]
  id = "subnet-06c3dcfd2dff284ae"
}
import {
  to = aws_route_table.db
  id = "rtb-06806f21bb9b631d1"
}
import {
  to = aws_route_table_association.db["a"]
  id = "subnet-002624ee5812ba5c4/rtb-06806f21bb9b631d1"
}
import {
  to = aws_route_table_association.db["b"]
  id = "subnet-06c3dcfd2dff284ae/rtb-06806f21bb9b631d1"
}
import {
  to = aws_db_subnet_group.prod
  id = "census-workbench-prod"
}
import {
  to = aws_security_group.db
  id = "sg-0e32b96ef054f0cca"
}
import {
  to = aws_vpc_security_group_ingress_rule.postgres
  id = "sgr-0fa6cbd159a7bbf62"
}
import {
  to = aws_vpc_security_group_egress_rule.db
  id = "sgr-0b02225a3c0cd1e78"
}
import {
  to = aws_db_instance.prod
  id = "census-workbench-prod"
}
import {
  to = aws_s3_bucket.prod
  id = "census-workbench-prod-776051123145-us-east-2"
}
import {
  to = aws_s3_bucket_public_access_block.prod
  id = "census-workbench-prod-776051123145-us-east-2"
}
import {
  to = aws_s3_bucket_versioning.prod
  id = "census-workbench-prod-776051123145-us-east-2"
}
import {
  to = aws_s3_bucket_server_side_encryption_configuration.prod
  id = "census-workbench-prod-776051123145-us-east-2"
}
import {
  to = aws_iam_role_policy.production
  id = "census-mvp-ec2:WorkbenchProduction"
}
