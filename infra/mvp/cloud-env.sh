#!/bin/bash
set -euo pipefail
cd /opt/census
test -s src/workbench/storage.py
test -s data/workbench/rds.pem
umask 077
url=$(aws ssm get-parameter --region us-east-2 --name /census/production/db_url --with-decryption --query Parameter.Value --output text)
[[ "$url" == postgresql+psycopg://wb_app:*@census-workbench-prod.*.us-east-2.rds.amazonaws.com:5432/census_prod\?* ]]
{
  echo "WORKBENCH_DATABASE_URL=$url"
  echo "WORKBENCH_S3_BUCKET=census-workbench-prod-776051123145-us-east-2"
  echo "WORKBENCH_S3_PREFIX=live"
  echo "AWS_DEFAULT_REGION=us-east-2"
} >>.env
