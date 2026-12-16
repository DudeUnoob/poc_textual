---
type: design-tdd
repos:
  - identifier: poc_textual
    sha: 2d1703578d0aa563534df852d0e75345cd3a88f4
status: eng-reviewed
system_design_approved: 2026-12-03
inputs: [03-research-realtime-review-workspaces.md, 04-prd-realtime-review-workspaces.md]
---

# TDD: Shared Workspace for Census Reviewers

## System Design

> Updated after `/plan-eng-review` (2026-12-03). Changes from the version approved earlier that day: live updates are **snapshot streams** (D9), not an event log; rows are reserved by an explicit **POST claim** (D11); the run is pinned at **first claim** (D10); admin actions go to **`audit_events`** (D5). The ledger below records every change.

### Today

```mermaid
flowchart LR
    BR[Browsers] -->|HTTPS| CF[CloudFront] -->|HTTP| WEB[uvicorn ×1]
    WEB -->|form POST + redirect| DB[(SQLite WAL)]
    WEB -->|SSE: poll ExtractionRun every 1 s| DB
    WK[worker ×1] --> DB
```

Constraints (research §2, §3, §5, §9):
- One uvicorn process and one worker share a SQLite file on one EC2 host.
- The only live channel is SSE that polls the database. It works with any number of processes.
- `origin/main` is ahead of this branch: it adds the review-source run rule (skip `comparison_only` runs). The build starts from `mvp-aws-deploy` with `main` merged in (D3).

### Live updates are snapshot streams computed from current state (D9)

Each open page holds one SSE stream. About once a second, the stream computes a small snapshot in a worker thread and sends it only when it differs from the last one sent. A reconnect simply gets a fresh snapshot. There is no event table, no retention and no replay, and lease expiry shows up on the next poll because presence is read from unexpired leases.

```mermaid
sequenceDiagram
    participant B as Bob's tab
    participant W as web (any process)
    participant DB as DB
    B->>W: GET /batches/7/stream?since=<ts>
    loop every 1 s (threadpool)
        W->>DB: grouped counts · unexpired leases · decisions since ts · run progress
        alt snapshot changed
            W-->>B: event: snapshot · data: {...}
        else unchanged for 15 s
            W-->>B: : keepalive
        end
    end
    Note over B,W: every 60 s the stream re-checks the session cookie; disabled or signed out → closes (A6)
```

```python
# Snapshot shape for one batch (dashboard snapshot = list of the per-batch summary part)
{
  "batch_id": 7,
  "rows_total": 212, "rows_done": 171, "rows_left": 41, "deferred": 2,
  "reserved": [{"page": 6, "line": 14, "by": "jaden@utexas.edu"}],      # unexpired leases
  "present": ["jaden@utexas.edu"],                                     # holders of unexpired leases
  "recent_saves": [{"page": 6, "line": 9, "by": "asher@utexas.edu", "at": "…"}],  # decisions since `since`
  "run": {"id": 12, "status": "running", "completed_pages": 7, "total_pages": 20},
  "review_run_id": 12, "newer_run_id": None,                           # drives the "switch review" offer
}
```

- **Streams:** `GET /stream` (dashboard: every batch's summary in one grouped query) and `GET /batches/{id}/stream` (batch page and review page, including that batch's run progress). One stream per page; the batch page no longer opens `/runs/{id}/events`.
- **Pages patch in place.** The review page never reloads on a stream message, so typed values survive reconnects.
- **Cost:** 2–3 indexed reads per open tab per second, about 60 reads/s at 20 tabs [estimated], run off the event loop (P1).

### A row is reserved by an explicit claim; saves are checked by field versions (D11, D4, D7)

```mermaid
sequenceDiagram
    participant A as Alice (tab id t1, new each page load)
    participant W as web
    participant DB as DB
    A->>W: GET /review/rows/next?batch_id=7   (read-only, no-store)
    W-->>A: shell page
    A->>W: POST /review/claim {batch_id, tab_id, csrf}
    W->>DB: BEGIN IMMEDIATE · pin run if unpinned (D10) · first queue row with no live lease · insert lease · member.last_*
    W-->>A: row form (canonical values, version per field, lease token, submission_id)
    loop every 30 s while active
        A->>W: POST /review/leases/renew
    end
    A->>W: POST /review/rows/{run}/{page}/{line} {values, versions, token, tab_id, submission_id, csrf}
    W->>DB: BEGIN IMMEDIATE
    alt submission_id seen before (D7)
        W-->>A: 303 → same result as first time
    else run no longer pinned (O3)
        W-->>A: "Review moved to run N" · values kept
    else another tab holds a live lease (D4)
        W-->>A: busy screen · values kept · Retry / Next row
    else any field version changed
        W-->>A: 409 · mine vs theirs (who, when) · Keep mine / Keep theirs
    else
        W->>DB: decisions (based_on_version, submission_id) · version+1 · release lease · member counts
        W-->>A: 303 → next row
    end
```

- **Leases** (`review_leases`, integer key `(run_id, page_id, line_number)`) last 120 s and are renewed every 30 s while the reviewer is active. Expired leases are ignored everywhere, and nothing has to clean them up.
- **Queue and counts:** the queue skips rows leased by others. Counts ignore leases (O5), and when only reserved rows remain the page says "All remaining rows are reserved by others".
- **Same user, other tab:** "You have this row open in another tab. Continue here?" Continuing moves the lease, and the old tab's save is refused as held.
- **Unchanged row, lapsed lease, no other holder:** saves (A4).
- **Reopen** (A1, O14): the batch page offers "Open a row: page __ line __" and a single-row GET. Reopened rows show every field with its **canonical value**; `confirmed` stores that canonical value; defer isn't offered on a reopened field.
- **One save path** (D6): the per-field screen is removed and `/review/next` redirects to `/review/rows/next`.

### Data model changes

```python
class FieldCandidate(Base):           # + version (NOT NULL, default 0), managed by SQLAlchemy version_id_col
    version: Mapped[int]

class ReviewDecision(Base):           # + what the reviewer saw, + replay key
    based_on_version: Mapped[int]
    submission_id: Mapped[str | None]   # unique with candidate_id
    # previous_value now = canonical value at based_on_version

class Batch(Base):                    # + uploader, + pinned run
    uploaded_by: Mapped[int | None]     # FK users.id
    review_run_id: Mapped[int | None]   # FK extraction_runs.id, set at first claim (D10), backfilled by migration

class User(Base):                     # + role, + forced password change (O9)
    role: Mapped[str]                   # "reviewer" | "admin"
    must_change_password: Mapped[bool]

class ReviewLease(Base):              # new; PK (run_id, page_id, line_number)
    batch_id, user_id, tab_id, token, expires_at

class BatchMember(Base):              # new; PK (batch_id, user_id); created by upload or a saved decision (O11)
    uploaded, rows_reviewed (distinct rows), last_page_id, last_line, last_active_at

class AuditEvent(Base):               # new; append-only: admin actions, manifest unlocks, conflict resolutions (O10)
    id, actor_id, action, target, before (JSON), after (JSON), created_at

class Export(Base):                   # + unique (batch_id, version) (D12.2)
```

### Run pinning, manifest lock and exports

- **Pin at first claim** (D10): `review_run_id` is set to the review-source run then in effect, whatever its status. Pages that run commits later still join the queue. A newer run only produces "Switch review to run N", whose confirm screen says "N reviewed fields stay on run M and won't carry over". A save on the old run is refused after a switch (O3).
- **Manifest lock** (D12.1): page number and type can't change once the batch is pinned; an admin can unlock, and the unlock is audited.
- **Exports** (D12.2): reserve `(batch_id, version)` in the database first, write into a temp folder, rename on success, clean up on failure. Values come from the highest-version final decision (C5).

### Accounts, admins, CSRF and audit

- `users.role` is reviewer or admin. One `accounts` service backs both `python -m workbench.users` and `/admin/users`, so the last-admin guard and `audit_events` apply to both (O9). The CLI gains `promote`.
- `must_change_password` is set on add/reset; the sign-in middleware sends that user to `/account/password` until they change it.
- CSRF is a double-submit token checked by a route dependency (form field or `X-CSRF-Token` header), not by middleware that parses upload bodies. `SameSite=Strict` stays.
- Conflict outcomes (409 shown, keep mine, keep theirs) are written to `audit_events`; the primary success measure is counted from them (O10).

### Schema migrations run once, in order, under a write lock (A2, O2)

An ordered list of idempotent steps in `src/workbench/migrations.py`, recorded in `schema_migrations`, runs at web startup under `BEGIN IMMEDIATE`; the worker waits until the head step is applied. Steps add columns with server defaults, create the new tables, assign versions to existing decisions in id order, backfill `batch_members` from decisions and `review_run_id` from the review-source rule (D10).

### Target picture

```mermaid
flowchart LR
    BR[Browsers] -->|HTTPS · HTTP/2| CF[CloudFront] -->|HTTP| WEB
    subgraph EC2 [EC2 today · ECS later]
        WEB[uvicorn]
        WK[worker ×1]
    end
    WEB -->|POST claim / save: BEGIN IMMEDIATE · lease · versioned update · decisions · audit| DB
    WEB -->|SSE snapshots: counts · leases · recent decisions · run progress| DB
    WK -->|candidates · progress| DB
    DB[(SQLite WAL · busy_timeout 5 s<br/>→ Postgres later, see TODOS.md)]
```

No new AWS resources. CloudFront's 60 s origin timeout is covered by the 15 s keepalive.

## Program Design

All choices in this section were made by the lead under the user's delegation (2026-12-03) and are listed in the final report.

### One module owns review state; routes stay thin (D2)

```diff
 src/workbench/
 ├── db.py              # + new columns and models, version_id_col, engine BEGIN IMMEDIATE hook, busy_timeout
+├── migrations.py      # ordered idempotent steps + schema_migrations
+├── workspace.py       # claims, leases, versioned save, membership, snapshots (the only writer of review state)
+├── accounts.py        # add/reset/disable/promote/demote with last-admin guard + audit (CLI and web)
+├── csrf.py            # token issue + require_csrf dependency
 ├── services.py        # extraction persist, export (version-safe), queue_query (pinned run, lease filter)
 ├── web.py             # routes call workspace/accounts; per-field routes removed
+├── admin.py           # /admin/users routes (APIRouter), require_admin
 ├── users.py           # CLI → accounts.py; + promote
 ├── worker.py          # unchanged except it waits for migrations
 ├── templates/
 │   ├── dashboard.html # Continue card, My/All tabs, live cards
 │   ├── batch.html     # live summary, reviewers, "Open a row", switch-run offer, manifest lock
 │   ├── review_row.html# claim shell + row form (canonical values, versions, submission_id)
+│   ├── review_busy.html, review_conflict.html, admin_users.html
-│   └── review.html    # removed (D6)
 └── static/
+    ├── workspace.js   # SSE snapshot client, tab id, claim, lease renewal, in-place patching
     └── review.js      # keyboard flow (unchanged behavior)
```

### `workspace.py` public surface

```python
def claim_next_row(s, *, batch_id: int, user: User, tab_id: str, prefer: tuple[int, int] | None = None) -> Claim | AllReserved | QueueEmpty
def claim_row(s, *, batch_id: int, page_id: int, line: int, user: User, tab_id: str, takeover: bool = False) -> Claim | Held | OwnOtherTab
def renew(s, *, lease_key: LeaseKey, user: User, tab_id: str, token: str) -> datetime | Lost
def save_row(s, *, form: RowSubmission, user: User) -> Saved | Replayed | Held | Moved | Conflict
def batch_snapshot(s, *, batch_id: int, since: datetime | None) -> dict
def dashboard_snapshot(s, *, user: User) -> dict          # one grouped query for all batches + my membership
def my_batches(s, *, user: User) -> list[BatchSummary]
```

