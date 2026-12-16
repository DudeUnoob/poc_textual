---
date: 2026-12-03T00:00:00-06:00
repos:
  - identifier: "poc_textual"
    sha: 2d1703578d0aa563534df852d0e75345cd3a88f4
topic: "Realtime review workspaces: how the workbench handles several reviewers today"
type: research
tags: [research, workbench, concurrency, realtime, auth, aws]
status: complete
flow: prd
---

# Research: How the Workbench Handles Several Reviewers Today

## Research Question

From `02-research-questions-realtime-review-workspaces.md`:

1. How do review writes work, and what happens when two reviewers save the same row?
2. How does the queue choose the next row for each reviewer?
3. How do the existing live updates (`/runs/{id}/events`) work?
4. How does sign-in identify a user, and are there roles?
5. What does `infra/mvp` run, and how much of `docs/AWS_MIGRATION_PLAN.md` is built?
6. What did the lease and access work on `origin/codex/supabase-architecture` do?
7. Which parts of the system depend on review decisions, and how?
8. How is the review UI built, and what are its design tokens?
9. What do FastAPI, Postgres, the AWS load balancer and CRDT libraries offer for live updates between users?

## Research Methodology

Facts come from the live code at `2d17035` plus the uncommitted changes on `mvp-aws-deploy`, the Supabase branch read with `git show`, and two checks that were actually run:

| Check | Command | Result |
|---|---|---|
| Existing tests | `.venv/Scripts/python -m pytest -q tests/test_workbench.py tests/test_auth.py tests/test_export_safety.py` | `34 passed` |
| Two reviewers save one row | `.venv/Scripts/python -I .agents/artifacts/realtime-review-workspaces/probe/race_probe.py` | both served the same row; both saves succeeded; the later value won without any warning (output in §2) |

Q9 comes from official documentation, gathered by a web-research agent; links are listed in §9. Where those sources were silent, §9 says so.

## Summary

The workbench is built for one reviewer at a time. Every signed-in reviewer who opens the queue gets **the same row**, because `queue_query` uses a fixed sort order and nothing reserves a row. If two reviewers save that row, **both saves succeed** and the export uses whichever decision has the later timestamp. Nobody is warned. Decisions are append-only and carry the signed-in email, so the audit trail keeps both, but nothing detects the conflict.

The only live channel is a Server-Sent Events stream for **extraction progress**. Each open stream polls the database once a second and sends a snapshot when something changes. Review screens are server-rendered forms that redirect after each POST. No review event is pushed to anyone else.

Production runs on **one** `t3.small` EC2 host: a single uvicorn process and a single worker share one SQLite file, with CloudFront in front (60 s origin read timeout) and no load balancer. Sign-in uses email and password with an HMAC-signed cookie. There is one flat user type with no roles. The migration plan's controls for several reviewers (Postgres, row leases, `candidate.version` 409s, CSRF, `audit_events`, release gate) are **designed but not built**. A working lease implementation already exists on the abandoned Supabase branch.

On the platform side, any live push between users needs a shared backend as soon as there is more than one app process. FastAPI's in-memory approach is single-process, and `encode/broadcaster` is archived. Postgres `LISTEN/NOTIFY` delivers on commit but stores nothing, so clients must reload state after reconnecting. The ALB supports WebSockets, but its docs don't say how Cognito auth applies to them.

## Detailed Findings

### 1. Every reviewer is served the same next row, because nothing reserves work

`/review/rows/next` (`web.py:506-545`) takes the first result of `queue_query` (`services.py:184-209`). The query has a fixed order and no filter for who is working on what:

```text
queue_query(batch_id, exclude_candidate_id?, exclude_row?)
  WHERE page.batch_id = batch_id
    AND candidate.run_id = MAX(run_id with candidates in batch)   # latest run only
    AND candidate.status IN {review_required, sample_review, deferred}
  ORDER BY deferred-last, priority, page_number, line_number, field_name
```

- **Priority** comes from `priority_for` (`services.py:107-117`): 0 for empty or illegible, 1 for Race/Gender, 2 for validation warnings, 3 for model conflict, 4 otherwise.
- **Skip** applies to one request only. `skip_page_id`/`skip_line` (or `skip=candidate_id` on the per-field screen) is a query parameter, not stored state. The next normal request returns the same top row again.
- **Defer** is stored. `status="deferred"` sorts after everything else, for all reviewers.

