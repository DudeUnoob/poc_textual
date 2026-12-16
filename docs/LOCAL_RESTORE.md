# Verify a local workbench backup

This drill covers the single-host workbench with `workbench.db` and its `storage`, `runs` and `exports` folders. It includes local accounts and password hashes, decisions, layout revisions, embedded forms and uploaded images. Keep both the backup and the restored copy in a restricted, encrypted location. Keep the receipt digest separately. External spreadsheets, credentials and environment settings are outside the snapshot.

Finish or cancel queued jobs, close the local web app and worker, and choose unused sibling directories outside the data folder. The commands below run from the repository root in PowerShell. Replace the example paths as needed.

```powershell
$python = ".venv\Scripts\python.exe"
$data = "outputs\row-preview\workbench"
$backup = "outputs\private-backups\pilot-01"
$restored = "outputs\restore-drill\pilot-01"
$receipt = & $python scripts/local_snapshot.py create $data $backup
if ($LASTEXITCODE -ne 0) { throw "Snapshot failed" }
$receipt
& $python scripts/local_snapshot.py verify $backup --sha256 $receipt
if ($LASTEXITCODE -ne 0) { throw "Verification failed" }
& $python scripts/local_snapshot.py restore $backup $restored --sha256 $receipt
if ($LASTEXITCODE -ne 0) { throw "Restore failed" }
```

For a later restore, set `$receipt` to the original saved digest. Verification checks the full file inventory, SQLite integrity and foreign keys, batch ownership, scan and standalone form checksums, and recorded export hashes where available. New backups reject active jobs, incomplete uploads, temporary artifacts and unfinished exports.

Restore uses a separate staging directory and rewrites scan and export paths only in the restored database. The destination appears after verification. The original and any previous restore stay intact on failure. Use a fresh destination for each attempt. A failed checksum requires an intact copy. Keep the damaged version for investigation.

For the operational drill, inspect the restored workbench in an isolated environment with the worker stopped and provider credentials unavailable. Set both `WORKBENCH_DATA_DIR` and `WORKBENCH_DATABASE_URL` to the restored paths. Avoid the convenience launcher, which selects the original local preview and starts a worker. Compare a scan, its row, the approved revision, a saved decision and a downloaded export with the source. Historical extraction artifacts retain the original source paths. Reconcile any interrupted run before considering a retry.

## Synthetic drill

```powershell
.venv\Scripts\python.exe -m pytest tests/test_local_snapshot.py -q
```

Seven checks passed locally on synthetic data. Two batches used the same filename and page number with distinct image bytes. The restore preserved their separate ownership, decisions, layout revisions and export files. The remaining checks rejected missing or corrupted artifacts, a changed receipt, corruption during copying, a mismatched original scan and a modified export. Each failed restore left the original intact and published no destination.