- Each write function opens `write_tx(s)` (`BEGIN IMMEDIATE`). `apply_decision` and `canonical_value` move here and become private, so no route can write a decision another way (red flag #5).
- Results are small dataclasses. Routes map them to templates: `Held` → `review_busy.html`, `Conflict` → `review_conflict.html` with status 409, `Saved`/`Replayed` → 303.

### `save_row` checks in a fixed order

```text
save_row(form, user)
  write_tx
    if decision exists with (candidate_id, form.submission_id) → Replayed(original redirect)
    if batch.review_run_id != form.run_id                      → Moved(new run)
    lease = live lease on (run, page, line)
    if lease and (lease.user, lease.tab) != (user, form.tab)    → Held(holder)          # D4
    for field in form.fields:
      cand = load candidate; if cand.version != field.expected  → collect conflict
    if conflicts → audit("conflict_shown") → Conflict(mine, theirs)                      # nothing written
    for field: _apply_decision(cand, based_on_version=expected, submission_id)          # version_id_col bumps
    release lease · member.rows_reviewed (distinct) · member.last_active_at
  → Saved(next_url)
```

SQLAlchemy's `version_id_col` turns a concurrent writer that slips in between the check and the flush into a `StaleDataError`, which `save_row` maps to `Conflict` as well.

### Streams run off the event loop and re-check the session

```python
@app.get("/batches/{batch_id}/stream", response_class=EventSourceResponse)
async def batch_stream(request: Request, batch_id: int, since: str | None = None):
    last, quiet, checked = None, 0, time.monotonic()
    while not await request.is_disconnected():
        if time.monotonic() - checked > 60:
            if not await run_in_threadpool(auth.session_still_valid, request): break     # A6
            checked = time.monotonic()
        snap = await run_in_threadpool(_snapshot, batch_id, since)                        # P1
        if snap != last: yield ServerSentEvent(data=snap, event="snapshot"); last, quiet = snap, 0
        elif quiet >= 15: yield ServerSentEvent(comment="keepalive"); quiet = 0
        else: quiet += 1
        await asyncio.sleep(1)
```

### The browser client keeps the form and patches everything else

```text
workspace.js
  tabId = crypto.randomUUID()                 # per page load, never stored (D11)
  on review shell load → POST /review/claim {tabId} → render row form or busy/"continue here?"
  every 30 s if activity in last 2 min → POST /review/leases/renew; on Lost → banner "Your reservation lapsed"
  EventSource(stream) → on snapshot: patch counts, presence dots, "saved nearby" banner, switch-run offer
                        never touches inputs inside [data-review-form]
  on error → "Reconnecting…" badge; EventSource retries on its own
```

### Tests follow the existing fixtures

- `tests/test_workspace.py`: claim, renew, save branches (Replayed, Moved, Held, Conflict, Saved), reopen, counts with leases. Uses `_workbench(tmp_path, monkeypatch)` and a clock fixture for lease expiry.
- `tests/test_workspace_web.py`: two `TestClient` sessions against one temp SQLite file for the two-reviewer flows, CSRF 403, admin 403, last-admin guard, stream snapshot and session re-check (reading the SSE body with a timeout).
- `tests/test_migrations.py`: upgrade a pre-feature database copy; second run is a no-op; canonical values unchanged (O2).
- `tests/test_workspace_golden.py` + `tests/fixtures/workspace_golden.csv` (D8).
- Existing tests: keep `test_workbench.py` queue order and `test_export_safety.py`; update the latest-run test for pinning; move attribution to the row route. Re-derive line numbers after the `main` merge.

### Implementation deviations accepted (part 1: T2, T3, T6) [lead-decided]
- **O13 mechanism:** pysqlite's default transaction mode stays for ordinary sessions; only `db.write_tx()` sessions issue `BEGIN IMMEDIATE` (begin hook keyed on an execution option). Reason: `isolation_level=None` with plain `BEGIN` everywhere would make read-then-write sessions (worker progress, `persist_extraction`, `confirm_page`) fail at once with "database is locked" after a claim commits. Claims still serialize and wait for worker writes (tested).
- **`batches.manifest_unlocked`** column added to store the admin unlock (D12.1); `lock_manifest` re-locks; both audited.
- **API additions:** `claim_next_row(..., exclude=)` keeps skip-after-defer; `record_upload()` creates the uploader's membership; keep-mine / keep-theirs go through `save_row(conflict_choice=...)`.
- **`create_export` commits the caller's session** (it reserves the version row under `write_tx` before writing files).

### Implementation deviations accepted (part 2: T4, T5, T7) [lead-decided]
- CSRF is one app-wide dependency (`FastAPI(dependencies=[Depends(csrf.protect)])`) covering every POST; `/login` exempt; scripts read the token from `<meta name="csrf-token">`.
- Row URLs use the physical page number: `/batches/{id}/rows/{page_number}/{line}` (`?view=1` read-only); `/batches/{id}/open-row?page=&line=` redirects there.
- The batch stream also carries full run cards (`runs=`), so the batch page needs one stream; `/runs/{id}/events` stays for compatibility.
- Streams send a `signed_out` event before closing; the client goes to `/login`.
- "Skip this row" is a claim POST from the same tab, so the skipped row's lease is released at once.
- Claims swap the row in place and set the single-row URL; a reload then shows "Continue here?" (new tab id per load).
- "Keep theirs" discards my values for the whole row; fields that didn't conflict stay in the queue.
- Added: "reservation lapses soon" warning; per-field history on row and read-only views.
- **PRD decision 5 marker built:** `workspace.changed_by_others()` feeds "Changed by <reviewer> · N fields" on batch cards (live) and a per-field marker on row pages; it counts only fields whose newest final value is someone else's and differs from my last value.
- **Deploy note:** after migrating, every existing account is a reviewer; run `python -m workbench.users promote <email>` on the server for the first admin.

## Patterns to Follow

| Pattern | Where | Use it for |
|---|---|---|
| SSE that polls durable state, with keepalive | `src/workbench/web.py:442-467`, `static/progress.js` | Snapshot streams |
| Append-only decisions | `services.apply_decision` (`services.py:276-293`) | Reopen and history |
| Session identity from cookie, never the form | `web.py:62-77`, `tests/test_auth.py:47` | Reservation owner, uploader, admin checks |
| Lease acquire/renew/require/release | `origin/codex/supabase-architecture:src/workbench/leases.py` | Row reservations (port logic; replace its shared-cookie session id with the per-load tab id) |
| Optimistic version counter | SQLAlchemy `version_id_col` ([docs](https://docs.sqlalchemy.org/en/20/orm/versioning.html)) | Field versions |
| Review-source run rule | `origin/main:src/workbench/services.py` `latest_candidate_run_id_query` | Pinning (D10) |
| `_workbench(tmp_path, monkeypatch)` SQLite test setup | `tests/test_workbench.py:9` | Service-level tests |

## Scope

PRD scope, plus two data-safety fixes accepted in review: manifest lock (D12.1) and export versioning (D12.2). Not in scope: Postgres/ECS (TODOS.md), release gate and QA rule (Jaden, plan Q9), restricting batches per person.

## Eng Review (/plan-eng-review, 2026-12-03)

Target: `.agents/artifacts/realtime-review-workspaces/05-tdd-realtime-review-workspaces.md`, System Design (approved 2026-12-03). Inputs: `03-research…`, `04-prd…`. Imported for re-checking: findings E1–E13 from the unattended review on branch `rpi/realtime-review-workspaces` (`.claude/worktrees/realtime-review/.agents/artifacts/realtime-review-workspaces/05-tdd-realtime-review-workspaces.md:283-308`), per answer D1 = A.

### Scope record

feature answers: no cuts proposed (every feature traces to a PRD decision 1–6); structure: A (D2, one `workspace.py` module + `admin.py` routes); accepted scope: System Design as approved, arranged as one workspace module that owns `review_leases`, field versions, `batch_members` and `workspace_events`, with both save routes calling it; pending remedies: R1 base branch, R2 save while another tab holds the row, R3 retry idempotency, R4 event retention vs admin audit.

Scope Challenge result: **scope accepted as-is**.

### Premise table

| Premise | Claim | Receipt | Verdict |
|---|---|---|---|
| One web process | uvicorn runs without `--workers` | `docker-compose.yml:17` `command: uvicorn workbench.web:app --host 0.0.0.0 --port 8000` | true |
| SSE polls the DB | stream re-reads the run each second | `src/workbench/web.py:448-467` | true |
| Keepalive beats CloudFront | 15 s comment vs 60 s origin read timeout | `web.py:459`, `infra/mvp/main.tf:168` | true |
| CloudFront serves HTTP/2 | no `http_version` set; provider default is http2 | `infra/mvp/main.tf:152-190` (attribute absent) | unverified |
| Schema applies itself | new columns appear on deploy | `src/workbench/db.py:151-153` `Base.metadata.create_all(bind=engine)` creates tables only, never adds columns | **false** → finding A2 |
| Queue picks `MAX(run_id)` | cited `services.py:176-181, 341` | true on `2d17035`; **changed on `origin/main`**: `latest_candidate_run_id_query` skips `comparison_only` runs | stale → finding S1 |
| Lease code exists | `ReviewLease` on Supabase branch | `origin/codex/supabase-architecture:src/workbench/leases.py:19-27` | true |
| Version counter needs custom SQL | TDD hand-writes `UPDATE … WHERE version=:v` | SQLAlchemy `version_id_col` does this and raises `StaleDataError` ([docs](https://docs.sqlalchemy.org/en/20/orm/versioning.html)) | Layer 1 alternative → program design |

unverified=1

### Reality rows

REALITY: premise-table finding 8 premises, 1 false (create_all), 1 stale (run selection), unverified=1 `src/workbench/db.py:151`
REALITY: already-done finding origin/main has 3 newer workbench commits (review-source run rule, Pearl pipeline) not on this branch; no lease/event work anywhere `src/workbench/services.py:176`
REALITY: surface-check finding `python -m workbench.users promote` does not exist yet (users.py has add/reset/disable/list); other routes are proposals `src/workbench/users.py:61`
REALITY: binding-decisions pass no branch decisions logged; TDD follows PRD answers 1–6 and migration plan D8/D9/D14 `docs/AWS_MIGRATION_PLAN.md:157`
REALITY: numbers pass lease 120 s [estimated] `.agents/artifacts/realtime-review-workspaces/05-tdd-realtime-review-workspaces.md:106`; poll 1 s [estimated] `.agents/artifacts/realtime-review-workspaces/05-tdd-realtime-review-workspaces.md:32`; retention 7 d [estimated] `.agents/artifacts/realtime-review-workspaces/05-tdd-realtime-review-workspaces.md:64`; 6 connections [doc: MDN] `.agents/artifacts/realtime-review-workspaces/03-research-realtime-review-workspaces.md:272`
REALITY: deferred-asks pass no linked issue; request has no tracker link `.agents/artifacts/realtime-review-workspaces/01-request-realtime-review-workspaces.md:9`
REALITY: pr-count pass no ship policy file, default one PR per wave; checked `ls .gstack/ship-policy.json` → absent, commit 2d17035

## Decision ledger

### R1: Which branch the build starts from
Finding: S1, CRITICAL, confidence 9, `origin/main:src/workbench/services.py` `latest_candidate_run_id_query`, reviewer: lead
Plan baseline: TDD frontmatter `sha: 2d1703578d0aa563534df852d0e75345cd3a88f4` (branch `mvp-aws-deploy`); no base branch chosen
Runtime evidence: `git merge-base --is-ancestor 2d17035 origin/main` → not an ancestor. `origin/main` has 8 commits not on `mvp-aws-deploy`, including `6a81257 Address review: review-queue source…`, which makes the queue skip `comparison_only` runs. `mvp-aws-deploy` has the sign-in system (`User`, `users.py`) that main lacks. `git merge-tree --write-tree origin/main mvp-aws-deploy` → clean merge, no conflicts.
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1 build base | unspecified | new branch from `mvp-aws-deploy` with `origin/main` merged in first, tests green before feature work | new branch from `mvp-aws-deploy`; merge `origin/main` after the feature |
| Run pin rule (necessary work, PRD "keeps reviewing the extraction it started with") | first completed run | first completed **review-source** run (skips `comparison_only`) | same as A |
| R2–R4 | pending | pending | pending |

Question D3:
D3 — Which branch should the build start from?
Project/branch/task: mvp-aws-deploy; shared review workspace.
ELI10: The design was researched on mvp-aws-deploy, which has sign-in. Since then main got 8 commits this branch lacks, including a rule that keeps "comparison" extraction runs out of the review queue. The two branches merge cleanly today. Building first and merging later means the run-pinning code is written against the old queue rule and then fixed again.
Stakes if we pick wrong: run pinning written against the old queue rule could pin a comparison-only run, so reviewers review and export the wrong model's drafts.
Recommendation: A because the merge is clean now and pinning should be written once against the queue rule that will ship.
Completeness: A=10/10, B=7/10
Pros / cons:
A) Merge main first (recommended)
  ✅ Pinning and queue changes are written against main's review-source rule, once
  ✅ Merge is clean today (git merge-tree found no conflicts); tests run on the combined code first
  ❌ One extra merge commit and test run before feature work (human: ~30 min / CC: ~5 min)
B) Build first, merge main later
  ✅ Feature work starts immediately on the branch already deployed to EC2
  ❌ web.py and services.py both change heavily, so the later merge is likely to conflict and pinning must be redone
Net: five minutes now versus a likely conflicted merge and a second pass on pinning.
Header: D3 Base
Options:
A) Merge main first
New branch from mvp-aws-deploy, merge origin/main, run tests, then build. Run pinning follows main's review-source rule.
B) Build first, merge later
New branch from mvp-aws-deploy, build the feature, merge origin/main afterward. Run pinning follows main's rule after the merge.

State: approved
Actual answer: A) Merge main first (D3, 2026-12-03)
Accepted scope: create a feature branch from `mvp-aws-deploy`, merge `origin/main` into it, run the full test suite green before feature work; run pinning selects the first completed review-source run (main's `comparison_only` rule).
History: none

### Section 1 — Architecture findings

`[CRITICAL] (confidence: 9/10) origin/main:src/workbench/templates/review_row.html:36 + web.py:517-518 + services.py:294` — Reopening a corrected row silently reverts it. The form prefills `value="{{ candidate.normalized_value or '' }}"` (the AI value). `decide_row` then does `current = (candidate.normalized_value or "").strip()` / `action = "confirmed" if submitted == current else "corrected"`, and `confirmed` stores `candidate.normalized_value`. A reviewer who reopens Alice's "Louis" sees the AI's "Lewis", and Save writes "Lewis" back. Also `web.py:503` filters `FieldCandidate.status.in_(QUEUE_STATUSES)`, so finished rows can't be saved at all today. Imported E1 (Codex), confirmed. → **A1, carried forward** (PRD decision 5 + primary success measure).

`[CRITICAL] (confidence: 9/10) src/workbench/db.py:151-153` — `Base.metadata.create_all(bind=engine)` creates missing tables but never adds columns, so `field_candidates.version`, `batches.uploaded_by`/`review_run_id` and `users.role` would not exist on the production SQLite file. Both `web.py:54` and `worker.py:189` call `init_db()` at startup, so a schema step there runs twice at the same time. Imported E6/E7, confirmed. → **A2, carried forward** (necessary for approved System Design).

`[CRITICAL] (confidence: 8/10) origin/main:src/workbench/services.py:297` — `previous_value=candidate.normalized_value` records the AI value, not the value the reviewer was looking at. The approved primary success query ("replaced another reviewer's value without having seen it") cannot be answered from stored data. → **A3, carried forward** (PRD Success, primary).

`[HIGH] (confidence: 8/10) 05-tdd:83` — "require lease → UPDATE …" rejects a save when my lease lapsed even if nobody touched the row. That contradicts PRD "If a row changed after I opened it… saving does not go through", which allows unchanged rows. The TDD also doesn't say what happens when someone else holds a live lease at save time. → A4: the unchanged-row part is a factual correction to match the PRD (carried forward); **the held-by-another part is R2 (question)**.

`[HIGH] (confidence: 8/10) 05-tdd:64 + 05-tdd:153` — Retention sends `reset` when `Last-Event-ID` is older than "the oldest kept row", but admin rows are never pruned. So the oldest kept row stays ancient, the check never fires, and a long-disconnected client silently misses pruned events. → **R3 (question)**.

`[MEDIUM] (confidence: 7/10) src/workbench/web.py:62-77, 448` — `require_sign_in` checks the cookie once per request. An SSE stream is one long request, so a disabled user's open tab keeps receiving batch events (reviewer emails, values). Imported E12, confirmed. → **A6, carried forward** (PRD decision 6, "disable accounts").

`[INFORMATIONAL] (confidence: 8/10) origin/main:src/workbench/web.py:427, 534` — Two ways to review: the per-field flow (`/review/next`, `/candidates/{id}/decision`, `review.html`) and the row flow. `batch.html:13` links only `/review/rows/next`; the per-field flow is reachable only by typed URL. Every rule (lease, version, event, reopen) would need building twice. → **R4 (question)**.

**Design-twice.** Shape A (chosen, D2): module `workspace.py` with ~6 functions (`claim_next_row`, `open_row`, `renew`, `save_row`, `events_since`, `my_batches`), owning four tables. Shape B: a `ReviewRow` aggregate class loaded per request, with methods `reserve()/save()/release()`, plus a separate `EventLog`. A hides more behind less: callers never see leases or versions, while B exposes lease tokens and event writes to each route. Red flags on A: #6 two ways (R4); #5 split ownership if `services.apply_decision` stays callable outside `workspace.save_row` → `apply_decision` becomes private to `workspace.py`; #8 hand-synced event `kind` list in Python and JS → one `EVENT_KINDS` constant, rendered into the page.

### A1: Reopen and save compare against the current saved value
Finding: A1 above. Plan baseline: PRD decision 5 (A, "Anyone can reopen… Nothing is deleted") and PRD Success primary (approved 2026-12-03). Runtime evidence: lines quoted above.
State: approved (carried forward; no new choice, the only behavior consistent with the approved PRD)
Actual answer: PRD decision 5 = A; PRD Success approved
Accepted scope: the row form prefills each field with its **current canonical value** (latest final decision, else the AI value) and carries that field's version. `confirmed` stores the canonical value the reviewer saw, not `normalized_value`. `save_row` accepts finished statuses when the row was opened via Reopen. Regression test: reopen a corrected field, save without edits, canonical value unchanged.
History: none

### A2: Schema changes run as a versioned, single-runner migration
Finding: A2 above. Plan baseline: approved System Design adds 4 columns and 3 tables. Runtime evidence: `db.py:151-153`, `web.py:54`, `worker.py:189`.
State: approved (carried forward; necessary for the approved schema)
Actual answer: System Design approved 2026-12-03
Accepted scope: an ordered, idempotent migration step (tool chosen in Program Design) that adds the columns with server defaults (`version` NOT NULL DEFAULT 0, `role` DEFAULT 'reviewer'), creates the 3 tables, and backfills `batch_members`. It runs in one process under a write lock (`BEGIN IMMEDIATE` on SQLite); the worker waits for it. Test: migrate a copy of a pre-feature database; run it twice; it's a no-op the second time.
History: none

### A3: Decisions record what the reviewer saw
Finding: A3 above. Plan baseline: PRD Success primary measure. Runtime evidence: `services.py:297`.
State: approved (carried forward)
Actual answer: PRD Success approved 2026-12-03
Accepted scope: `review_decisions` gains `based_on_version` (the field version in the form) and `previous_value` becomes the canonical value at that version. The success query becomes: final decisions whose `based_on_version` is lower than the version written by a different reviewer's decision. Test: the 409-then-keep-mine path records the newer `based_on_version`.
History: none

### A4: An unchanged row saves even if my reservation lapsed
Finding: A4 (unchanged-row part). Plan baseline: PRD decision 2 text. Runtime evidence: `05-tdd:83`.
State: approved (factual correction to match the approved PRD)
Actual answer: PRD decision 2 = A
Accepted scope: a save with matching versions and no live lease held by another tab succeeds and re-takes the lease. Versions alone decide "changed". Test: lease expires, nobody else acts, save succeeds.
History: none

### A6: Open streams end when the session ends
Finding: A6 above. Plan baseline: PRD decision 6 (disable accounts). Runtime evidence: `web.py:62-77`, `web.py:448`.
State: approved (carried forward)
Actual answer: PRD decision 6 = A
Accepted scope: each stream re-validates the session cookie every 60 s [estimated] and closes on failure; the client goes to `/login`. Test: disable a user with an open stream; it closes within 60 s.
History: none

### R2: Saving while someone else holds the row
Finding: A4 (held-by-another part), HIGH, confidence 8, `05-tdd:83`, reviewer: lead; same concern as imported E2.
Plan baseline: PRD decision 2 = A (reservations; busy page when *opening* a held row); save-time behavior when another tab holds a live lease is unspecified.
Runtime evidence: unknown (proposed code). Path to reach it: my lease lapsed while I was idle, Bob opened the row (now holds it), and I return and press Save before Bob saves.
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R2 save while another tab holds a live lease | unspecified | refused: busy screen naming the holder, my typed values kept on screen, Retry and Next row buttons | allowed when versions match; Bob later gets a 409 |
| A4 unchanged row, no other holder | approved (A4) | saves | saves |
| R3 retention, R4 per-field flow, R5 retries | pending | pending | pending |

Question D4:
D4 — What happens if I save a row someone else has reserved in the meantime?
Project/branch/task: mvp-aws-deploy; shared review workspace, save rules.
ELI10: Your reservation lapses while you're idle. Bob opens the same row, so now he holds it. You come back and press Save before Bob does. Either your save is stopped and you're told Bob has it (your typing stays on screen), or your save goes through and Bob, still typing, hits the side-by-side conflict screen when he saves.
Stakes if we pick wrong: B makes the reservation meaningless at the worst moment; Bob's careful work turns into a conflict he didn't cause.
Recommendation: A because a reservation should mean the holder can finish without surprise, and nobody loses typed values either way.
Completeness: A=10/10, B=8/10
Pros / cons:
A) Holder wins; my save is paused (recommended)
  ✅ Matches the PRD's promise that a reserved row belongs to its holder until they save or go idle
  ✅ My typed values stay on screen with "Bob is reviewing this row" plus Retry when free and Next row
  ❌ I wait up to 2 minutes or move on, even though my values may be right (human: ~2h / CC: ~10 min)