The probe confirmed that two sessions opening the queue at the same moment get the same candidate (`same row served to both: True`).

#### Testing Patterns

`tests/test_workbench.py` covers queue rules with one session: `test_review_queue_uses_only_latest_run_with_candidates` (:63), `test_review_row_count_groups_multiple_fields_for_one_person` (:87) and `test_review_queue_advances_past_skipped_and_deferred_fields` (:136). Tests build an in-memory SQLite workbench through the `_workbench(tmp_path, monkeypatch)` helper (:9). No test uses two sessions.

### 2. Two saves of the same row both succeed, and the later one silently wins

```mermaid
sequenceDiagram
    participant A as Reviewer A
    participant B as Reviewer B
    participant W as web.py
    participant DB as SQLite
    A->>W: GET /review/rows/next
    B->>W: GET /review/rows/next
    W-->>A: line 1 (Lewis)
    W-->>B: line 1 (Lewis)
    A->>W: POST row: "Louis"
    W->>DB: status still queued ✓ → insert decision, status=corrected
    B->>W: POST row: "Lewes"
    W->>DB: status check ran before A's commit ✓ → insert decision
    Note over DB: two decisions; export uses "Lewes"
```

Probe output, verbatim:

```text
same row served to both: True
second commit: succeeded
decisions: [('alice@utexas.edu', 'Louis'), ('bob@utexas.edu', 'Lewes')] canonical: Lewes
```

How the write path works:

| Step | Code | Guard |
|---|---|---|
| Row save | `decide_row` (`web.py:548-591`) | Loads the posted `candidate_id`s **where status is still a queue status**. A second save that arrives *after* the first commit gets `400 "One or more row fields are no longer reviewable"` and loses the reviewer's typed values. A save that arrives *before* it passes. |
| Field save | `decide` (`web.py:594-608`) | **No status check.** Anyone can post a new decision on an already-final candidate. |
| Record | `apply_decision` (`services.py:276-293`) | Appends a `ReviewDecision` and sets `candidate.status = action`. No version, revision or expected-value check. |
| Final value | `canonical_value` (`services.py:296-302`) | The latest decision by `created_at`, if its action is final (`confirmed`, `corrected`, `unreadable`). |

Edge cases this creates:

- A `deferred` decision made after a `confirmed` one makes `canonical_value` return `None`, because the newest decision is not final and the status is no longer `auto_accepted`.
- `created_at` uses `datetime.utcnow` in the app process, not database time. With more than one app host, clock skew would decide which decision counts.
- `decide_row` writes one optional `rationale` to every field in the row.

#### Testing Patterns

`test_review_decision_is_append_only` (`tests/test_workbench.py:42`) checks that decisions append. `test_decisions_are_attributed_to_the_signed_in_user` (`tests/test_auth.py:47`) checks that `reviewer` comes from the session, not the form. No test covers concurrent or stale saves.

### 3. The only live channel is a per-connection, one-second database poll for extraction progress

```text
GET /runs/{run_id}/events          (web.py:442-467)
  loop until client disconnects or run is terminal:
    open SessionLocal → run_snapshot(run)       # 5 COUNT queries (progress.py:35-108)
    if snapshot changed → yield SSE (id = per-connection counter, retry=2000)
    elif 15 s quiet   → yield ": keepalive"     # for CloudFront's 60 s read timeout
    sleep 1 s
```

- **Where events come from:** the worker writes progress into `ExtractionRun.config["progress"]` (JSON, last 20 events) through `update_progress` (`progress.py:21-32`). The stream reads that row back. Nothing is shared in memory, so the stream works with any number of app processes. Each open tab costs about five queries a second.
- **Reconnect:** the event `id` restarts at 1 on every connection, and `Last-Event-ID` is ignored. A reconnecting browser still recovers because every message is a full snapshot.
- **Client:** `static/progress.js` fetches `/runs/{id}/status` once, then opens `EventSource` and re-renders the run card on each message. Only `batch.html` run cards use it.
- **Review screens have no live channel.** `review.html` and `review_row.html` are full-page forms. `review.js` (33 lines) only handles focus and keyboard shortcuts. Queue counts are correct when the page renders and go stale afterwards.

