# Records Workbench

Read scanned tables and registers through Portkey, retain model confidence and raw
text, compare drafts against manually cleaned records, and review every unresolved
field before export. Handwritten U.S. population census schedules are the first kind
of record. Any other form works the same way once you name its columns.

## Analyst workbench

Copy `.env.example` to `.env` and configure your own Portkey API key and two
catalog model routes:

```
PORTKEY_MODEL=@your_anthropic_catalog/claude-opus-5-6
PORTKEY_COMPARISON_MODEL=@your_openai_catalog/gpt-6.3-astra
```

Start the web app and single checkpointing worker:

```
docker compose config --quiet
docker compose up --build -d
```

Open http://127.0.0.1:8000. Use **My batches** or **All batches**, pick a kind of
record from the menu or the sidebar, or search by name, place and date.

To import, choose **Import scans**, then a folder, then the **Kind of record**:

- **U.S. census.** Enter the year, state, county and enumeration district or precinct.
  The columns of the 1850 to 1950 population schedules are already known. For another
  year, name the columns yourself.
- **Something else.** Say what it is, such as a passenger list or a parish register. A
  date, a region, a place and a volume are optional.

Name the columns at import or later in the **Columns** step of the batch. Type them, paste
the heading row from Excel, take them from a workbook, or reuse a list the team already
has. Keep one kind of form per batch. Then confirm the page order and identify covers.
Choose the primary model, comparison model, or both.
With both, each model reads independently. Review stays on the selected run once
work starts. Use **Compare model drafts** to inspect corresponding scan, line
and field values. Model agreement and model confidence alone cannot establish correctness.

### Reviewing a row

Each scan opens as a spreadsheet page, one row per printed line. Census columns follow the
order of the cleaned workbooks (`schemas/column_order.json`), and other records follow the
order in which their columns were named. The strip above it
follows the cell you are in. Type over a wrong value, press Enter for the next cell,
and press Ctrl+Enter to save the row and open the next one. Values you leave alone are
saved as read, so a correct row takes one key press.

- **Household numbers.** When only the head of a household has a dwelling or family
  number, the lines below show the same number in italics with "from line N". Saving
  the row accepts it. Type over it, or choose **Leave it blank**.
- **Race in 1850 and 1860.** An empty race cell shows "not marked?" and a note, because
  enumerators rarely filled it in. It is never filled for you and is exported blank.
- **Columns the reader missed.** Choose **Add a column** to bring back a column the reader
  left out. On a census page this also offers every other column of that year's workbook. Its values are saved, audited and exported like the rest.
- **Confidence.** Choose the rating in the bar above the sheet, such as **97% sure**, to
  see where it comes from. The model rates its own reading, and nobody has checked that number against the answers.

### Local review and release

- **Spreadsheets** previews one XLSX worksheet, including hidden content,
  and lets you save a mapping profile and record manual scan anchors. Downloads
  are unaligned drafts. No records are imported into a batch.
- **Check rows & release**, under **Release** on the batch page, compares the expected positions with returned cells.
  Confirm positions on each scan and explain exclusions. Return missing fields
  to human review. Compare any saved form corrections from the same layout revision.
- **Export draft** is available during review. The status CSV distinguishes pending
  work, missing cells, documented exclusions, blanks, unreadable entries and readings.
  `not_checked` marks an empty cell in a column that reviewers added on other lines.
  An administrator can approve a verified snapshot once all checks pass.
- See the [analyst walkthrough](docs/REVIEW_AND_UNSEEN_FORMS.md) and
  [local recovery drill](docs/LOCAL_RESTORE.md).

### Extraction pipeline: default or Transcription Pearl

Each run also chooses a **pipeline**:

- **Default structured pipeline**: one image call per page returns structured
  rows with per-field confidence (`src/portkey_extract.py`).