B) First save wins if nothing changed
  ✅ No waiting: my save lands immediately when the versions still match
  ❌ Bob gets a 409 conflict screen mid-review for a row the app told him was his
Net: protect the person the app said owns the row, at the cost of a short wait for the one who wandered off.
Header: D4 Held save
Options:
A) Holder wins
My save is refused while Bob's lease is live: busy screen names him, my typed values stay, Retry and Next row buttons. Unchanged rows with no other holder still save (A4).
B) First save wins
My save goes through if versions match even though Bob holds the row; Bob gets the 409 conflict screen when he saves.

State: approved
Actual answer: A) Holder wins (D4, 2026-12-03)
Accepted scope: `save_row` refuses while another tab holds an unexpired lease on the row: busy screen naming the holder, the submitted values re-rendered, Retry and Next row actions, no decision written. Unchanged rows with no other live holder still save (A4). Test: Bob holds the row, Alice saves → refused with values kept; Bob saves → succeeds.
History: none

### R3: Where admin audit rows live, so event retention can detect gaps
Finding: HIGH, confidence 8, `05-tdd:64` ("A client whose `Last-Event-ID` is older than the oldest kept row gets a `reset` event") and `05-tdd:153` ("Events are never deleted by retention when their kind starts with `admin_`"), reviewer: lead.
Plan baseline: System Design approved 2026-12-03: one `workspace_events` table, 7-day retention, admin rows kept forever.
Runtime evidence: unknown (proposed). Reasoning: with day-1 admin rows kept, `MIN(id)` stays at day 1. A client returning on day 9 with `Last-Event-ID` from day 1 is not older than the oldest kept row, so it gets no `reset` and silently misses days 1–2 of pruned events.
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R3 admin audit storage | `workspace_events` rows with `admin_*` kind, never pruned | new append-only `audit_events` table (admin actions); `workspace_events` holds live-update kinds only and is pruned whole | keep one table; prune only non-admin kinds; store a `pruned_through_id` watermark and send `reset` when `Last-Event-ID < pruned_through_id` |
| Reset rule | oldest kept row | `Last-Event-ID < MIN(workspace_events.id)` | `Last-Event-ID < pruned_through_id` |
| Retention 7 d, pruning by the worker loop | approved / unspecified runner | same | same |