#### Testing Patterns

`test_run_snapshot_exposes_queue_and_live_progress` (`tests/test_workbench.py:156`) tests the snapshot function. No test covers the SSE endpoint itself.

### 4. Identity is one flat user type: signed email cookies, with no roles

| Piece | Behaviour | Code |
|---|---|---|
| Accounts | Created only from the CLI: `python -m workbench.users add/reset/disable/list`; temporary password printed | `users.py` |
| Password | scrypt (n=2¹⁴), minimum 12 characters | `auth.py:44-63` |
| Session | Cookie `census_session` = `user_id.session_version.expiry.hmac`, 12 h, `HttpOnly`, `SameSite=Strict`, `Secure` when configured | `auth.py:70-89`, `web.py:80-82` |
| Revocation | A password change or disable bumps `User.session_version` | `web.py:133`, `users.py` |
| Gate | `require_sign_in` middleware: every path except `/login`, `/healthz`, `/static/` | `web.py:62-77` |
| Throttle | 5 failures per email per 15 min, **held in process memory** | `auth.py:35-37, 92-97` |
| Secret | `WORKBENCH_SECRET_KEY`, or a random key per process if unset | `auth.py:32` |
| Attribution | `ReviewDecision.reviewer = request.state.user.email` (a string, not a foreign key) | `web.py:551, 596` |

There is no role, team, batch assignment or admin flag. Every signed-in user can create batches, start runs, review, export and download. There is no CSRF token; `SameSite=Strict` is the only defense. The uncommitted changes harden `safe_next` against control-character redirects (`auth.py:114-126`, tests at `tests/test_auth.py:171`) and make exports formula-safe (`services.py:305-333`, `tests/test_export_safety.py:29`). They do not touch concurrency or roles.

#### Testing Patterns

`tests/test_auth.py` has 12 tests built on a FastAPI `TestClient` fixture: redirects, cookie flags, forged or expired tokens, throttling, session revocation and safe redirects.

### 5. Production is one host with one web process sharing a SQLite file; the plan's controls for several reviewers are not built

```mermaid
flowchart LR
    U[Reviewers' browsers] -->|HTTPS| CF[CloudFront<br/>cache off · origin_read_timeout 60s]
    CF -->|HTTP :80| EC2
    subgraph EC2[EC2 t3.small · docker compose]
        WEB[web: uvicorn, 1 process]
        WK[worker: python -m workbench.worker]
        DB[(SQLite WAL<br/>data/workbench on EBS)]
        FS[(scans, runs, exports<br/>on the same volume)]
        WEB --- DB
        WK --- DB
        WEB --- FS
        WK --- FS
    end
    EC2 -. secrets .-> SSM[SSM Parameter Store]
    EC2 -. daily .-> DLM[EBS snapshots]
```

Sources: `docker-compose.yml`, `docker-compose.aws.yml`, `infra/mvp/main.tf:91-200`, `infra/mvp/user_data.sh.tftpl`, `infra/mvp/variables.tf:6-8`.

Because there is one process, in-memory state happens to be consistent today: the login throttle, and any future in-process pub/sub. With a second process, both would split.

The plan compared with what is built:

| `docs/AWS_MIGRATION_PLAN.md` item | Status on `mvp-aws-deploy` |
|---|---|
| ECS Fargate + ALB (idle 120 s) + `authenticate-cognito` | Not built. EC2 + CloudFront + app-level passwords instead |
| RDS Postgres, migrations | Not built. SQLite, `create_all` at startup (`db.py:151`) |
| Worker claim with `FOR UPDATE SKIP LOCKED`, lease, fence | Not built. SELECT then UPDATE (`worker.py:40-46`); one worker |
| Pin review run (`batches.review_run_id`) | Not built. The queue and export use `MAX(run_id)` (`services.py:176-181, 341`) |
| `candidate.version` + 409 on stale save | Not built |
| Row leases + lease-aware queue (D8, D9) | Not built (exists on the Supabase branch, §6) |
| CSRF (D7) | Not built |
| `audit_events` (INSERT-only) | Not built. `review_decisions` is append-only by convention only |
| Release gate + independent 10% QA (D10, Q9 open with Jaden) | Not built. `qc_sampled` is the only QA trace |
| Member/admin roles (R-ROLES) | Not built |

