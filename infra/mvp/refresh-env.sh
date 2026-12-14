#!/bin/bash
# Rebuilds /opt/census/.env from SSM Parameter Store. census.service runs it before
# every start; deploy.sh and first boot install it to /opt/census/refresh-env.sh.
#   /census/portkey_api_key, /census/secret_key  SecureString, created by hand (README step 1)
#   /census/config/*                              String, written by Terraform
# Values are read into variables first: a failed `$(get ...)` inside an echo argument
# would not stop `set -e`, and the old .env would be replaced with blanks.
set -euo pipefail
imds_token=$(curl -sf -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')
region=$(curl -sf -H "X-aws-ec2-metadata-token: $imds_token" http://169.254.169.254/latest/meta-data/placement/region)
export AWS_DEFAULT_REGION="$region"

# Required: fails on a missing, unreadable or empty parameter.
get() {
  local value
  value=$(aws ssm get-parameter --name "$1" --with-decryption --query Parameter.Value --output text) \
    || { echo "refresh-env: cannot read SSM parameter $1" >&2; exit 1; }
  if [ -z "$value" ] || [ "$value" = "None" ]; then
    echo "refresh-env: SSM parameter $1 is empty" >&2; exit 1
  fi
  printf '%s' "$value"
}
# Optional: empty when the parameter doesn't exist; any other error still fails.
get_optional() {
  local value err
  if value=$(aws ssm get-parameter --name "$1" --with-decryption --query Parameter.Value --output text 2>/tmp/refresh-env.err); then
    [ "$value" = "None" ] && value=""
    printf '%s' "$value"
  elif grep -q ParameterNotFound /tmp/refresh-env.err; then
    printf ''
  else
    err=$(cat /tmp/refresh-env.err); echo "refresh-env: cannot read SSM parameter $1: $err" >&2; exit 1
  fi
}

portkey_api_key=$(get /census/portkey_api_key)
secret_key=$(get /census/secret_key)
portkey_model=$(get /census/config/portkey_model)
portkey_comparison_model=$(get /census/config/portkey_comparison_model)
portkey_base_url=$(get /census/config/portkey_base_url)
public_url=$(get /census/config/public_url)
signup_domains=$(get /census/config/signup_domains)
mail_from=$(get_optional /census/config/mail_from)

umask 077
tmp=$(mktemp /opt/census/.env.XXXXXX)
{
  echo "PORTKEY_API_KEY=$portkey_api_key"
  echo "WORKBENCH_SECRET_KEY=$secret_key"
  echo "CENSUS_PROVIDER=portkey"
  echo "PORTKEY_MODEL=$portkey_model"
  echo "PORTKEY_COMPARISON_MODEL=$portkey_comparison_model"
  echo "PORTKEY_BASE_URL=$portkey_base_url"
  echo "WORKBENCH_COOKIE_SECURE=true"
  echo "WORKBENCH_PUBLIC_URL=$public_url"
  echo "WORKBENCH_SIGNUP_DOMAINS=$signup_domains"
  echo "AWS_REGION=$region"
  if [ -n "$mail_from" ]; then
    # SES through the instance role (IMDS hop limit 2 lets the container reach it).
    echo "WORKBENCH_MAIL_BACKEND=ses"
    echo "WORKBENCH_MAIL_FROM=$mail_from"
  else
    # No sender configured yet: sign-up links go to the web container's log.
    echo "WORKBENCH_MAIL_BACKEND=log"
  fi
} > "$tmp"
chmod 600 "$tmp"
mv "$tmp" /opt/census/.env
