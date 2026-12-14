#!/usr/bin/env bash
# Usage:
#   ./deploy.sh [branch]          pull the branch and restart census.service
#   ./deploy.sh exec '<command>'  run a command inside the web container
# Env: AWS_PROFILE (e.g. census-admin), AWS_REGION (default us-east-2)
set -euo pipefail
cd "$(dirname "$0")"
export AWS_REGION="${AWS_REGION:-us-east-2}"
export AWS_DEFAULT_REGION="$AWS_REGION"

INSTANCE_ID="$(terraform output -raw instance_id)"
DC="docker compose -f docker-compose.yml -f docker-compose.aws.yml"

run_remote() {
  local script="$1" id status params
  params="$(python3 -c 'import json,sys;print(json.dumps({"commands":[sys.argv[1]],"executionTimeout":["900"]}))' "$script")"
  id="$(aws ssm send-command --instance-ids "$INSTANCE_ID" \
    --document-name AWS-RunShellScript \
    --parameters "$params" \
    --query Command.CommandId --output text)"
  sleep 3
  while :; do
    status="$(aws ssm get-command-invocation --command-id "$id" --instance-id "$INSTANCE_ID" \
      --query Status --output text 2>/dev/null || echo Pending)"
    case "$status" in
      Pending|InProgress|Delayed) sleep 5 ;;
      *) break ;;
    esac
  done
  aws ssm get-command-invocation --command-id "$id" --instance-id "$INSTANCE_ID" \
    --query '[StandardOutputContent,StandardErrorContent]' --output text
  echo "Status: $status"
  [ "$status" = "Success" ]
}

if [ "${1:-}" = "exec" ]; then
  [ $# -ge 2 ] || { echo "usage: $0 exec '<command>'" >&2; exit 2; }
  run_remote "cd /opt/census && $DC exec -T web $2"
else
  BRANCH="${1:-mvp-aws-deploy}"
  run_remote "set -e; cd /opt/census && git fetch origin && git checkout '$BRANCH' && git pull --ff-only && install -m 700 infra/mvp/refresh-env.sh /opt/census/refresh-env.sh && systemctl restart census.service && $DC ps"
fi