Question D5:
D5 — Where should admin actions be recorded so the live-update history can be trimmed safely?
Project/branch/task: mvp-aws-deploy; shared review workspace, event log.
ELI10: Live-update events are trimmed after 7 days. A page that reconnects after a long gap must be told "reload, you missed too much". The design detects that by looking at the oldest event still kept. But admin actions sit in the same table and are kept forever, so the oldest event never moves and the "reload" signal never fires. Either move admin actions to their own permanent table, or keep one table and remember how far it was trimmed.
Stakes if we pick wrong: a reviewer who leaves a tab open over a long weekend sees stale "who's here" and stale row states with no prompt to reload; saves stay safe (versions), but the screen is wrong.
Recommendation: A because permanent audit and short-lived notifications have different owners and lifetimes, and the migration plan already calls for an append-only audit_events table.
Completeness: A=10/10, B=9/10
Pros / cons:
A) Separate audit_events table (recommended)
  ✅ One rule per table: audit kept forever and append-only, live events trimmed wholesale with a simple reset check
  ✅ Matches docs/AWS_MIGRATION_PLAN.md step 6 (audit_events, INSERT-only), so no later rework
  ❌ One more small table and model (human: ~1h / CC: ~5 min)
B) One table plus a trim watermark
  ✅ No new table; the watermark row fixes the reset check
  ❌ Permanent audit and throwaway notifications share a table, so every prune and query must filter by kind
Net: one tiny extra table versus mixing two lifetimes in one table forever.
Header: D5 Audit
Options:
A) Separate audit table
New append-only audit_events table for admin actions; workspace_events holds live updates only, trimmed after 7 days; reset when Last-Event-ID is below the oldest kept id.
B) One table, watermark
Keep admin rows in workspace_events and never prune them; record pruned_through_id; reset when Last-Event-ID is below it.

State: approved
Actual answer: A) Separate audit table (D5, 2026-12-03)
Accepted scope: new append-only `audit_events` table (actor, action, target, before/after JSON, created_at) for admin actions; `workspace_events` holds live-update kinds only and is pruned after 7 days by the worker loop; streams send `reset` when `Last-Event-ID < MIN(workspace_events.id)`. Test: prune, reconnect with an older id → `reset`; admin rows survive pruning.
History: none

### R4: Remove the unlinked per-field review flow
Finding: INFORMATIONAL, confidence 8, `origin/main:src/workbench/web.py:427` (`@app.get("/review/next")`) and `:534` (`@app.post("/candidates/{candidate_id}/decision")`); `batch.html:13` links only `/review/rows/next`, reviewer: lead (design-twice red flag 6).
Plan baseline: TDD:113 "Both save routes (`decide_row`, `decide`) send `expected_version`", so both flows are kept and both get versioning.
Runtime evidence: `git show origin/main:src/workbench/templates/batch.html | grep review` → only `/review/rows/next`; the per-field page links only to itself (`review.html:7`).
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R4 per-field flow | kept; TDD versions both routes | removed: `/review/next` 303-redirects to `/review/rows/next`, `/candidates/{id}/decision` and `review.html` deleted, tests updated | kept and routed through `workspace.save_row` (single-field lease, versions, events, reopen) |
| R2, R3, A1–A6 | approved | unchanged | unchanged |
| R5 retries | pending | pending | pending |

Question D6:
D6 — Should the old one-field-at-a-time review screen go away?
Project/branch/task: mvp-aws-deploy; shared review workspace, review routes.
ELI10: There are two review screens: the main one reviews a whole census line at once, and an older one reviews a single field. Nothing in the app links to the older one any more; you only reach it by typing its URL. Every new rule (reservations, versions, conflict screen, reopen, live events) would have to be built and tested twice if both stay.
Stakes if we pick wrong: keeping it doubles the save rules, and a later fix that lands in only one screen reopens the silent-overwrite bug there.
Recommendation: A because nothing links to it and one save path is the safest way to keep the no-silent-overwrite promise.
Completeness: A=10/10, B=10/10
Pros / cons:
A) Remove it, redirect old links (recommended)
  ✅ One save path to protect and test; about 120 fewer lines [estimated] across web.py, review.html, review.js
  ✅ Bookmarks still work: /review/next redirects to the row screen for the same batch
  ❌ Anyone who preferred field-by-field review loses it (human: ~1h / CC: ~10 min)
B) Keep it, route it through the workspace module
  ✅ Field-by-field review stays available for anyone who uses it by URL
  ❌ Second lease shape, second conflict screen and second set of tests (human: ~1 day / CC: ~45 min)
Net: one well-tested path versus keeping an unlinked screen alive at double the cost.
Header: D6 Field flow
Options:
A) Remove and redirect
Delete /candidates/{id}/decision and review.html; /review/next redirects to /review/rows/next; update tests that used them.
B) Keep and upgrade
Keep the per-field screen and make it use workspace.save_row with its own lease, versions, conflict screen and events.

State: approved
Actual answer: A) Remove and redirect (D6, 2026-12-03)
Accepted scope: delete `POST /candidates/{id}/decision`, `review.html` and its JS branch; `GET /review/next?batch_id=N` 303-redirects to `/review/rows/next?batch_id=N`; rewrite `tests/test_auth.py:24,63` to use the row route; `workspace.save_row` is the only save path.
History: none

**Section 1 dispositions:** A1 accepted (carried forward, PRD 5); A2 accepted (carried forward, System Design); A3 accepted (carried forward, PRD Success); A4 accepted (factual correction, PRD 2); R2 accepted A (D4); R3 accepted A (D5); A6 accepted (carried forward, PRD 6); R4 accepted A (D6).

### Section 2 — Code quality findings

`[HIGH] (confidence: 8/10) origin/main:src/workbench/web.py:530` (`return RedirectResponse(f"/review/rows/next?batch_id={batch_id}{skip}", status_code=303)`) — A save that succeeded but whose 303 response was lost (flaky Wi-Fi, a double-click, Back then resubmit) re-POSTs with the old versions. With A1–A3 in place, that replay hits the version check and shows a 409 conflict screen whose "theirs" is the reviewer's own save. Nothing is lost, but it's a false alarm on the screen meant for real conflicts. Imported E9, confirmed by reasoning; no runtime probe (proposed code). → **R5 (question)**.

`[MEDIUM] (confidence: 7/10) origin/main:src/workbench/services.py` `canonical_value`: `decisions = sorted(candidate.decisions, key=lambda d: d.created_at)` — Final value order uses app-clock `created_at` (`datetime.utcnow` in each process). With more than one process, clock skew can reorder two saves. With versions in place, order should be by `version` (or decision id). → **C5, carried forward** (System Design: "works across any number of processes").

`[INFORMATIONAL] (confidence: 6/10) origin/codex/supabase-architecture:src/workbench/access.py` `submitted_csrf_token` — Medium confidence, verify this is actually an issue: it does `form = await request.form()` inside middleware, which parses multipart bodies there. `POST /batches` uploads whole image folders. → Program Design: CSRF check as a route dependency (forms) plus `X-CSRF-Token` header (JS), not a body-reading middleware.

`[INFORMATIONAL] (confidence: 7/10) src/workbench/worker.py:97-115` — `on_extraction_event` commits `update_progress` on every provider callback (retries, attempts). Emitting a `run_progress` event per call would flood `workspace_events`. → Program Design: emit only on phase or page change.

`[INFORMATIONAL] (confidence: 7/10) origin/codex/supabase-architecture:src/workbench/leases.py` `review_session_id` — reads a `review_session` **cookie**, which every tab shares; the TDD's per-tab `tab_id` (sessionStorage, `05-tdd:101`) needs a form field or header instead. A verbatim port would let two tabs of one person share a lease. → Program Design note.

### C5: Final value is ordered by version, not wall clock
Finding: C5 above. Plan baseline: System Design "works across any number of processes" (approved 2026-12-03).
State: approved (carried forward)
Actual answer: System Design approved 2026-12-03
Accepted scope: `canonical_value` takes the final decision with the highest field version (ties impossible after A2's version column); `created_at` is display-only. Test: two decisions with reversed `created_at` keep the higher-version value.
History: none

### R5: A replayed save is recognized, not shown as a conflict
Finding: R5 above, HIGH, confidence 8, reviewer: lead + imported E9 (Codex).
Plan baseline: none (TDD silent on retries); A1–A4, R2 approved.
Runtime evidence: unknown (proposed code).
Comparison grid:

| Choice | Current | A | B | C |
|---|---|---|---|---|
| R5 replay of a saved form | 409 conflict screen showing my own save as "theirs" | each rendered form carries a random `submission_id`; decisions store it (unique per field); a replay returns the original result (303 to the next row) | no id; on a version conflict where the newer decision is mine with identical values, treat as success | leave as is |
| A1–A6, C5, R2–R4 | approved | unchanged | unchanged | unchanged |

Question D7:
D7 — What should happen when the same save arrives twice?
Project/branch/task: mvp-aws-deploy; shared review workspace, save retries.
ELI10: Sometimes a save reaches the server but the "done" reply never reaches the browser (flaky Wi-Fi, a double-click, or Back then resubmit). The browser sends the same save again. Now the version numbers have moved, so the app thinks someone else changed the row and shows the conflict screen, with your own name as the other person. Nothing is lost, but the conflict screen is supposed to mean something.
Stakes if we pick wrong: reviewers learn to click through conflict screens because they're usually false alarms, and then they miss a real one, which is exactly the silent-overwrite risk this project exists to stop.
Recommendation: A because a submission id makes the replay check exact and cheap, so the conflict screen only appears for real conflicts.
Completeness: A=10/10, B=8/10, C=5/10
Pros / cons:
A) Submission id on every form (recommended)
  ✅ Exact: the server knows it already handled this exact form, and returns the same result
  ✅ Also stops double-click duplicates in review_decisions, keeping the audit trail clean
  ❌ One column with a unique index, plus a hidden field per form (human: ~2h / CC: ~10 min)
B) Guess from "newer save is mine with same values"
  ✅ No schema change; covers the common replay
  ❌ Can't tell my replay from a real second save I made in another tab with the same values
C) Leave it
  ✅ Nothing to build
  ❌ False conflict screens train reviewers to ignore the real ones