#### Testing Patterns

None for the infrastructure. `infra/mvp/README.md` documents manual deploy steps (`deploy.sh`).

### 6. The Supabase branch already has a working row-lease design with a revision check

`origin/codex/supabase-architecture` (last commit `ce72731`, 2026-09-09; the plan calls it abandoned) has three relevant pieces:

**`src/workbench/leases.py`: `ReviewLease` (SQLAlchemy, vendor-neutral)**

```text
review_leases(row_key PK, uid, session_id, token, revision, expires_at)   LEASE_SECONDS = 120

acquire_lease(key, uid, session_id)   # on GET; 409 if another uid/session holds an unexpired lease
renew_lease(key, uid, session_id, token)                    # POST /review/leases/{run}/{page}/{line}/renew
require_lease(key, uid, session_id, token, expected_revision) # on POST; 409 if replaced, expired or revision moved
release_lease(lease)                  # revision += 1, expire now
review_session_id(request)            # per-tab id from a `review_session` cookie
```

The `web.py` on that branch takes the lease in `review_row_next` (lines ~502-527) and requires it in `decide_row` (~551-595). If the lease is taken, the reviewer sees `review_busy.html`: *"This row is open in another browser… retry after the two-minute reservation expires."*

**`src/workbench/access.py`**: a principal per request, a double-submit CSRF token on every mutating route (header `X-CSRF-Token` or form `csrf_token`), and a local mode that falls back to a `LocalPrincipal(role="admin")`.

**`cloud/repository.py` / `cloud/portal.py`**: roles `member` and `admin` only (`repository.py:505`), per-member **batch assignments** (`portal.py:30-43`), and a protection against removing the last admin. `save_row` takes an `operation_id` for idempotency and an expected revision (`tests/test_cloud_repository.py:177-232`).

The branch's queue did **not** filter out leased rows. The 2026-11-28 eng review (R3) found that gap and accepted a lease-aware `queue_query` as the fix.

#### Testing Patterns

`tests/test_cloud_repository.py` on the branch covers acquire, renew, expiry, takeover, stale-revision rejection and idempotent replay, using in-memory `MemoryStore` and `Clock` fixtures.

### 7. Exports, QC and calibration read decisions differently; only exports depend on decision order

| Consumer | What it reads | Depends on order? |
|---|---|---|
| `create_export` (`services.py:336-379`) | Candidates of `MAX(run_id)`; `canonical_value` = latest final decision; counts `unresolved_fields`; writes **every** decision into `audit.json` | **Yes.** The latest `created_at` wins |
| Export versioning (`services.py:338-340`) | `max(version)+1`, then `mkdir(exist_ok=False)` | Two exports at the same moment: the second fails with `FileExistsError` (also noted in the plan) |
| QC sample | `deterministic_sample(page_id, line, field)`: a hash below `SAMPLE_RATE` (0.10) marks `sample_review` at persist time (`services.py:129-168`) | No. Chosen before review; nothing records *who* checked a sample |
| Calibration (`calibrate.py:20-52`) | Compares extraction JSON with **ground-truth XLSX** through a CLI | No. It never reads review decisions |
| Dashboard and queue counts (`web.py:189-212`) | `review_row_count`, `review_queue_count` when the page renders | No. Stale until reload |

Because the run is not pinned, a new extraction run started during review moves the queue and exports to a run whose candidates have no decisions. The plan lists this as a live bug (§5 step 0).

#### Testing Patterns

`tests/test_export_safety.py:29` (formula escaping). No test covers export contents across several decisions.

### 8. The review UI is server-rendered Jinja with a small set of design tokens

```text
base.html                       header bar (#12343b), user email, sign-out
├── review_row.html             "Review this person once."   ← main reviewer flow
│   ├── .row-review-sticky      sticky: dark evidence panel (#17222b) + row crop (min 1000px) + toolbar
│   │   └── .row-review-toolbar rationale input · "Save row & next" (Ctrl/⌘+Enter)
│   ├── .review-field-grid      3 columns of .review-field-card
│   │   └── card                field label · confidence pill · value input · resolution <select>
│   │                           left border by priority: 0–1 red #dc2626, 2–3 amber #d97706, else #cbd5e1
│   └── details.line-context    "All AI readings for this row"
└── review.html                 per-field flow: focused crop, row crop, full page; C / ↵ / U / D shortcuts
static/review.js                focus first input, Enter → next input, shortcuts
```

