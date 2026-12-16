---
type: design-prd
repos:
  - identifier: poc_textual
    sha: 2d1703578d0aa563534df852d0e75345cd3a88f4
status: approved
approved: 2026-12-03
problem: settled
success: settled
decisions: [1-visibility, 2-overlap, 3-dashboard, 4-liveness, 5-reopen, 6-roles]
---

# PRD: Shared Workspace for Census Reviewers

## Problem to Solve

The workbench is built for one person at a time, but several reviewers now use it at once, each uploading and working through their own batches of census scans. Three things go wrong:

1. **Reviewers collide without knowing it.** Everyone who opens a batch's review queue gets the same row. If two people save it, both saves succeed and the later one silently replaces the earlier one in the export, so a careful correction to a name or race can vanish.
2. **Nobody can tell their own work from anyone else's.** The dashboard labelled "Your batches" lists every batch from every person, and the app does not record who uploaded a batch. Picking up yesterday's work means scanning a shared list.
3. **The screen doesn't show what others are doing.** Queue counts and row states are fixed when the page loads. A reviewer can't see that someone else is in the same batch, on the same row, or has just finished the rows they were about to open.

For research data used in demographic analysis, a lost correction is worse than slow work: it goes into the cleaned dataset with no sign that anything is wrong.

**How batches are worked (settled 2026-12-03):** usually one person, the uploader, reviews their own batch. Others join now and then to help, run QA or cover for someone. So the main daily need is finding and resuming *my* work. Overlap is uncommon, but when it happens it must never lose data.

Source facts: `03-research-realtime-review-workspaces.md` §1, §2, §3, §10.

## Success

| | Measure | How we check |
|---|---|---|
| **Primary** | **No silent overwrites.** When two people touch the same field, the second is told before saving, or is blocked. | Audit query: final decisions that replaced another reviewer's value without the second reviewer having seen it. Target **0**. A two-browser test in CI runs on every deploy. |
| **Secondary** | **Back to my work in one click.** After signing in, a reviewer reaches their next unreviewed row from the dashboard in one click. | Check with 2–3 reviewers (e.g. Jaden, Asher) after the first week. |

Not tracked: review speed and adoption counts. The team is too small for them to mean much, and speed is not the problem.

## Proposed Solution

One shared workspace where every reviewer can open every batch, but each person sees **their own work first** and resumes it in one click. Opening a row **reserves** it, so helpers in the same batch are handed different rows. Saving checks that the row hasn't changed, so no correction is ever overwritten silently. Screens show **who is working where** and update live, without anyone seeing anyone else's typing. Finished rows can be reopened by anyone, with full history. A small **admin** role manages accounts in the app and will own batch release.

```mermaid
flowchart LR
    S[Sign in] --> D[Dashboard<br/>Continue · My batches · All batches]
    D -->|Continue| R[Review row<br/>reserved for me]
    D -->|Open batch| B[Batch page<br/>progress · who's here]
    B --> R
    R -->|Save & next| R
    R -.->|row changed meanwhile| C[Side-by-side choice<br/>mine vs theirs]
    C --> R
    B -->|finished row| O[Reopen with history]
    O --> R
    D -.->|admins| A[Accounts · release]
```

## Solution Details

### Every reviewer can open every batch; the dashboard shows mine first

Analyst and reviewer are the same role. Any signed-in reviewer can see and open any batch, with no sharing step, so helping, QA and covering need no permission.

The dashboard opens on **My batches**: batches I uploaded or reviewed in. An **All batches** tab sits next to it. The app records who uploaded each batch.

### Opening a row reserves it; a changed row is never overwritten silently

```mermaid
sequenceDiagram
    participant A as Alice
    participant App
    participant B as Bob
    A->>App: open next row in batch 11-2A
    App-->>A: line 7 (reserved for Alice)
    B->>App: open next row in batch 11-2A
    App-->>B: line 8 (line 7 is reserved, so skipped)
    Note over A,App: Alice's reservation renews while she works,<br/>expires ~2 min after she goes idle
    B->>App: open line 7 from a link
    App-->>B: "alice@utexas.edu is reviewing this row" → view read-only / next row
    A->>App: save line 7
    App-->>A: saved
```

- **Reservations.** Opening a row reserves it for that browser tab. Other reviewers' queues skip reserved rows, so two people in one batch naturally get different rows.
- **Busy rows.** Opening a reserved row directly shows who has it, with **View read-only** and **Go to next row**.
- **Stale saves.** If a row changed after I opened it (for example, my reservation expired and someone else saved), saving does not go through. I see **my value and theirs side by side, with who saved theirs and when**, and choose which to keep. My typed values are never lost.

### The dashboard puts "Continue" first, then my batches as cards

Mockup: [mockup-my-batches.html](mockup-my-batches.html) (option A).

```text
Dashboard
├── Continue card            → the exact row I stopped at: "Bastrop ED 11-2A · page 6, line 14 · 41 rows left"
│                              shows who else is in that batch now
└── Tabs: My batches (default) | All batches
    └── Batch card
        ├── name · status pill (Extracting / In review / Reviewed)
        ├── "Uploaded by you" or "Uploaded by Asher · you reviewed 38 rows"
        ├── progress bar · rows done / left · deferred
        ├── who is in the batch now
        └── next-step button: Continue → / Watch → / Open →
```

- "My batches" means batches I uploaded or reviewed in.
- **Continue** goes to my last unfinished row in that batch. If someone else has reserved it, I get the next free row instead.
- An extracting batch shows page progress, and its review opens when extraction finishes.

### Screens show who is working and what changed, without reloading