Net: a hidden field and a column buy a conflict screen people can trust.
Header: D7 Replays
Options:
A) Submission id
Each rendered row form carries a random submission_id; decisions store it with a unique index per field; a repeat returns the original result (303 to the next row) and writes nothing.
B) Same-values guess
No id; on a version conflict where the newer decision is mine with identical values, treat the save as already done.
C) Leave it
A replay shows the 409 conflict screen with my own earlier save as "theirs".

State: approved
Actual answer: A) Submission id (D7, 2026-12-03)
Accepted scope: each rendered row form carries a random `submission_id`; `review_decisions.submission_id` with a unique index on `(candidate_id, submission_id)`; `save_row` checks it first and, on a repeat, writes nothing and returns the original outcome (303 to the next row). Test: POST the same form twice → one decision per field, second response is the same 303.
History: none

**Section 2 dispositions:** R5 accepted A (D7); C5 accepted (carried forward); CSRF-in-middleware, worker event flooding and per-tab id → Program Design notes (informational, no remedy question).

### Section 3 — Test review

Framework: pytest (`pytest.ini`: `testpaths = tests`), SQLite fixtures via `_workbench(tmp_path, monkeypatch)` (`tests/test_workbench.py:9`) and the `TestClient` `client` fixture in `tests/test_auth.py`. 25 workbench and auth tests exist today; none use two sessions, the SSE endpoints, or migrations.

```
CODE PATHS (proposed)                                   USER FLOWS
[+] workspace.claim_next_row(batch, user, tab)          [+] Two reviewers, one batch
  ├── [GAP] free row → lease + member.last_*              ├── [GAP] [→E2E] A and B open next → different rows
  ├── [GAP] all rows leased by others → "all busy"        ├── [GAP] [→E2E] B opens A's row by URL → busy page
  ├── [GAP] own expired lease → re-take                   └── [GAP] [→E2E] A idles 2+ min, B gets the row
  └── [GAP] pinned run only (comparison_only skipped)   [+] Save and conflict
[+] workspace.save_row(form)                              ├── [GAP] [→E2E] stale save → 409 shows mine vs theirs, values kept
  ├── [GAP] replay submission_id → original 303 (R5)      ├── [GAP] "keep mine" re-submits with new versions
  ├── [GAP] another tab holds live lease → busy (R2)      ├── [GAP] double-click Save → one decision (R5)
  ├── [GAP] versions match, no holder → save (A4)         └── [GAP] reopen corrected row, save untouched → value kept (A1)
  ├── [GAP] any version mismatch → rollback + 409       [+] Live updates
  ├── [GAP] reopen of finished row allowed (A1)           ├── [GAP] save in tab A → tab B stream gets row_saved
  ├── [GAP] confirmed stores canonical value (A1)         ├── [GAP] reconnect with Last-Event-ID → missed events only
  ├── [GAP] decision.based_on_version recorded (A3)       ├── [GAP] Last-Event-ID older than pruned → reset (R3)
  └── [GAP] one commit: decisions + event + member        └── [GAP] disabled user's stream closes ≤60 s (A6)
[+] workspace.events_since(batch, last_id)              [+] Dashboard / resume
  ├── [GAP] batch filter, id order                        ├── [GAP] My batches = uploaded or reviewed
  └── [GAP] reset when last_id < MIN(id)                  └── [GAP] Continue → last row, or next free if leased
[+] canonical_value by version (C5)  [GAP]              [+] Admin
[+] migration step (A2)                                   ├── [GAP] reviewer → /admin/users 403
  ├── [GAP] pre-feature DB copy upgrades, data intact     ├── [GAP] last admin cannot be demoted/disabled
  └── [GAP] second run is a no-op                         └── [GAP] admin action → audit_events row (R3)
[+] CSRF dependency  [GAP] missing/wrong token → 403    [+] Removed flow (R4)
[+] pin review run  [GAP] new run → "switch" offer only    └── [GAP] /review/next → 303 /review/rows/next
EXISTING, at risk of regression
  ├── [★★ TESTED] queue order + skip/defer — tests/test_workbench.py:136
  ├── [★★ TESTED] latest-run isolation — tests/test_workbench.py:63 (becomes pinned run)
  ├── [★★★ TESTED] decision attributed to session user — tests/test_auth.py:47 (moves to row route, R4)
  ├── [★★ TESTED] export formula safety — tests/test_export_safety.py:29
  └── [★★ TESTED] run snapshot / progress — tests/test_workbench.py:156

COVERAGE: 5/37 paths tested (14%) | Code paths: 0/22 new | User flows: 0/15 new
QUALITY: ★★★:1 ★★:4 ★:0 | GAPS: 32 (8 E2E-style two-client tests)
```

E2E here means two `TestClient` sessions against the real app and a temp SQLite file (no browser); the stream tests read the SSE body with a timeout.

Every GAP above is required proof of an approved behavior (D2–D7, A1–A6, C5) and is carried forward without another question. The existing tests at risk need an explicit regression contract (Iron Rule) → **R6**.

### R6: Regression contract for existing review behavior
Finding: CRITICAL (regression rule), confidence 8, `tests/test_workbench.py:63,136`, `tests/test_auth.py:47`, `src/workbench/services.py` `queue_query`/`create_export`, reviewer: lead.
Plan baseline: none recorded.
Runtime evidence: tests listed above pass today (`34 passed`, research §Methodology).
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| Queue order (deferred last, priority, page, line, field) | tested `test_workbench.py:136` | preserved; plus leased rows skipped | preserved only for single-user tests |
| Run used by queue/counts/export | `MAX(run_id)` w/ review-source rule (main) | intentional change: pinned run; test updated from `:63` to assert pinning + switch | same change, old test deleted |
| Decision attribution | `test_auth.py:47` per-field route | preserved, rewritten on the row route (R4) | preserved, rewritten on the row route |
| Export values | latest final decision by time | intentional change: highest version (C5); existing export tests kept green | same |
| Golden end-to-end | none | new: one fixture batch, two reviewers, export → CSV equals expected rows | none |

Question D8:
D8 — How strictly should today's review behavior be locked down while we change it?
Project/branch/task: mvp-aws-deploy; shared review workspace, regression tests.
ELI10: The change touches the review queue, the save path and exports, which work today and have tests. Some behavior changes on purpose (queue skips reserved rows, the queue follows the pinned run, final values go by version). Everything else must stay exactly the same: queue order, who gets credited, what the export contains. Option A also adds one end-to-end test that runs a whole batch through two reviewers and compares the exported CSV to a known answer.
Stakes if we pick wrong: a quiet change to queue order or export contents reaches the research dataset without anyone noticing, the same silent-error class this project is fixing.
Recommendation: A because the export is the product, and one golden end-to-end test is the cheapest way to prove it didn't move.
Completeness: A=10/10, B=7/10
Pros / cons:
A) Keep the tests and add a golden export test (recommended)
  ✅ Existing queue, attribution and export tests stay; intentional changes get their tests updated, not deleted
  ✅ One golden test: fixture batch, two reviewers with a conflict and a reopen, exported CSV equals expected
  ❌ The golden fixture must be updated when columns change on purpose (human: ~3h / CC: ~15 min)
B) Keep the unit tests only
  ✅ Less to maintain; unit tests still cover each rule
  ❌ Nothing proves the export as a whole, which is where a silent error would land
Net: one fixture file buys proof that the dataset didn't change by accident.
Header: D8 Regression
Options:
A) Tests + golden export
Preserve queue order, attribution and export tests; update the intentional-change tests (pinned run, version order); add one two-reviewer golden export test.
B) Unit tests only
Preserve and update the existing unit tests; no end-to-end golden export test.

State: approved
Actual answer: A) Tests + golden export (D8, 2026-12-03)
Accepted scope: keep `test_workbench.py:136` (queue order) and `test_export_safety.py:29` unchanged and green; rewrite `test_workbench.py:63` to assert the pinned review-source run and the explicit switch; move `test_auth.py:47` to the row route; add `tests/test_workspace_golden.py`: fixture batch, two reviewers, one 409 + keep-mine, one reopen, export CSV equals `tests/fixtures/workspace_golden.csv`.
History: none

**Section 3 dispositions:** 32 GAP paths accepted as required proof (carried forward with D2–D7, A1–A6, C5); R6 accepted A (D8). Tests made obsolete: the per-field route tests at `tests/test_auth.py:24,63` (rewritten on the row route, R4).

### Section 4 — Performance findings

`[MEDIUM] (confidence: 7/10) src/workbench/web.py:449` — `with SessionLocal() as session:` runs synchronous DB calls inside the `async def run_events` generator, on the event loop. Today that's ~5 COUNT queries per open stream per second. The new streams follow the same pattern, so a slow query (SQLite write lock, a large batch) stalls every request on the single uvicorn process. Scale: ~20 tabs × 1 poll/s ≈ 20 queries/s [estimated]. Imported E11, confirmed. → **P1, carried forward**: run each poll in `run_in_threadpool`.

`[MEDIUM] (confidence: 7/10) src/workbench/web.py:193` — `counts = {batch.id: review_row_count(session, batch.id) for batch in batches}` is one grouped COUNT per batch per dashboard load (N+1). A live dashboard that refetches on events multiplies it: 9 batches × every `row_saved` × open dashboards [estimated]. → **P2, carried forward**: one grouped query for all batch summaries (`GROUP BY batch_id`), and stream events carry the changed batch's new counts so dashboards patch one card instead of refetching.

`[INFORMATIONAL] (confidence: 8/10) 05-tdd:55` — `batch_id … index=True` alone; the poll is `WHERE batch_id=? AND id>?`. → **P3, carried forward**: composite index `(batch_id, id)`.

Lease renewals (every 30 s per active tab) write `review_leases` but emit no event; at ~5 reviewers that is ~10 writes/min [estimated]. No finding.

### P1–P3: Stream polls off the event loop; one grouped dashboard query; composite event index
Plan baseline: System Design approved 2026-12-03 (live dashboard, 1 s poll). State: approved (carried forward; necessary for the approved live behavior on one process). Accepted scope: P1 `run_in_threadpool` for every stream poll; P2 grouped summary query + per-batch counts in event payloads; P3 index `(batch_id, id)` on `workspace_events`. Test: stream test asserts a concurrent normal request completes while a stream is open (P1).

**Section 4 dispositions:** P1–P3 accepted (carried forward).

### Outside Voice

Codex (`gpt-6.2-astra`, plan-review) ran to completion with 13 findings, but its output failed the gate's marker check (`REASON: missing_markers`), so it counts as **unavailable**: no coverage credit. Native fallback (Claude `Plan` subagent, 82 s, within the 5-minute timer) completed with 12 findings and `VERDICT: FINDINGS`. Every finding below was re-verified by the lead against code before it was accepted. Reviewer tags: `codex*` = from the unvalidated Codex output, `native` = fallback subagent.