| Token | Value |
|---|---|
| `--ink` / `--muted` | `#1e293b` / `#64748b` |
| `--paper` / `--line` | `#f8fafc` / `#d8dee8` |
| `--accent` / `--accent-dark` | `#0f766e` / `#115e59` (teal) |
| `--warn` / `--danger` | `#b45309` / `#b91c1c` |
| Header / evidence panel | `#12343b` / `#17222b` |
| Status tints | green `#d1fae5`/`#047857`, amber `#fef3c7`/`#92400e`, red `#fee2e2`/`#991b1b` |
| Type | `15px/1.45 Inter, ui-sans-serif, system-ui`; h1 32px, h2 18px |
| Shape | cards: white, 1px `--line`, radius 12px, shadow `0 1px 2px #0f172a08`; field cards radius 10px; pills radius 999px |
| Layout | `main` max-width 1120px; 58px header |

`app.css` is a single minified line. `progress.css` styles run cards; `review-row.css` styles the row flow.

### 9. Every multi-process live channel needs a shared backend; Postgres can serve as that backend, with limits

Sources were fetched in December 2026. This section describes capabilities only.

| Option | What it gives | Limits that matter here |
|---|---|---|
| **FastAPI WebSockets** ([docs](https://fastapi.tiangolo.com/advanced/websockets/)) | `@app.websocket`; `Cookie`/`Depends` work on the handshake, so `census_session` can authenticate; reject with `WebSocketException(1008)` | The docs' in-memory `ConnectionManager` "only works … with a single process". More than one process needs an external pub/sub |
| **`encode/broadcaster`** ([repo](https://github.com/encode/broadcaster)) | Pub/sub over Redis, Postgres, Kafka or memory | **Archived 2025-08-19**, alpha, pinned to 0.3.0 |
| **SSE** (the app uses `fastapi.sse`; `sse-starlette` 3.7.1 is the common alternative) | One-way server→browser, automatic browser reconnect with `Last-Event-ID`, 15 s pings in `sse-starlette` | HTTP/1.1 allows about **6 connections per browser per domain**, shared across tabs ([MDN](https://developer.mozilla.org/en-US/docs/Web/API/EventSource)); HTTP/2 allows about 100. Resume from `Last-Event-ID` is left to the app |
| **Postgres `LISTEN/NOTIFY`** ([docs](https://www.postgresql.org/docs/current/sql-notify.html)) | Sent **on commit**, in commit order, to every listening session; psycopg 3 `conn.notifies()`, asyncpg `add_listener` | Payload under 8000 bytes (send keys, not data); **not stored**, so a disconnected listener misses events; PgBouncer transaction mode does not support `LISTEN`; RDS Proxy **pins** a listening connection |
| **`FOR UPDATE SKIP LOCKED`** ([docs](https://www.postgresql.org/docs/current/sql-select.html)) | Several consumers each claim different queue rows without blocking | Intentionally "inconsistent view"; meant for queue-like tables |
| **AWS ALB** ([listeners](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-listeners.html), [attributes](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-load-balancer-attributes.html)) | Native WebSockets; a WebSocket stays on the target that answered 101 | Idle timeout 60 s by default (1–4000 s); **HTTP/2 PING does not reset it**, so the app must send data; `authenticate-cognito` docs **say nothing about WebSocket upgrades** (untested) |
| **API Gateway WebSocket** ([quotas](https://docs.aws.amazon.com/general/latest/gr/apigateway.html)) | Managed connections | 2 h maximum connection, 10 min idle, both fixed |
| **AppSync Events** ([pricing](https://aws.amazon.com/appsync/pricing/)) | Serverless WebSocket pub/sub, Cognito/OIDC/Lambda auth | No minimum; $1 per million operations + $0.08 per million connection-minutes |
| **ElastiCache Valkey Serverless** | Redis-style pub/sub | Minimum 100 MB metered, about $6/month before ECPUs |
| **Yjs / `pycrdt-websocket`** ([awareness](https://docs.yjs.dev/api/about-awareness), [PyPI](https://pypi.org/project/pycrdt-websocket/)) | Merges concurrent edits to the same document; "awareness" protocol for presence (offline after 30 s silence) | `pycrdt-websocket` 0.16.9 is **Beta**; mostly useful for free text that two people type at once, not single-value form fields |

How this applies today: production has **one** uvicorn process, so an in-process broadcast would work there now and would break as soon as the plan's ECS service runs a second task. CloudFront sits in front with a 60 s origin read timeout, and the existing SSE keepalive (15 s) already accounts for it. The agent's sources did not cover CloudFront's WebSocket support; verify it before relying on it.

### 10. Batches have no owner; the dashboard shows every batch to everyone

`Batch` (`db.py:16-29`) has no `created_by`, assignee or last-touched field, and no table links users to batches. `GET /` (`web.py:189-212`) loads **all** batches ordered by `created_at desc`. It shows them under the heading "Your batches" (`templates/dashboard.html`), with a computed `next_step` ("Review N flagged rows", "Resume the paused extraction", …). The only per-user trace is `ReviewDecision.reviewer` (an email string), so "batches I worked on" could be derived from decisions today. "Batches I uploaded" cannot, because `POST /batches` (`web.py:215-241`) does not record who uploaded.

`/batches/{id}` keeps a batch's state between visits (pages, runs, queue counts), so returning to a batch already resumes it. What's missing is any filter by person.

## Code References

Covers the key files exhaustively for review, identity and live updates; infrastructure files only where they affect several reviewers.

- **Review write path:** `src/workbench/web.py:487-608`, `src/workbench/services.py:184-302`
- **Data model:** `src/workbench/db.py:62-97` (`FieldCandidate`, `ReviewDecision`), `:115-124` (`User`)
- **Live progress:** `src/workbench/web.py:433-467`, `src/workbench/progress.py`, `src/workbench/static/progress.js`, `src/workbench/worker.py`
- **Identity:** `src/workbench/auth.py`, `src/workbench/users.py`, `src/workbench/web.py:62-138`
- **Exports and QC:** `src/workbench/services.py:107-168, 305-379`, `src/workbench/calibrate.py`
- **UI:** `src/workbench/templates/{base,review,review_row}.html`, `src/workbench/static/{app.css,review-row.css,review.js}`
- **Runtime:** `docker-compose.yml`, `docker-compose.aws.yml`, `infra/mvp/main.tf`, `infra/mvp/user_data.sh.tftpl`
- **Plan:** `docs/AWS_MIGRATION_PLAN.md` §1-3, §5, eng review ledger R1-R4
- **Prior art:** `origin/codex/supabase-architecture:src/workbench/{leases.py,access.py,templates/review_busy.html,cloud/repository.py,cloud/portal.py}`
- **Tests:** `tests/test_workbench.py`, `tests/test_auth.py`, `tests/test_export_safety.py`
- **Probe:** `.agents/artifacts/realtime-review-workspaces/probe/race_probe.py`

## Architecture Documentation

- **Request/response with redirect-after-POST.** Each review action is a form POST that commits and redirects to `/…/next`. Server state is the only state; the browser holds nothing between pages.
- **The database is the message bus.** The worker and web share state only through database rows (`ExtractionRun.status`, `config.progress`, `FieldCandidate`). Cancel, resume and progress all work by one side writing a row and the other polling it.
- **Append-only decisions, mutable status.** `ReviewDecision` keeps history; `FieldCandidate.status` holds the current state; `canonical_value` derives the final value at export time.
- **Latest run wins.** Queue, counts and export all pick `MAX(run_id)` for the batch, not a pinned run.
- **One-process assumptions.** The login throttle, the random secret fallback and the absence of cross-process coordination are safe only because production runs one uvicorn process.

## Open Questions

1. **ALB auth on WebSockets and CloudFront WebSocket passthrough** are not documented in the sources found. Both need a direct test before the TDD depends on them.
2. ~~Are analysts and reviewers separate roles?~~ **Answered 2026-12-03:** no, the terms mean the same thing. Several people upload and work on different batches at the same time, and each needs to find their own batches again (see §10).
3. **Q9 in the plan** (release rules, what counts as independent QA) is still open with Jaden.
