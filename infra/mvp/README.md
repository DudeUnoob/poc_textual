# Census MVP on AWS

One EC2 instance (Amazon Linux 2023, t3.small) running the docker-compose app,
behind CloudFront (HTTPS on the default `*.cloudfront.net` certificate). The
security group only admits port 80 from CloudFront's origin-facing prefix list;
there is no SSH. Use SSM Session Manager or `deploy.sh` for access. State is local.

## Prerequisites

- AWS CLI v2 and Terraform >= 1.5
- `aws login --profile census-admin`, then `export AWS_PROFILE=census-admin AWS_REGION=us-east-2`
- Python 3 on your PATH as `python3` (used by `deploy.sh` to build JSON)

## Production state

Use the existing local state in this directory. Keep encrypted backups outside
Git. Never apply an empty state against the running account. The production
configuration is scoped to account 776051123145 in us-east-2. Two private
subnets and their local-only route table originally belonged to staging.
Production RDS requires them even after staging is removed.

Terraform manages the RDS instance, network, versioned bucket, encryption,
public access block and application IAM policy. RDS manages its own master
secret. Keep the runtime role password and connection URL out of Terraform.

## 1. Create the secrets (once, outside Terraform)

```bash
aws ssm put-parameter --name /census/portkey_api_key --type SecureString \
  --value 'PASTE_PORTKEY_KEY'
aws ssm put-parameter --name /census/secret_key --type SecureString \
  --value "$(python -c 'import secrets;print(secrets.token_urlsafe(48))')"
```

For a replacement host, first confirm the selected remote branch contains
`src/workbench/storage.py` and the PostgreSQL migrations. The service refuses
to start on older revisions. Bootstrap installs the regional CA and the
[production hook](cloud-env.sh) through systemd. Existing hosts do not run
user data again. Deploy changes to their hook separately.

For an empty database, initialize the schema and provision the restricted
`wb_app` role as described in [the storage guide](../../docs/WORKBENCH_STAGING.md).
Store the hostname-verified URL for schema `workbench` as a SecureString at
`/census/production/db_url`. Use `sslrootcert=/app/data/workbench/rds.pem`.
The application requires this parameter before startup.

Terraform never sees these values. Add `--overwrite` to rotate, then run
`./deploy.sh` to rebuild `.env` and restart.

## 2. Provision

```bash
cd infra/mvp
terraform init
terraform plan  -var 'portkey_model=@catalog/model' -var 'portkey_comparison_model=@catalog/model2'
terraform apply -var 'portkey_model=@catalog/model' -var 'portkey_comparison_model=@catalog/model2'
```

Optional: `-var alert_email=you@x.edu` creates a monthly budget (`budget_usd`, default 50).
First boot takes a few minutes (docker install and image build). If the SSM
parameters did not exist yet, run `./deploy.sh` afterwards. The app URL is
`terraform output app_url`.

## 3. First admin

```bash
./deploy.sh exec 'python -m workbench.users add you@x.edu'
```

It prints a temporary password.

## Deploy updates

GitHub Actions deploys pushes to `main` after the tests and container build
pass. The deploy job uses GitHub OIDC and the `Census-DeployMain` SSM document
to tell the EC2 host to deploy that revision. The host builds the images before
restarting the workbench and checks web and worker health afterward. If another
commit has already reached `main`, the older deployment is skipped and its
replacement's workflow takes over.

To configure the workflow for this instance or refresh the SSM document after
editing `deploy-main.sh`, run this from the repository root with an AWS
administrator profile and an authenticated GitHub CLI:

```bash
python infra/mvp/configure_github_deploy.py --instance INSTANCE_ID --url APP_URL
```

For a manual deployment:

```bash
./deploy.sh main         # or ./deploy.sh other-branch
```

This runs `git fetch/checkout/pull --ff-only` in `/opt/census` and restarts
`census.service` (which refreshes `.env` from SSM, then `docker compose up -d --build`).

## Logs

Start a shell with `aws ssm start-session --target $(terraform output -raw instance_id)`, then:

```bash
cd /opt/census
sudo docker compose -f docker-compose.yml -f docker-compose.aws.yml logs --tail 200 -f web worker
sudo journalctl -u census.service
sudo cat /var/log/census-bootstrap.log
```


## Recovery

Daily DLM snapshots cover the EC2 volume. Recover application records from
RDS backups and artifacts from their recorded S3 versions. Follow the
[production recovery guide](../../docs/WORKBENCH_PRODUCTION.md).
Terraform blocks destruction of the database, bucket and private network.
RDS deletion protection is also enabled.

## Known limits

- One EC2 host and Single-AZ RDS. Deploys can cause brief downtime.
- CloudFront origin read timeout is 60 s (the default quota ceiling; higher needs
  a quota request). The SSE endpoint `/runs/{id}/events` must send data (or a
  comment keepalive) at least every ~30-60 s or CloudFront closes it with a 504.
  The browser's `EventSource` will reconnect; confirm the app emits keepalives
  and tolerates reconnects. CloudFront also does not buffer SSE only if the
  origin sends `Content-Type: text/event-stream` and compression is not applied
  to it.
- Long non-streaming requests (over 60 s) will also fail through CloudFront.
- Traffic between CloudFront and the instance is plain HTTP; the origin is only
  reachable from CloudFront IPs, but any CloudFront distribution can reach it.
  Add a secret origin header check if that matters.
- The instance AMI is ignored after creation (no replacement on new AL2023 releases);
  patch with `dnf update` via SSM.