| # | Finding | Sev | Source | Lead verification | Disposition |
|---|---|---|---|---|---|
| O1 | Pin "when the first run completes" leaves failed/partial runs and all existing batches with no queue or export | High | codex* 2, native 3 | `origin/main` 8b87903 keeps failed review runs usable; TDD:147 pins on completion only; A2 has no `review_run_id` backfill | **R8 (question)** |
| O2 | Existing decisions have no versions, so C5 can't order them | High | codex* 3 | `ReviewDecision` has only `id`, `created_at` (`db.py:87-97`) | carried forward → A2/C5 |
| O3 | A save on the old run after "switch" succeeds but never reaches the export; switching drops all prior work silently | High | codex* 4, native 4 | decisions key on `field_candidates.id` (`db.py:90`), one run per candidate | carried forward → O3 |
| O4 | Manifest edits after review can drop or relabel a whole page in the export | High | codex* 5 | `confirm_page` has no run/review guard (`web.py` `confirm_page`); export skips non-census pages | **R9.1 (scope)** |
| O5 | Lease filter inside `queue_query` makes reserved rows vanish from counts, so the last reserved row shows "all resolved" | High | codex* 6 | `review_queue_count`/`review_row_count` wrap `queue_query` (`services.py:222,226`) | carried forward → O5 |
| O6 | Tab id can't reach the server on a GET/redirect; sessionStorage is copied on "duplicate tab"; GET now writes (prefetch, back button) | High | codex* 7, native 6, 7 | `leases.review_session_id` reads a shared cookie; TDD:76-78 reserves on GET | **R10 (question)** |
| O7 | Stream `reset` reloads the page and erases a dirty review form | High | codex* 8 | TDD:64 "gets a `reset` event and reloads" | folded into **R7** |
| O8 | Two exports at once pick the same version; a failed write blocks the batch's exports | High | codex* 9 | `services.py:338-340` max+1 then `mkdir(exist_ok=False)` | **R9.2 (scope)** |
| O9 | Temporary passwords are never forced to change; the CLI and the web can both change accounts, so admin guards and audit can be bypassed | High | codex* 10 | `login` issues a full session (`web.py:90-101`); `reset_user` sets `active=True` (`users.py:42`) | carried forward → O9 |
| O10 | A3's success query flags normal sequential edits | Medium | codex* 11 | stale saves are rejected (409) and never become decisions, so the query must count conflicts at save time | carried forward → A3 amended |
| O11 | Opening a row makes you a "member"; `rows_reviewed` counts saves, not rows | Medium | codex* 12 | TDD:139-140 | carried forward → O11 |
| O12 | Expired leases emit nothing, so presence and counts in an event-driven UI go stale; the event log is more machinery than ~5 reviewers need | High | native 1, 2, codex* 13 | the only lease kinds are `row_reserved`/`row_released` (TDD:56); expiry writes nothing | **R7 (reopens System Design decision 1)** |
| O13 | `BEGIN IMMEDIATE` isn't possible with pysqlite's default transactions; no busy timeout | Medium | native 5 | `db.py:138-146` sets only WAL and foreign keys | carried forward → O13 |
| O14 | Reopen has no entry point: no screen lists finished rows, no single-row GET | Medium | native 8 | row form shows only `QUEUE_STATUSES` fields (`web.py` `review_row_next`) | carried forward → O14 |
| O15 | Defer on a reopened finished field would erase its exported value | Low | native 11 | `canonical_value` returns None when the newest decision is `deferred` | carried forward → O14 |
| O16 | Export fix and `tests/test_export_safety.py` are uncommitted / untracked, so a branch from `2d17035` loses them | High | codex* 1 | `git ls-files --error-unmatch tests/test_export_safety.py` → not tracked; `git status` → `M src/workbench/services.py` | carried forward → R1 prerequisite |
| O17 | Line numbers in R6 come from before the merge; lease keys should be integer columns; two streams on the batch page | Low | native 9, 10, 12 | true by inspection | Program Design notes |

**CROSS-MODEL:** both reviewers independently found O1 (pinning), O6 (tab identity / GET writes) and O12 (stale presence). The native reviewer alone proposes replacing the event log; Codex alone found the export race, manifest mutability and account bypass.

### Carried-forward outside fixes (necessary for approved behavior; no new choice)
State: approved. Answer references in brackets.
- **O2** [System Design, C5]: the A2 migration assigns `version` to existing decisions in `id` order per candidate and sets each candidate's `version` to its latest. Test: a pre-feature DB keeps the same canonical value for every field after migration.
- **O3** [PRD "keeps reviewing the extraction it started with"]: `save_row` checks the batch's current `review_run_id` inside the save transaction; a mismatch refuses the save with "Review moved to run N", keeping the typed values. The switch confirm screen states "N reviewed fields stay on run M and won't carry over". Test: switch, then save on the old run → refused, values kept.
- **O5** [PRD "rows left"]: counts ignore leases. The queue skips leased rows; when only leased rows remain it shows "All remaining rows are reserved by others" rather than "all resolved". Test: one reserved row left → count 1, reserved screen.
- **O9** [PRD decision 6: "temporary password that must be changed at first sign-in"; correction: today this is *not* enforced]: `users.must_change_password`, enforced by the sign-in middleware; one `accounts` service used by both the CLI and `/admin/users`, so the last-admin guard and `audit_events` apply to both. Test: CLI disable of the last admin is refused.
- **O10** [PRD Success, A3 amended]: the primary measure is computed at save time: count 409 conflicts and their resolutions (keep mine / keep theirs) in `audit_events`; a decision written with `based_on_version` ≠ the version it replaced is impossible by construction and is asserted, not measured. A3's query text is superseded.
- **O11** [PRD "batches I uploaded or reviewed in"]: membership is created by upload or by a saved decision, not by opening a row. `rows_reviewed` counts distinct rows. Opening still updates `last_page_id`/`last_line` for Continue.
- **O13** [System Design: "two tabs can't both win the same row"]: engine sets `isolation_level=None` with a `begin` event that issues `BEGIN IMMEDIATE` only for write sessions opened through `workspace.write_tx()`; `PRAGMA busy_timeout=5000`. Test: claim while the worker is mid-`persist_extraction` waits, then succeeds.
- **O14** [PRD decision 5, "A finished row shows Reopen"]: the batch page gets "Open a row: page __ line __" and a single-row GET (`/batches/{id}/rows/{page}/{line}`), which the busy page and "Changed by" links also use. Reopened rows show all fields with their canonical values. Defer is not offered on a reopened field (O15).
- **O16** [R1 "tests green before feature work"]: before branching, the uncommitted export fix, auth hardening and `tests/test_export_safety.py` are committed on `mvp-aws-deploy` (your call to commit). Also noticed and left untouched: an untracked `poc_textual/` directory at the repo root that looks like a nested copy of the repo.

### R7: Live updates: event log or snapshot streams (reopens System Design decision 1)
Finding: O12 + O7, High, confidence 8; sources: native 1, 2; codex* 8, 13; lead verified TDD:56, TDD:64.
Plan baseline: System Design decision 1 = A ("`workspace_events` table that each SSE stream reads"), approved 2026-12-03; R3 = A (separate `audit_events`, 7-day pruning, reset on gap).
Reason for reopening: concrete new risk. Lease expiry writes no row, so an event-driven dashboard keeps showing a reviewer who closed their laptop, and "rows left" never comes back after their reservation lapses. The approved `reset` path reloads the page and discards a reviewer's typed values.
Runtime evidence: unknown (proposed); existing `run_events` (`web.py:442-467`) is already a snapshot stream: poll, diff, send on change, and it recovers from any reconnect.
Comparison grid:

| Choice | Current (approved) | A | B |
|---|---|---|---|
| R7 live channel | `workspace_events` log; stream sends rows with `id > Last-Event-ID`; prune 7 d; `reset` reloads | snapshot streams: each poll computes current state (counts, unexpired leases → presence, recent saves since a timestamp cursor) and sends it when it changes; no `workspace_events` table, no pruning, no reset | keep the log; add an authoritative snapshot on connect and every 15 s for presence/counts; `reset` refreshes data in place instead of reloading |
| Lease expiry visible | no | yes (computed from `expires_at` at read time) | yes (periodic snapshot) |
| Dirty form on reconnect | reloaded, lost | untouched (data patched in place) | untouched |
| `audit_events` (R3) | approved | kept | kept |
| Postgres ordering caveat | needs advisory lock | gone | stays |
| Queries per open tab per poll [estimated] | 1 | 2–3 (grouped counts, leases, recent decisions) | 1 + snapshot every 15 s |

Question D9:
D9 — Should live updates send current snapshots instead of replaying an event log?
Project/branch/task: mvp-aws-deploy; shared review workspace, live channel (reopens your System Design decision 1).
ELI10: You approved an event log: every change writes a row, and each open page replays rows it hasn't seen. Two reviewers found a hole. When someone's reservation simply expires (laptop closed), nothing writes a row, so every screen keeps showing them as "here" and the row stays missing from "rows left". Also, the plan's catch-up after a long disconnect reloads the page, which wipes what you were typing. The alternative is what the extraction progress screen already does: each second, look up the current state and send it if it changed.
Stakes if we pick wrong: stale "Jaden is reviewing here" dots and wrong counts erode trust in the live view; a reload mid-edit loses a reviewer's typing.
Recommendation: A because the screens only ever show current state, expiry is computed for free, and the app already runs this exact pattern for extraction.
Completeness: A=10/10, B=9/10
Pros / cons:
A) Snapshot streams (recommended)
  ✅ Always correct after expiry, reconnect or restart: the next poll recomputes from leases, counts and recent decisions
  ✅ Deletes the workspace_events table, pruning job, reset path and the Postgres ordering caveat
  ❌ 2–3 small queries per tab per second instead of 1; about 60 queries/s at 20 tabs [estimated], trivial for SQLite reads
B) Keep the event log, add periodic snapshots
  ✅ Keeps your approved design and a replayable history of live events
  ❌ Two mechanisms for one screen (events plus snapshots) to keep consistent, plus pruning and the Postgres lock
Net: one self-healing mechanism the app already uses, versus your approved log plus a patch for its blind spot.
Header: D9 Live data
Options:
A) Apply: snapshot streams
Replace workspace_events with snapshot streams (counts, unexpired leases, recent saves since a cursor), sent on change; no pruning or reset; audit_events stays.
B) Keep the event log
Keep workspace_events as approved; add a snapshot on connect and every 15 s, and make reset refresh data in place instead of reloading.
C) Investigate first
Spend up to 30 minutes [estimated] prototyping both against a 20-tab load on SQLite, then ask again; decision 1 stays as approved meanwhile.
D) Defer this change
Keep decision 1 unchanged for now and record O12/O7 as unresolved risks.

State: approved
Actual answer: A) Apply: snapshot streams (D9, 2026-12-03)
Accepted scope: no `workspace_events` table. `GET /stream` (dashboard) and `GET /batches/{id}/stream` poll in a threadpool about once a second, build a snapshot (grouped counts per batch, unexpired leases → presence, decisions since the client's timestamp cursor for the "saved nearby" banner, run progress for that batch), and send it only when it differs from the last one sent. Reconnect sends a fresh snapshot; no pruning and no reset; pages patch data in place and never reload a review form. `audit_events` (R3) stays. Superseded by this answer: R3's pruning/reset rule, P2's "counts in event payloads" (snapshots carry counts), P3's `workspace_events` index, and the Postgres advisory-lock caveat. Tests: lease expires → presence drops within 2 polls; reconnect → full snapshot; dirty form untouched on reconnect.
History: System Design decision 1 = A (event log), approved 2026-12-03; R3 = A (D5). Reopened for O12/O7; replaced by D9 = A.

### R8: Which run a batch reviews, for failed, partial and existing batches
Finding: O1, High, confidence 8; sources: codex* 2, native 3; lead verified TDD:147 ("`batches.review_run_id` is set when the first run completes") and `origin/main` 8b87903 ("failed review run keeps Resume").
Plan baseline: TDD:147 + R1 accepted scope ("run pinning selects the first completed review-source run").
Runtime evidence: candidates are saved page by page while a run is running (`worker.py:132`), and main lets reviewers work a failed run's pages. Existing production batches would start with `review_run_id = NULL`.
Comparison grid:

| Choice | Current (approved) | A | B |
|---|---|---|---|
| R8 when the pin is set | first **completed** review-source run | the first time anyone claims a row in the batch, pin the review-source run in effect then (main's rule), whatever its status: running, failed or completed | keep: pin on completion only; before that the queue follows main's rule unpinned |
| Existing batches | NULL, undefined | migration backfills each batch with its current review-source run | migration backfills completed runs only |
| Switch (O3) | approved | unchanged | unchanged |

Question D10:
D10 — When should a batch lock onto the extraction run being reviewed?
Project/branch/task: mvp-aws-deploy; shared review workspace, run pinning.
ELI10: A batch should keep reviewing the same extraction even if someone starts a new one. The plan locks it in when an extraction finishes. But reviewers already review pages while extraction is still running or after it fails, and the existing batches on the server have never been locked. Locking at "the first time anyone opens a row" covers all three cases.
Stakes if we pick wrong: a failed or half-finished extraction never gets locked, so a new run started later silently replaces the queue under reviewers who are mid-batch, the same bug pinning exists to fix.
Recommendation: A because the moment work starts is the moment the run must stop changing, whatever state extraction is in.
Completeness: A=10/10, B=6/10
Pros / cons:
A) Apply: lock at first claim, backfill all (recommended)
  ✅ Covers running, failed and completed runs, and every existing batch on the server, with one rule
  ✅ Matches main's "failed review run keeps Resume" behavior instead of fighting it
  ❌ A batch locks onto a still-running run; later pages from that same run still flow in, which is intended (human: ~2h / CC: ~10 min)
B) Keep: lock when extraction completes
  ✅ Unchanged from the approved design
  ❌ Failed and in-progress runs stay unlocked, so the silent queue swap can still happen there
