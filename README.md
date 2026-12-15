# Census OCR proof of concept

Read handwritten Bastrop County census scans through Portkey, retain model
confidence and raw text, compare drafts against manually cleaned records, and
review every unresolved field before export.

## Analyst workbench

Copy `.env.example` to `.env` and configure your own Portkey API key and two
catalog model routes:

```
PORTKEY_MODEL=@your_anthropic_catalog/claude-opus-5-5
PORTKEY_COMPARISON_MODEL=@your_openai_catalog/gpt-6-astra
```

Start the web app and single checkpointing worker:

```
docker compose config --quiet
docker compose up --build -d
```

Open http://127.0.0.1:8000. Import a folder of authorized 1950 scans, confirm page
order, and identify covers. Choose **Anthropic**, **OpenAI**, or **Both** when
starting extraction. Both performs an independent read with each model; it does
not silently replace one provider with another. Use **Compare model drafts** to
inspect corresponding scan, line and field values. The normal review queue uses
the latest run with saved candidates; earlier drafts and reviewer decisions are
preserved. Model agreement and model confidence do not establish correctness.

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
- **Both pipelines** queues one run per pipeline, so **Compare model drafts**
  shows default and Pearl readings side by side.

`CENSUS_PIPELINE=default|pearl` in `.env` sets the preselected option; analysts
can still choose either per run. Internally a Pearl run's model is
`pearl:@catalog/model` (see `src/pipelines.py`), which keeps caches, run history
and comparison columns separate per pipeline. A batch has one review queue: when
one request starts several runs (both models and/or both pipelines), the first
selection (default pipeline, primary model) feeds the review queue and exports;
the others are comparison drafts shown under **Compare model drafts**. If the
first run has no saved pages yet, the queue temporarily uses a comparison draft;
once the first run saves pages (for example after Resume), the queue and exports
return to it, and decisions made on the fallback draft are not exported. The ground-test CLI takes the same choice:
`python scripts/census_ground_test.py prepare ... --pipeline default|pearl|both`.
`PEARL_MAX_OUTPUT_TOKENS` sets Pearl's per-pass output allowance.

The browser's evidence crops and review schema currently support 1950 only.
Cross-decade ground-truth tests use the benchmark CLI below. Portkey predictions
remain subject to human review; Gemini calibration bands cannot authorize them
for automatic acceptance. Existing Gemini runs and the explicit legacy CLI mode
remain supported, but new analyst choices are Anthropic and OpenAI only.

See [deployment settings](docs/DEPLOYMENT.md) for health checks, persistent
storage, secret-file mounting, retry limits, and local setup. This is a local
single-worker application; a public host needs authentication and TLS.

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

On macOS or Linux, use `.venv/bin/python`. Run the web app and worker in separate
terminals with `PYTHONPATH=src`:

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
python src/extract.py IMAGE_PATH 1950 OUTPUT_JSON @your_anthropic_catalog/claude-opus-5-5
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
