---
type: research-questions
repos:
  - identifier: poc_textual
    sha: 2d1703578d0aa563534df852d0e75345cd3a88f4
flow: prd
---

# Research Questions: Realtime Review Workspaces

## Key Context Pointers

- `src/workbench/` — `web.py`, `services.py`, `db.py`, `auth.py`, `users.py`, `worker.py`, `progress.py`, `templates/`, `static/`
- `infra/mvp/` — `main.tf`, `user_data.sh.tftpl`, `README.md`
- `docs/AWS_MIGRATION_PLAN.md` — target architecture and the eng review ledger (R1–R4…)
- Branch `origin/codex/supabase-architecture` — `src/workbench/leases.py`, `access.py`, `admin.html`, `review_busy.html`
- Uncommitted changes on `mvp-aws-deploy`: `auth.py`, `services.py`, `web.py`, `templates/review.html`, `tests/test_auth.py`, `tests/test_export_safety.py`

## Questions

1. **Review data and writes.** How do `FieldCandidate`, `ReviewDecision` (`db.py:62-97`) and the routes `POST /review/rows/{run_id}/{page_id}/{line_number}` (`web.py:548`) and `POST /candidates/{id}/decision` (`web.py:594`) record a reviewer's work? Is there any version or revision check, and what happens today if two reviewers submit the same row or field?

2. **Work assignment.** How do `/review/next`, `/review/rows/next` (`web.py:487-546`) and `queue_query` in `services.py` choose the next row? What do two signed-in reviewers see when they open the queue at the same moment, and how do `skip` parameters behave?

3. **Existing live updates.** How does `GET /runs/{run_id}/events` (`web.py:442`, `EventSourceResponse`) produce its events, and how do `progress.py` and `static/progress.js` consume them? Does the stream read the database, an in-process object, or something else, and what happens with more than one app process or host?

4. **Identity and permissions.** How do `auth.py`, `users.py` and the `require_sign_in` middleware (`web.py:62`) identify a user? Are there roles (analyst, reviewer, admin), and how does `ReviewDecision.reviewer` get its value? What do the uncommitted changes in `auth.py`, `web.py` and `tests/test_auth.py` change?

5. **Runtime topology.** What does `infra/mvp` deploy: hosts, processes, database (SQLite or Postgres), load balancer, timeouts, and storage for page images? Which parts of the target in `docs/AWS_MIGRATION_PLAN.md` (Postgres claim/lease/fence, ALB + Cognito, `audit_events`, `candidate.version` 409, release gate) are built, and which are only planned?

6. **Earlier concurrency work.** On `origin/codex/supabase-architecture`, what do `leases.py` (`ReviewLease`), `access.py` and `review_busy.html` do, and how do they tie into the review routes and tests?

7. **What depends on review decisions.** How do exports (`POST /batches/{id}/exports`, `tests/test_export_safety.py`), QC sampling (`FieldCandidate.qc_sampled`), and `calibrate.py` / `CalibrationBand` read decisions? Which of them assume a single, final decision per field, and which depend on decision order?

8. **Review UI and design system.** How are `templates/review.html`, `review_row.html`, `static/review.js`, `app.css` and `review-row.css` built: page layout, row crop and image viewer, keyboard flow, colors (hex), type, spacing, borders and components?

9. **Platform capabilities (external docs).** What do these offer for live, multi-user updates, and what limits apply: FastAPI/Starlette WebSockets and `sse-starlette`; Postgres `LISTEN/NOTIFY` and `FOR UPDATE SKIP LOCKED`; AWS ALB support for WebSockets/SSE, idle timeouts and sticky sessions; and Yjs / `pycrdt` for shared editing?