Net: one rule that covers every real case versus the approved rule with a gap where work already happens.
Header: D10 Pin
Options:
A) Apply: lock at first claim
Pin the review-source run in effect when the first row is claimed, whatever its status; migration backfills every existing batch with its current review-source run.
B) Keep: lock on completion
Pin only when a review-source run completes; unpinned batches follow main's rule; migration backfills completed runs only.
C) Investigate first
Check production batches (runs, statuses, decisions per run) for up to 20 minutes [estimated], then ask again; R8 stays pending.
D) Defer this change
Keep the approved completion rule and record O1 as an unresolved risk.

State: approved
Actual answer: A) Apply: lock at first claim (D10, 2026-12-03)
Accepted scope: `batches.review_run_id` is set inside the first claim transaction to the review-source run in effect (main's `comparison_only` rule), whatever its status; pages that run commits later still join the queue. The A2 migration backfills every existing batch with its current review-source run (NULL only if it has no candidates). A newer run only produces the "switch review" offer (O3). Tests: claim during a running run pins it; a failed run's batch is pinned and reviewable; backfilled batch exports the same rows before and after migration.
History: R1 accepted scope (D3) named "first completed review-source run"; superseded by D10 = A.

### R10: How a tab reserves a row
Finding: O6, High, confidence 8; sources: codex* 7, native 6, 7; lead verified TDD:76-78 (reserve inside `GET /review/rows/next`) and `origin/codex/supabase-architecture:src/workbench/leases.py` `review_session_id` (reads a `review_session` cookie shared by all tabs).
Plan baseline: System Design: reserve on GET; `tab_id` "random per tab, from sessionStorage" (TDD:101); same person in two tabs = two holders (TDD:109); R2 = A (holder wins).
Runtime evidence: a plain link or 303 redirect carries cookies but not `sessionStorage`, so the server can't learn the tab id on that GET. Browsers copy `sessionStorage` on "Duplicate tab". GET also runs on prefetch, reload and Back.
Comparison grid:

| Choice | Current (approved) | A | B |
|---|---|---|---|
| R10 where the reservation happens | inside `GET /review/rows/next` | `POST /review/claim` (CSRF-protected) from the review page's script, carrying a tab id made fresh on every page load; GET pages only read, with `Cache-Control: no-store` | keep reserving on GET; the tab id rides as a query parameter the script adds to every review link |
| Same person, row already open in their other tab | busy page | "You have this row open in another tab. Continue here?" Continuing moves the reservation to this tab, and the old tab's save is then refused as held (R2) | busy page naming yourself |
| R2 holder-wins, A4, versions | approved | unchanged | unchanged |
| No JavaScript | works | review page shows "Start reviewing" button (plain form POST) | works |

Question D11:
D11 — How should a browser tab reserve a row?
Project/branch/task: mvp-aws-deploy; shared review workspace, reservations.
ELI10: The plan reserves a row the moment the "next row" page loads, and tells tabs apart with an id stored in the browser tab. But a normal link or redirect never sends that id to the server, duplicating a tab copies it, and page loads also happen on reload, Back, or link preview. Reserving with an explicit request from the page itself (carrying a fresh id each load) makes "who holds this row" exact. If you open your own row in a second tab, you're asked whether to continue there.
Stakes if we pick wrong: two tabs look like one holder, so the "holder wins" rule you chose (D4) can't protect a second tab from saving stale values, and reloads or Back quietly grab rows.
Recommendation: A because the reservation becomes a deliberate, protected action with an exact tab identity, which is what D4 depends on.
Completeness: A=10/10, B=6/10
Pros / cons:
A) Apply: reserve by POST from the page (recommended)
  ✅ Exact tab identity on every reservation; reload, Back and previews never grab rows
  ✅ Same-person second tab gets a clear "continue here?" instead of a confusing busy page about yourself
  ❌ One extra request when a row opens, and a plain button fallback for no-JS (human: ~4h / CC: ~20 min)
B) Keep: reserve on GET, id in the URL
  ✅ Smallest change to the approved flow
  ❌ Ids in URLs leak into history and copied links; reload and Back still reserve rows
Net: an explicit claim request buys the exact tab identity your holder-wins rule needs.
Header: D11 Claim
Options:
A) Apply: POST claim
Review page POSTs /review/claim with CSRF and a fresh per-load tab id; GET pages are read-only (no-store); same-person second tab gets "Continue here?" which moves the reservation.
B) Keep: GET with URL id
Reserve on GET as approved; the script appends tab_id to review links; same-person second tab sees the busy page.
C) Investigate first
Prototype both in one browser with duplicate-tab and Back cases for up to 30 minutes [estimated], then ask again; R10 stays pending.
D) Defer this change
Keep GET reservation with the sessionStorage id as approved and record O6 as an unresolved risk.

State: approved
Actual answer: A) Apply: POST claim (D11, 2026-12-03)
Accepted scope: reservations happen only via `POST /review/claim` (CSRF-protected) carrying a tab id generated on each page load; `GET /review/rows/next` and the single-row GET only read and send `Cache-Control: no-store`; a no-JS fallback "Start reviewing" form posts the same claim. When the same user already holds the row in another tab, the page asks "You have this row open in another tab. Continue here?"; continuing moves the lease, and the old tab's save is refused as held (R2). Lease rows key on integer `(run_id, page_id, line_number)`. Tests: reload/Back don't create leases; duplicate tab gets "continue here?"; old tab save refused after takeover.
History: System Design TDD:76-78, 101 (reserve on GET, sessionStorage id); superseded by D11 = A.

### R9: Pre-existing data-safety bugs surfaced by the outside voice (scope split)
Two independent candidates, asked separately (D12.1, D12.2). Neither is in the PRD scope; both get more likely once several people use the tool at once.

#### R9.1: Freeze a batch's page manifest once review starts
Finding: O4, High, confidence 8, codex* 5; lead verified `confirm_page` has no run or review guard and export skips non-census pages.
Current disposition: not in scope.
Comparison grid:

| Candidate | Current | A Include | B Defer | C Cut | D Hold |
|---|---|---|---|---|---|
| Manifest freeze | not in scope | in this build: `confirm_page` refuses changes once the batch has a pinned review run (D10), with "Unlock" admin-only and audited | TODOS.md entry | dropped | stop and discuss |

Question D12.1:
D12.1 — Should page numbers and page types lock once a batch is being reviewed?
Project/branch/task: mvp-aws-deploy; shared review workspace, scope.
ELI10: Before extraction, someone confirms each scan's page number and whether it's a census page or a cover. Today that can still be changed after reviewers have worked the batch. Marking a reviewed page as a "cover" silently drops every person on it from the export, and changing its number relabels them. With several people in a batch, someone fixing a typo could do that without knowing others reviewed it.
Stakes if we pick wrong: a whole page of reviewed census records disappears from or moves within the dataset with no warning.
Recommendation: A because it is a small guard on one route, and the failure is the silent data loss this project is meant to stop.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Include in this build (recommended)
  ✅ One check in confirm_page plus an admin-only, audited unlock; about 30 lines [estimated] (human: ~2h / CC: ~10 min)
  ✅ Closes a silent page-level loss before more reviewers use the tool
  ❌ Slightly widens this build beyond the PRD's listed scope
B) Defer to TODOS.md
  ✅ Keeps this build to the PRD scope exactly
  ❌ The silent page drop stays possible while several people use the tool
Net: a tiny guard now versus a known silent-loss path left open.
Header: D12.1 Manifest
Options:
A) Include
Lock page number and type once the batch has a pinned review run; admin-only audited unlock; test that a locked manifest refuses changes.
B) Defer
Add a TODOS.md entry for the manifest lock; no change in this build.
C) Cut
Drop it; no TODO.
D) Hold
Stop the chain and discuss before deciding.

State: approved
Actual answer: A) Include (D12.1, 2026-12-03)
Accepted scope: `confirm_page` refuses page number/type changes once the batch has a pinned review run (D10); an admin-only "Unlock manifest" action writes `audit_events`; test that a locked manifest refuses changes and an admin unlock is audited.
History: none

#### R9.2: Make export versions safe when two people export at once
Finding: O8, High, confidence 8, codex* 9; lead verified `services.py:338-340`: `version = max+1`, then `target.mkdir(parents=True, exist_ok=False)`.
Current disposition: not in scope (also noted in `docs/AWS_MIGRATION_PLAN.md` §1 "Export versioning … races under concurrent users").
Comparison grid:

| Candidate | Current | A Include | B Defer | C Cut | D Hold |
|---|---|---|---|---|---|
| Export race | not in scope | in this build: unique `(batch_id, version)` reserved in the DB first; files written to a staging dir then renamed; a failed attempt cleans up | TODOS.md entry | dropped | stop and discuss |

Question D12.2:
D12.2 — Should two people be able to export the same batch at the same moment safely?
Project/branch/task: mvp-aws-deploy; shared review workspace, scope.
ELI10: Export numbers each file set v1, v2, v3 by looking at the highest number so far. If two people press Export at the same moment they both pick the same number, and one fails. Worse, if an export crashes halfway, its folder is left behind, and every later export of that batch fails trying to reuse the number.
Stakes if we pick wrong: a batch can get stuck where nobody can export it until someone deletes a folder on the server by hand.
Recommendation: A because the stuck-export case needs server access to fix, and the guard is small.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Include in this build (recommended)
  ✅ Reserve the version in the database first, write to a temp folder, rename at the end; ~40 lines [estimated] (human: ~2h / CC: ~10 min)
  ✅ Removes a stuck state that otherwise needs SSH to the server to clear
  ❌ Slightly widens this build beyond the PRD's listed scope
B) Defer to TODOS.md
  ✅ Keeps this build to the PRD scope exactly
  ❌ Simultaneous or crashed exports can still wedge a batch
Net: a small fix now versus a wedge that needs server access later.
Header: D12.2 Export
Options:
A) Include
Unique batch/version reserved in the DB, staging folder renamed on success, cleanup on failure; test two concurrent exports and a crash mid-write.
B) Defer
Add a TODOS.md entry for export versioning; no change in this build.
C) Cut
Drop it; no TODO.
D) Hold
Stop the chain and discuss before deciding.

State: approved
Actual answer: A) Include (D12.2, 2026-12-03)
Accepted scope: `exports` gets a unique index on `(batch_id, version)`; `create_export` inserts the row first (retrying the next number on conflict), writes files into `v{NNN}.tmp/`, renames to `v{NNN}/` on success, and on failure deletes the temp folder and the row. Tests: two concurrent exports get v1 and v2; a crash mid-write leaves the next export working.
History: none