| Screen | Updates live |
|---|---|
| Dashboard | Rows done and left, status, who is in each batch, extraction progress |
| Batch page | The same, plus the reviewer list and the queue count |
| Review row | "Rows left" count; a small banner when someone else saves or reserves a row nearby; a warning if *my* reservation is about to lapse or is lost |

Reviewers never see each other's typing. When the connection drops, the page shows "Reconnecting…" and catches up when it returns. Saving still works without the live channel, and the save-time check (above) still protects the data.

### Anyone can reopen a finished row; every change keeps its history

- A finished row shows **Reopen**. Reopening shows the current value, who set it and when, and the full history of decisions for each field.
- Saving after reopening adds a new decision under my name. Nothing is deleted or rewritten.
- The original reviewer sees **"Changed by Jaden · 2 fields"** on that row and on their batch card.
- Reopened rows follow the same reservation and save-time rules as any other row.
- Exports use the latest decision. The history carries over to the export's audit file.

### Admins manage accounts in the app; everyone else is an equal reviewer

| Action | Reviewer | Admin |
|---|:-:|:-:|
| Upload a batch, confirm pages, start or resume extraction | ✓ | ✓ |
| Review, reopen and export any batch | ✓ | ✓ |
| Add or disable accounts, reset passwords, make or remove admins | | ✓ |
| Mark a batch **released** (rule pending Jaden, plan Q9) | | ✓ |

- New accounts get a temporary password that must be changed at first sign-in (enforced from this build; it was not enforced before).
- The last remaining admin cannot be removed or disabled.
- Every admin action is recorded with who did it and when.

### A batch keeps reviewing the extraction it started with

Starting a new extraction run on a batch already under review does **not** move the review to the new run. The batch page shows "New extraction ready: switch review to it?", and switching is an explicit choice. This fixes the current behavior, where a new run quietly replaces the queue and export (research §7).

## Changes from engineering review (2026-12-03)

These came out of `/plan-eng-review` on the TDD. Each one changes something a reviewer sees.

- **Reopen has an entry point.** The batch page gets "Open a row: page __ line __". Reopened rows show the current saved values (not the AI draft), and Defer isn't offered on a reopened field.
- **Reserved rows still count as "left".** When only reserved rows remain, the queue says "All remaining rows are reserved by others" instead of "all resolved".
- **Same person, second tab:** "You have this row open in another tab. Continue here?"
- **Saving a row someone else now holds** shows who has it, keeps your typed values, and offers Retry or Next row (D4).
- **Switching to a newer extraction** warns "N reviewed fields stay on run M and won't carry over". Saves on the old run are refused with your values kept.
- **Page numbers and types lock** once review starts; an admin can unlock, and the unlock is recorded (D12.1).
- **Correction:** temporary passwords were *not* forced to change before this build. Now they are.
- **"My batches"** counts batches you uploaded or saved a decision in. Just opening a row doesn't add a batch.

## Alternative Solutions Considered

| Choice | Rejected option | Why |
|---|---|---|
| Batch visibility | Private unless shared | Every QA pass or absence would need the uploader to share first |
| Batch visibility | Admin assigns batches | Adds a step per batch; too heavy for ~5 interchangeable people |
| Overlap | Check on save only | Helpers would often be given the same row and duplicate work |
| Overlap | One reviewer per batch | Rules out splitting a batch, which happens sometimes |
| Dashboard | Work-list table | Denser, but has no single obvious "continue" action |
| Liveness | Fresh on each action only | The "who's here" indicator would be stale for minutes |
| Liveness | Live co-editing (CRDT) | Overkill for single-value fields; conflicts with reserving rows |
| Changing finished rows | Others can only flag | Fixes would stall while the owner is away |
| Changing finished rows | Locked once finished | Pushes corrections outside the audit trail |
| Roles | Everyone equal, accounts on the CLI | One person becomes the bottleneck; release has no owner |
| Roles | Uploader / reviewer / QA / admin | More control than ~5 interchangeable people need |

## Scope

**In:** batch ownership and "My batches"; the Continue card; row reservations, busy-row screen and save-time conflict screen; live dashboard, batch and review updates; reopen with history; the admin role and in-app account management; pinning review to its extraction run; the two-browser CI test and the audit query for the success measure.

**Out (for now):**
- **Release gate and the independent QA rule.** They are blocked on Jaden (plan Q9). This PRD only makes sure the history supports them.
- Restricting access to specific districts or batches.
- Live co-editing, chat or comments.
- Notifications outside the app (email, Slack).
- Changes to extraction, models or accuracy.
- Moving to the plan's ECS/RDS target. The TDD decides what this feature needs from the infrastructure.

## Deferred to TDD

1. **Live channel.** SSE or WebSocket; how events fan out once there is more than one app process (Postgres `LISTEN/NOTIFY`, polling or a managed service); behaviour behind CloudFront and a future ALB (research §9).
2. **Database.** Whether this feature needs the move from SQLite to Postgres first, and in what order relative to the migration plan.
3. **Reservation mechanics.** Port `ReviewLease` from the Supabase branch; lease length; renewal; per-tab identity; atomic "reserve the next free row" in the queue.
4. **Stale-save detection.** A per-row or per-field version and the 409 flow, so the conflict screen keeps typed values.
5. **"Where I stopped" and "reviewed in".** Derive them from decisions, or store last position per user and batch.
6. **Uploader.** Backfill for existing batches, which have no recorded uploader.
7. **Audit.** Append-only guarantees for decisions and admin actions; the audit query behind the primary success measure.
8. **CSRF** on every mutating route, now that more people and admin actions are involved (plan D7).
9. **Admin UI** and how it replaces or wraps `python -m workbench.users`.
10. **Tests.** A two-browser concurrency test in CI; a reconnect test for the live channel.
