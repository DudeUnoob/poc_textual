# Single-host workbench staging

Leave the database URL, bucket and prefix unset for local SQLite and files.
For a fresh staging database, give both services the same settings.

| Setting | Value |
| --- | --- |
| WORKBENCH_DATABASE_URL | SQLAlchemy URL starting with `postgresql+psycopg://`. Use hostname-verified TLS for RDS. |
| WORKBENCH_S3_BUCKET | Private bucket name with versioning enabled |
| WORKBENCH_S3_PREFIX | Dedicated relative prefix, for example `staging/bastrop` |
| AWS_DEFAULT_REGION | Bucket region |

For RDS, mount the RDS CA bundle read-only in both containers and include
`sslmode=verify-full&sslrootcert=/run/certs/rds.pem` in the URL query. Use
the RDS hostname. For a dedicated schema such as `wb_stage`, also include
`options=-csearch_path%3Dwb_stage` for both migration and runtime connections.
Verify `SELECT current_schema()` before migrating. Keep passwords out of
source control and rendered Compose logs.

Use the standard Boto3 credential chain, preferably the host role. Allow
`s3:GetBucketVersioning` on the bucket and `s3:PutObject`, `s3:GetObjectVersion`
and `s3:DeleteObjectVersion` under the dedicated prefix. Keep referenced versions
for as long as their database backups need them. Draft removal deletes the
specific scan and checkpoint versions and retries pending cleanup on startup.

1. With the migration owner and an empty dedicated schema, run
   `docker compose run --rm --no-deps web python -m workbench.postgres`.
   This applies every Alembic revision up to `0002_record_types`. Repeat it after loading explicit fixture IDs
   with the app stopped to advance the shared counter and independent sequences.
2. Switch to a separate runtime role with schema usage, sequence usage,
   read access on `alembic_version`, read and insert on `audit_events`,
   and read/write access on the other workbench tables. Keep schema ownership
   and DDL privileges with the migration role.
3. Run `docker compose up -d web worker` with one process each. Both must share
   `WORKBENCH_DATA_DIR` for the worker lock and heartbeat. Both check bucket
   versioning at startup. Check `/healthz` and signed-in `/worker-health`.

The database records each artifact's key, version ID and SHA-256. An interrupted
write can leave an unreferenced S3 version. Reconcile against `artifacts` before
cleanup. A paid request interrupted before the checkpoint commits requires manual
resume. A committed checkpoint can replay without another provider request.

Signed-in users can list published versions at `GET /batches/{batch_id}/exports`
and download a listed file at `GET /exports/{id}/{filename}`. Both draft and
approved releases use the existing `POST /batches/{batch_id}/exports` route.

For local integration tests set only `WORKBENCH_TEST_POSTGRES_URL` to a disposable
PostgreSQL database with schema creation privileges and run
`python -m pytest tests/test_staging_storage.py`. The tests use an in-memory S3
substitute and isolated schemas. This baseline does not import existing data.

## Bastrop staging verification

The live check used an isolated schema and S3 prefix (`wbapp_643f859_run1`)
for a fresh upload of Bastrop 1950, district 11-2A, physical page 1.
It used the staging owner for the check. Verify restricted runtime credentials
separately before deployment. Leave the earlier import and restore schemas intact.

The web routes served the original scan and row crop. With a recorded OCR
response for that scan, the worker stopped after checkpoint publication.
A fresh process with an empty data directory resumed without calling the model.
It committed 270 fields. Submitting the same review twice produced nine decisions.
The 30-row draft JSON matched the local SQLite baseline byte for byte.
All five downloads matched their hashes. Anonymous image and audit requests
returned HTTP 401. The seven S3 versions cover one scan, one checkpoint and
five export files. The check disabled its temporary account at completion.

The worker uses temporary scan files and exports use a temporary directory.
Only the heartbeat and lock remained in the workbench data directory.
External ground-truth workbook paths still require separate access.