**R9 assembled set:** R9.1 Include + R9.2 Include. No dependency conflict: R9.1 depends on D10's pin, which is in this build; R9.2 is independent. Capacity: about 70 lines [estimated] added to this build.

**User delegation (2026-12-03, mid-review):** "Please make all other engineering decisions to the best of your ability and what you think and then report back to me for all assumptions and choices you made." From here, the remaining choices (TODOs, Program Design, navigation) are decided by the lead under that authority. Each is marked **[lead-decided]** and listed in the final report.

### TODOS.md decision [lead-decided]
- **Added:** "Move to Postgres: claim with `FOR UPDATE SKIP LOCKED`, adopt Alembic, optional `LISTEN/NOTIFY` wake-up for snapshot polls." Reason: these are the only parts of this design that change on Postgres, and the migration plan will need them.
- **Not added:** "remember skipped rows across sessions". The PRD doesn't ask for it, and Continue covers the resume case.

### Approval readiness
Checked: R1 (D3), R2 (D4), R3 (D5, partly superseded by D9), R4 (D6), R5 (D7), R6 (D8), R7 (D9), R8 (D10), R10 (D11), R9.1 (D12.1), R9.2 (D12.2); carried forward with cited approvals: A1, A2, A3 (amended by O10), A4, A6, C5, P1 (P2/P3 partly superseded by D9), O2, O3, O5, O9, O10, O11, O13, O14, O16; Program Design choices [lead-decided] under the user's delegation.
Approval readiness: PASS

## NOT in scope
- **Postgres / ECS move:** separate migration-plan work; the Postgres-specific parts are in TODOS.md.
- **Release gate and independent QA rule:** blocked on Jaden (plan Q9); `audit_events` and decision history support it later.
- **Restricting batches to specific people:** PRD decision 1 chose an open team.
- **Live co-editing, comments, outside notifications:** PRD scope.
- **Carrying decisions across a run switch:** the switch screen states that they don't carry over (O3); copying decisions between runs needs field matching, which is its own design.
- **Marking the other branch's documents superseded:** `rpi/realtime-review-workspaces` is untouched; this TDD supersedes it in practice.

## What already exists
- `run_events` snapshot SSE (`web.py:442-467`): reused as the pattern for both new streams (D9).
- `ReviewLease` acquire/renew/require/release on `origin/codex/supabase-architecture:src/workbench/leases.py`: logic ported; its cookie-based session id is replaced by the per-load tab id (D11).
- CSRF double-submit on the same branch (`access.py`): token logic ported; enforcement moves from body-parsing middleware to a route dependency.
- SQLAlchemy `version_id_col`: replaces hand-written conditional UPDATEs.
- `main`'s review-source rule (`latest_candidate_run_id_query`): reused for pinning and backfill.
- Session cookie and `session_version` revocation (`auth.py`): reused for stream re-checks.

## Failure modes

| New path | Realistic failure | Test / handling | User sees |
|---|---|---|---|
| `POST /review/claim` | SQLite write lock held by the worker's `persist_extraction` | `busy_timeout` 5 s; O13 test claims during a worker write | short wait; after 5 s an error page with Retry |
| Lease renew | laptop sleeps; lease lapses; Bob claims the row | R2 test; renew returns `Lost` | banner "Your reservation lapsed"; save shows busy screen, values kept |
| `save_row` | concurrent writer between check and flush | `version_id_col` → `StaleDataError` → Conflict; unit test with two sessions | 409 conflict screen |
| `save_row` | lost 303, browser resubmits | `submission_id` replay test (D7) | lands on the next row as if nothing happened |
| `save_row` | batch switched to a newer run mid-edit | O3 test | "Review moved to run N", values kept |
| Snapshot stream | DB query raises (locked, disk) | exception ends the generator; EventSource reconnects in 2 s; test asserts the stream closes cleanly | "Reconnecting…" badge, then fresh snapshot |
| Snapshot stream | user disabled while tab open | A6 test, 60 s re-check | redirected to sign-in |
| Migration | web and worker start together on old DB | `BEGIN IMMEDIATE` + `schema_migrations`; worker waits; twice-run test | nothing; startup takes a moment longer |
| Migration | backfill picks a different run than reviewers used | D10 test: export same rows before and after | nothing |
| Export | two exports at once / crash mid-write | D12.2 tests | both succeed as v1, v2; a crash leaves no stuck folder |
| Manifest | page relabelled after review | D12.1 test | "Locked: review has started"; admin unlock is audited |
| Admin | last admin disables self via CLI | O9 test | CLI error "At least one active admin is required" |

Critical gaps (no test, no handling, silent): **0**.

## Worktree parallelization strategy

| Step | Modules touched | Depends on |
|---|---|---|
| 0. Commit pending work; branch; merge `main`; tests green | repo, `tests/` | — |
| 1. Schema + migrations + engine hooks | `src/workbench/db.py`, `migrations.py` | 0 |
| 2. `workspace.py` (claim, save, snapshots) + queue/export changes | `src/workbench/workspace.py`, `services.py` | 1 |
| 3. Accounts, admin, CSRF | `src/workbench/accounts.py`, `admin.py`, `csrf.py`, `users.py`, `auth.py` | 1 |
| 4. Routes, templates, JS | `src/workbench/web.py`, `templates/`, `static/` | 2, 3 |
| 5. Golden + two-client tests | `tests/` | 4 |

**Parallel lanes:** Lane A: 1 → 2 → 4 → 5 (shared `db.py`, `web.py`). Lane B: 3 (independent modules after step 1).
**Execution order:** Do step 0, then step 1. Launch A(2) and B(3) together; merge both; then do 4 and 5.
**Conflict flags:** both lanes touch `web.py` only in step 4, which is sequential. `db.py` is finished in step 1 before the lanes split.

## Implementation Tasks
Synthesized from this review's findings. Each task derives from a specific finding above. Run with Claude Code or Codex; checkbox as you ship. Effort assumes human ÷ CC ≈ 30x for features, 50x for tests.

- [ ] **T1 (P1, human: ~1h / CC: ~5min)** — repo — Commit pending work, branch, merge `origin/main`, run tests green
  - Surfaced by: Scope Challenge S1 (D3), outside voice O16
  - Files: `src/workbench/{auth,services,web}.py`, `templates/review.html`, `tests/test_auth.py`, `tests/test_export_safety.py`, `.gitignore`, `infra/mvp/user_data.sh.tftpl`
  - Verify: `.venv/Scripts/python -m pytest -q`
- [ ] **T2 (P1, human: ~1d / CC: ~30min)** — db — Migrations, new columns/tables, `version_id_col`, `BEGIN IMMEDIATE` hook, `busy_timeout`, backfills
  - Surfaced by: A2, O2, O13, D10 backfill, D5 `audit_events`, D7 `submission_id`, D12.2 unique export index
  - Files: `src/workbench/db.py`, `src/workbench/migrations.py`, `src/workbench/worker.py`, `tests/test_migrations.py`
  - Verify: upgrade a copy of a pre-feature DB twice; canonical values unchanged
- [ ] **T3 (P1, human: ~2d / CC: ~45min)** — workspace — Claims, leases, versioned `save_row`, reopen, membership, pinning, snapshots
  - Surfaced by: A1, A3/O10, A4, C5, O3, O5, O11, O14, D4, D7, D9, D10, D11
  - Files: `src/workbench/workspace.py`, `src/workbench/services.py`, `tests/test_workspace.py`
  - Verify: `pytest tests/test_workspace.py`
- [ ] **T4 (P1, human: ~1d / CC: ~30min)** — accounts — Accounts service, `/admin/users`, forced password change, CSRF dependency, audit
  - Surfaced by: O9, D5, PRD decision 6, CSRF note
  - Files: `src/workbench/{accounts,admin,csrf,users,auth}.py`, `templates/admin_users.html`
  - Verify: admin 403, last-admin guard (CLI and web), CSRF 403 tests
- [ ] **T5 (P1, human: ~2d / CC: ~45min)** — web — Routes, streams, templates, `workspace.js`; remove the per-field flow
  - Surfaced by: D6, D9, D11, A6, P1, P2, O14, D12.1
  - Files: `src/workbench/web.py`, `templates/{dashboard,batch,review_row,review_busy,review_conflict}.html`, `static/workspace.js`
  - Verify: two-browser manual check plus `tests/test_workspace_web.py`
- [ ] **T6 (P1, human: ~3h / CC: ~15min)** — exports — Version-safe export and manifest lock
  - Surfaced by: D12.1, D12.2
  - Files: `src/workbench/services.py`, `src/workbench/web.py`, tests
  - Verify: concurrent-export and crash tests; locked-manifest test
- [ ] **T7 (P1, human: ~4h / CC: ~20min)** — tests — Golden two-reviewer export test and regression updates
  - Surfaced by: D8
  - Files: `tests/test_workspace_golden.py`, `tests/fixtures/workspace_golden.csv`, `tests/test_workbench.py`, `tests/test_auth.py`
  - Verify: `pytest -q` green; golden CSV matches

## Unresolved decisions
None. Every choice was answered by you (D1–D12.2) or decided by the lead under your delegation (TODOs, Program Design), which the final report lists.

## Completion summary
- Step 0: Scope Challenge — scope accepted as-is
- Reality rows: 7/7 applicable rows emitted (`PLAN_REALITY: phase=eng rows=7/7 missing=none unverified=1 verdict=complete`), 1 unverified premise
- Architecture Review: 7 issues found
- Code Quality Review: 5 issues found
- Test Review: diagram produced, 32 gaps identified
- Performance Review: 3 issues found
- NOT in scope: written
- What already exists: written
- TODOS.md updates: 1 item added (lead-decided under delegation)
- Failure modes: 0 critical gaps flagged
- Unresolved decisions: 0 in this review
- Outside voice: codex `gpt-6.2-astra` ran but failed output validation (missing markers) → unavailable; native Claude Plan fallback completed (12 findings); 17 combined outside findings verified, all dispositioned
- Parallelization: 2 lanes, 1 parallel / 2 sequential steps
- Lake Score: 9/9 = answers picking a 10/10 option / answers scored for Completeness (D3, D4, D5, D6, D7, D8, D9, D10, D11)

## Suppressed findings
- (confidence 4/10) CloudFront HTTP/2 to viewers is assumed from the provider default; not checked live. Matters only for local HTTP/1.1 tab limits.

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 0 | not run | none |
| Outside Review | codex (plan-review) → native Claude Plan fallback | Independent 2nd opinion | 1 | unavailable (codex failed marker validation); native fallback completed | 12 native + 13 unvalidated codex, all verified by lead |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 1 | ISSUES OPEN (all resolved into the plan) | 47 issues, 0 critical gaps |
| Design Review | `/plan-design-review` | UI/UX gaps | 0 | not run | none |
| DX Review | `/plan-devex-review` | Developer experience gaps | 0 | not run | none |

**OUTSIDE COVERAGE:** codex `gpt-6.2-astra`, plan-review phase, ran to completion but failed output validation (`missing_markers`) → unavailable, no coverage credit. Native Claude `Plan` fallback, plan-review phase, completed in 82 s with 12 findings.

**CROSS-MODEL:** native fallback and the unvalidated Codex output independently found run pinning for failed/partial/existing batches (O1), tab identity and GET side effects (O6), and stale presence from silent lease expiry (O12). Codex alone found the export race, manifest mutability and account bypass; native alone proposed replacing the event log (accepted, D9).

**VERDICT:** NOT CLEARED: eng review required. Every finding is resolved into the plan (11 user answers + 16 carried-forward fixes), but status stays `issues_open` because issues were found; implementation can proceed from this plan.

NO UNRESOLVED DECISIONS
