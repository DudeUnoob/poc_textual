# Census MVP on AWS

One EC2 instance (Amazon Linux 2023, t3.small) running the docker-compose app,
behind CloudFront (HTTPS on the default `*.cloudfront.net` certificate). The
security group only admits port 80 from CloudFront's origin-facing prefix list;
there is no SSH. Use SSM Session Manager or `deploy.sh` for access. State is local.

## Prerequisites

- AWS CLI v2 and Terraform >= 1.5
- `aws login --profile census-admin`, then `export AWS_PROFILE=census-admin AWS_REGION=us-east-2`
- Python 3 on your PATH as `python3` (used by `deploy.sh` to build JSON)

## 1. Create the secrets (once, outside Terraform)

```bash
aws ssm put-parameter --name /census/portkey_api_key --type SecureString \
  --value 'PASTE_PORTKEY_KEY'
aws ssm put-parameter --name /census/secret_key --type SecureString \
  --value "$(python -c 'import secrets;print(secrets.token_urlsafe(48))')"
```

Terraform never sees these values. Add `--overwrite` to rotate, then run
`./deploy.sh` to rebuild `.env` and restart.

## 2. Provision

```bash
cd infra/mvp
terraform init
terraform plan  -var 'portkey_model=@catalog/model' -var 'portkey_comparison_model=@catalog/model2'
terraform apply -var 'portkey_model=@catalog/model' -var 'portkey_comparison_model=@catalog/model2'
```

Add `-var mail_from=census-workbench@utexas.edu` (any mailbox you can read) so
sign-up emails go out through Amazon SES; see "Sign-up email" below.

Optional: `-var alert_email=you@x.edu` creates a monthly budget (`budget_usd`, default 50).
First boot takes a few minutes (docker install and image build). If the SSM
parameters did not exist yet, run `./deploy.sh` afterwards. The app URL is
`terraform output app_url`.

## 3. First admin

The first admin still comes from the command line (self sign-up only makes reviewers):

```bash
./deploy.sh exec 'python -m workbench.users add you@x.edu'
```

It prints a temporary password.

## Sign-up email

Analysts create their own accounts at `<app_url>/signup` (link on the sign-in page).
Only `@utexas.edu`, `@eid.utexas.edu` and `@my.utexas.edu` addresses are accepted
(`-var 'signup_domains=[...]'` to change). The app emails a one-time link (valid one
hour); the account exists only after the mailbox owner follows it and picks a password.
New accounts are reviewers; promote admins on `/admin/users`. The same page resets a
forgotten password. Disabled accounts can't sign up again.

Mail goes through SES with the instance role (`ses:SendEmail` only, only from
`mail_from`). To make it deliver:

1. `terraform apply -var mail_from=...` creates the SES identity; SES emails that
   address a verification link. Click it (`aws sesv2 get-email-identity
   --email-identity <addr>` should show `VerifiedForSendingStatus: true`).
2. **SES sandbox.** A new account can only send to verified addresses. Before the
   pilot, request production access (SES console → Account dashboard → Request
   production access; transactional, low volume), which AWS usually answers within a
   day. Until then, verify each pilot analyst instead:
   `aws sesv2 create-email-identity --email-identity analyst@utexas.edu` (they click the link).
3. `./deploy.sh` to restart with the new settings.

Without `mail_from`, links are written to the web log (`docker compose ... logs web |
grep sign-up`) so an admin can pass one on by hand. Settings live in SSM under
`/census/config/`; `refresh-env.sh` (in this folder) rebuilds `.env` from them at
every start, and `deploy.sh` reinstalls it.

### Upgrading an instance created before sign-up existed

Run `terraform apply` (with the same `-var`s as before) **before** `./deploy.sh`: the
new `refresh-env.sh` reads `/census/config/*`, which apply creates. Apply does not
restart the instance (`user_data` changes are ignored on purpose).

## Deploy updates

```bash
git push origin mvp-aws-deploy
./deploy.sh              # or ./deploy.sh other-branch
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


## Restore from snapshot

DLM snapshots the volume daily (08:00 UTC), keeping 14. To restore: stop the
census service, create a volume from the snapshot in the instance's AZ, stop the
instance, swap the root volume (detach old, attach new as `/dev/xvda`), and start
it. Or launch from the snapshot via an AMI. Data lives in `/opt/census/data/workbench`
on the root volume.

## Tear down

```bash
terraform destroy -var 'portkey_model=x' -var 'portkey_comparison_model=y'
```

Snapshots made by DLM are not removed automatically; delete them manually if wanted.
SSM parameters are not managed by Terraform and must be deleted by hand.

## Cost (estimate only, us-east-2, on-demand, roughly 730 h/month)

| Item | USD/month |
|------|-----------|
| t3.small | ~15 |
| 30 GB gp3 | ~2.4 |
| Public IPv4 / Elastic IP | ~3.7 |
| Snapshots (incremental) | ~1-3 |
| CloudFront (small traffic, free tier covers much) | ~0-2 |
| Total, excluding model API usage | ~22-26 |

## Known limits

- Single instance and SQLite: no HA, deploys cause brief downtime, one writer.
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
