---
name: verify-census-workbench
description: "Verify the Records Workbench web UI through its local Playwright journeys when changing or checking batch intake, row review, exports, form layouts, or spreadsheet intake."
---

# Verify the Records Workbench

Any agent with access to this checkout and a terminal can follow this guide. Use the repository's Playwright launcher with an installed browser.

The browser UI is the primary surface. FastAPI serves the public routes and launches the built Next.js renderer on demand. The worker and extraction and ground-truth CLIs have separate entry points. For model accuracy against cleaned workbooks, use [census-ground-test](../census-ground-test/SKILL.md).

## Launch

From the repository root on Windows, use the documented Python 3.12 and Node.js 24 setup. Chrome is the fixture default. Set `$env:PW_CHANNEL = 'msedge'` if using an installed Edge browser, or `chromium` for the build Playwright installs. On Linux and macOS use `.venv/bin/python` and `npm`. Install dependencies if needed, then build the current checkout before driving it. Finish the build before running the fixture since runs share `frontend/.next`.

```powershell
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
npm.cmd ci --prefix frontend
npm.cmd run build --prefix frontend
```

The drive command starts and owns one server for the selected tests. `tests/serve_workbench.py` creates a fresh temporary directory, initializes and migrates SQLite, and seeds fixture accounts, batches, a workbook and a copy of the tracked Bastrop scan. The fixture binds an OS-assigned loopback port and runs Chrome with an isolated browser context. Separate fixture runs can share a completed build. Give each run its own evidence directory. Run at most two at a time on a laptop. With four, a save has taken longer than the 5 seconds an assertion waits.

Use the fixture for local verification. `scripts/start_local.py` serves saved local state and starts a worker that can process queued jobs. The fixture skips launching that worker and replaces the form transcription provider call with a canned response. The hosted deployment, worker and live model calls need separate verification.

## Doctor

The fixture runs its read-only doctor on the socket it just bound, before starting the browser. Require `Doctor OK` with the loopback URL, frontend build ID and temporary fixture path. The doctor fetches the rendered login form, compares its build ID with `frontend/.next/BUILD_ID`, and checks that both seeded accounts are active, have usable passwords, and may proceed without a password change. The journey then signs in through the real form. If the doctor fails or the browser loses contact, read the first failure in the transcript and restart the same command after fixing it. A green `/healthz` alone only checks the database.

To rerun the doctor without opening a browser, run `./.venv/Scripts/python.exe tests/serve_workbench.py spreadsheets.spec.ts --list`. This checks a fresh fixture and shuts it down after listing the journey.

## Drive

Read the [feature map](features/README.md) and use the spec and optional `--grep` from that recipe. The command below proves spreadsheet intake. In each spec, `/` redirects to sign-in. Use `Email address`, `Password`, and `Sign in` with the seeded fixture credentials `reviewer@example.edu` and `a-long-test-password`.

```powershell
$proof = Join-Path (Get-Location).Path ("results/verification/" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $proof | Out-Null
./.venv/Scripts/python.exe tests/serve_workbench.py spreadsheets.spec.ts --trace on --reporter line --output (Join-Path $proof 'playwright') 2>&1 |
    Tee-Object -FilePath (Join-Path $proof 'run.log')
if ($LASTEXITCODE -ne 0) { throw "Workbench verification failed. See $proof" }
```

For a new behavior, add or extend a browser journey under `frontend/e2e/` and use public controls and accessible names. Use setup helpers for prerequisites only. Keep provider stubs at the provider boundary.

## Evidence

Keep the terminal transcript and Playwright trace under `results/verification/<run-id>/`. The trace captures actions, DOM snapshots and network results. Keep screenshots when layout matters. Verify mutations by reopening the view or validating the persisted result through a public download. Record the feature, spec or test title, and exit status. Use a fresh evidence directory on retry because Playwright can clear its output directory.

For spreadsheet intake, retain `column-profile.json`, `unaligned-preview.json` and `unaligned-draft.xlsx` beside the trace. Confirm the JSON remains unaligned, the manual mismatch anchor survives the download, and original workbook values and formula text survive. For journeys that stop before extraction, inspect the trace for the absence of an extraction submission or provider request along the recorded browser path. If proving the server made no outbound requests is part of the task, capture server-side traffic as well.

```powershell
Get-ChildItem $proof -File -Recurse | Select-Object FullName,Length
```

Trace ZIPs include fixture credentials, localhost session data, and scan content. Keep evidence local unless the data is cleared for sharing.

## Cleanup

Let the fixture finish, including on a failing assertion. It waits for Playwright, stops its Uvicorn server and private renderer, disposes the database engine, and removes the temporary directory. If interrupted, cancel in the owning terminal and let shutdown run. If a process is stranded, identify it from that run's process tree and bound port before stopping it. Never kill by process name or clear the default workbench storage. Verify the doctor URL no longer answers, its fixture directory is gone, and `run.log`, the trace, and any downloads still exist under `$proof`.

## Helpers

`tests/serve_workbench.py` is the existing fixture launcher and doctor. Invoke it through the virtualenv Python as shown above. Extra arguments go to Playwright Test. Open a saved trace from repo root with:

```powershell
$trace = Get-ChildItem $proof -Filter trace.zip -File -Recurse | Select-Object -First 1
node frontend/node_modules/@playwright/test/cli.js show-trace $trace.FullName
```
