# Production Workbench storage

The EC2 service runs one web process and one worker. The production database
is `census_prod` on `census-workbench-prod` in us-east-2. The application uses
schema `workbench`, role `wb_app` and the production bucket's `live/` prefix.
The private RDS instance uses Single-AZ, seven days of automated backups
and deletion protection. The S3 bucket has versioning enabled.

## Restart and recovery

The systemd drop-in `/etc/systemd/system/census.service.d/production.conf`
runs `/var/lib/census-migration/cloud-env.sh` after the base environment
refresh. It reads the SecureString `/census/production/db_url` and appends
cloud configuration to the root-only Compose environment. Restore the
regional CA bundle to `/opt/census/data/workbench/rds.pem` before starting.
Use systemd for restarts. Running the base refresh alone discards cloud
settings. The [Terraform bootstrap](../infra/mvp/user_data.sh.tftpl) installs the hook and CA on new hosts. The database roles, schema and SecureString remain external to Terraform.

After restart, check the public health and login routes, confirm that both
containers use PostgreSQL and the same S3 prefix, and check worker ownership
and heartbeat. Verify a saved scan and export against their database hashes.

Keep the original SQLite tree at `/var/lib/census-migration/original` and
the consolidated backup at `/var/lib/census-migration/backup/workbench`.
They capture the pre-cutover state only. Once cloud writes begin, switching
back to those files loses new changes. Stop writers and reconcile those
changes first. For cloud recovery restore RDS to an isolated instance and
verify its recorded S3 versions before switching. Preserve referenced S3
versions throughout the recovery window.

## Upgrade the schema

The app starts only when the database is at the revision its code expects. A merge
to `main` deploys, so upgrade the schema just before you merge a release that adds
a revision.

1. From the new code, run `python -m workbench.postgres` as the role that owns the
   tables. `wb_app` cannot change them.
2. Merge. The previous release keeps working on the upgraded schema until the deploy
   replaces it, but it refuses to restart.
3. If the deploy fails, its rollback restarts the previous release, which then refuses
   to start. As the owner, set `alembic_version.version_num` in the `workbench` schema
   back to the previous revision and restart the service. For `0002_record_types` the
   previous revision is `0001_workbench`. The added columns can stay, and a later
   upgrade accepts them.

## Import an isolated copy

Use a consolidated SQLite snapshot with the original container paths.
Run `python scripts/migrate_workbench.py --root /source` for offline validation.
The importer supports completed batches without standalone forms or pending
removals. It preserves the original legacy checkpoints and adds validated
copies with cloud references. It refuses unaccounted files and schema drift.

With a dedicated schema, S3 prefix and migration credentials, initialize
the schema with `python -m workbench.postgres`. Add `--apply SCHEMA` to the
validation command, then run it again with `--verify SCHEMA`. Compare both
reports excluding the status field. The migration role needs S3 GetObject
for retries. Keep destination writers offline until verification finishes.
The production import role has login disabled after migration.

The deployed hook is tracked at `infra/mvp/cloud-env.sh`. Install it as root
with mode 0700 at the path above. The drop-in adds the following directive
after the base service's existing environment refresh.

```ini
[Service]
ExecStartPre=/var/lib/census-migration/cloud-env.sh
```

The original runtime revision was `e08413d`. The production cloud runtime
is `82180ad`. The rehearsal schema and S3 copies remain isolated. The
runtime account cannot use the rehearsal schema or read the rehearsal objects.