- **Transcription Pearl pipeline**: the two-pass method of
  [Transcription Pearl](https://github.com/mhumphries2323/Transcription_Pearl)
  1.0 beta (Humphries & Leddy 2024, CC BY-NC 4.0). Its default prompts transcribe the
  page, correct the draft against the image, then a text-only step maps the text
  to fields (`src/pearl_extract.py`). Pearl reports no confidence, so every Pearl
  field goes to human review and is never auto-accepted.

On the batch page, open **Reading**, then **More options**, and choose **Pipeline for
review and export** before starting extraction. Check **Also run the other pipeline for
comparison** to see both drafts in **Compare model drafts**. Each pipeline runs once per selected model.
With both models, the primary model supplies the review draft.

The comparison pipeline stays out of review and exports even if it finishes
first. If the chosen run fails before saving a page, use **Resume** after
resolving the error. Older requests using `pipeline=both` retain their original
Default-first order and temporary comparison fallback.

Use **Start a new run** to repeat extraction. Once someone starts
review, the batch stays pinned to that run until an explicit switch. Existing
decisions stay with their original run.

`CENSUS_PIPELINE=default|pearl` sets the initial selection. Pearl model identifiers
use `pearl:@catalog/model` to distinguish the two methods in audits.
The ground-test CLI takes the same choice:
`python scripts/census_ground_test.py prepare ... --pipeline default|pearl|both`.
`PEARL_MAX_OUTPUT_TOKENS` sets Pearl's per-pass output allowance.

Both catalog pipelines read the columns of the batch for extraction, review and export.
Those are the known census fields, or the ones you named. The audit includes the kind of
record, the location and the batch name.
Row and column positions are found from the printed rules. Census pages start from
measurements of sample sheets for every decade except 1890. On any other form the ruled
table is found on the scan itself. The bar above the scan says when a position is only an
estimate. The 1890 option uses a limited population
schema because there is no cleaned 1890 workbook in this project. Separate
slave schedules are outside this workflow. Legacy Gemini supports 1950 only.
Cross-decade ground-truth tests use the benchmark CLI below. Portkey predictions
remain subject to human review; Gemini calibration bands cannot authorize them
for automatic acceptance. Existing Gemini runs and the explicit legacy CLI mode
remain supported, but new analyst choices are Anthropic and OpenAI only.

See [deployment settings](docs/DEPLOYMENT.md) for health checks, persistent
storage, secret-file mounting, retry limits, and local setup. This is a local
single-worker application; a public host needs authentication and TLS.

## Agent workflows

Use the [pstack model policy](pstack-models.md) for role and reasoning settings across agent harnesses. Use the [Workbench verification guide](skills/verify-census-workbench/SKILL.md) to run an isolated browser journey and capture evidence.

## Local workbench setup

Docker Compose builds the UI automatically. For local development and web tests,
use Node.js 24 and Python 3.12. From the repository root, install the dependencies
and build the Next.js pages before starting FastAPI.

```
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
npm ci --prefix frontend
npm run build --prefix frontend
```

For the local preview with its saved accounts, uploads and queue in
`outputs/row-preview/workbench`, start both services from one terminal.
This starts processing queued batches immediately and can incur provider charges.

```
./.venv/Scripts/python.exe scripts/start_local.py
```

Keep that terminal open. Do not start another worker for the same database.
On macOS or Linux, use `.venv/bin/python`. For a separately configured database,
run the web app and worker in separate terminals with `PYTHONPATH=src`.

```
python -m uvicorn workbench.web:app --host 127.0.0.1 --port 8000
python -m workbench.worker
```

FastAPI serves the app on port 8000 and starts a private Next.js renderer on demand.
It owns the public URLs, session and CSRF checks, database access, uploads, live
streams and downloads. The renderer receives page data on loopback and exits with
the web process. Rebuild and restart the web process after changing files in
`frontend/`. The worker and CLI do not start Node.

Run `python -m pytest -q` for backend and rendered HTML checks. With the virtual
environment active and Chrome installed, `npm test --prefix frontend` runs the
browser tests on a temporary database. Set `PW_CHANNEL=msedge` to use Edge.
The browser tests use a fixture and never start an extraction worker.

Provider configuration is shared across web, worker, extractor and benchmark.
The extractor also accepts an explicit catalog model:

```
python src/extract.py IMAGE_PATH 1950 OUTPUT_JSON @your_anthropic_catalog/claude-opus-5-6
```

Set `CENSUS_PROVIDER=gemini` and `GEMINI_API_KEY` only for the legacy extraction
CLI. No GPU or downloaded model is required.

## Reproducible ground-truth tests

Use [the Portkey workflow](PORTKEY_WORKFLOW.md) and the portable
[teammate skill](skills/census-ground-test/SKILL.md). The teammate supplies years,
a batch ZIP, or a scan folder. Codex handles the plan and verifies image-to-Excel
alignment, then runs both configured models and delivers the granular XLSX and
evidence ZIP. The default sample is three scans per year; request the full batch
explicitly to test every supplied scan. Their own Portkey key and catalog routes
are configured once with `python scripts/census_ground_test.py configure`.

```
python scripts/census_ground_test.py prepare --years 1880 1910 --output results/my-test
python scripts/census_ground_test.py run results/my-test/plan.json --output results/my-test
```

Verify the plan's page alignment and select the requested pages before adding
`--execute`. Example configs use generic catalog names; regenerate them with
`prepare` or replace those names with your own. Exact, previously reviewed image
and workbook hashes reuse saved mappings; Codex verifies unfamiliar scans.
These tests require locally available
images and cleaned workbooks; private keys and new downloads are not committed.

```
python scripts/census_ground_test.py finish results/my-test/plan.json --output results/my-test --node NODE_PATH
```

The [workbook reading guide](docs/WORKBOOK_GUIDE.md) explains denominators,
confidence, fuzzy matching, discrepancies and limitations. A
[Word copy](docs/census-workbook-reading-guide.docx) is included. These are pilot
agreement tests, not validated forecasts for uncleaned districts. The 1860
workbooks lack line numbers and require household alignment. Some other decades
need explicit reference-row ranges because numbering continues across scans.

Raw extraction JSON, CSV ledgers, hashes and source coordinates are preserved.
An optional Codex artifact-tool exporter creates the Excel review workbook;
CSV/JSON analysis needs only the Python dependencies. Credentials, reports and
newly downloaded source scans remain outside source control and container images.

## Validation

```
python -m pytest -q
docker compose config --quiet
docker build -t census-ocr:test .
```

Tests use mocked provider responses and an isolated database; they do not make
paid inference requests. GitHub Actions runs the tests and container build.
