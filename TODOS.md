# TODOS

## AWS WAF in front of the workbench ALB
- **What:** Add an AWS WAF web ACL (managed common + known-bad-inputs rule sets, rate limit on /batches and /runs) to the ALB.
- **Why:** Deferred by eng review decision D3. ALB OIDC already blocks anonymous traffic, but UT ISO may require WAF on public endpoints.
- **Pros:** Filters scanning and abuse at the login edge.
- **Cons:** ~$15/mo, one Terraform module, rule tuning; cannot inspect scan uploads (8 KB body limit).
- **Context:** See docs/AWS_MIGRATION_PLAN.md §4 and Q6. Start in infra/modules/alb.
- **Depends on / blocked by:** UT ISO answer to Q6 (campus-only vs public behind login).

## Line reconciliation and add-missed-row before release
- **What:** Compare occupied lines on each page against the rows the model returned, flag gaps, and let a reviewer add an omitted person; reject 1950 line numbers above 30.
- **Why:** Deferred by eng review D18 (Codex O8). Right now, nothing in the tool catches a household member the model skipped.
- **Pros:** Protects demographic counts in released data.
- **Cons:** Needs an occupied-line signal (second model pass or a reviewer page check), a new UI, and 1-2 PRs.
- **Context:** src/portkey_extract.py:109 accepts lines 1-100; the review UI edits only emitted candidates. Measure omission rate on 11-2A ground truth with compare.py first.
- **Depends on / blocked by:** Release gate (PR 6b).

## Postgres move for the shared review workspace
- **What:** When the workbench moves to RDS Postgres, switch row claims to `SELECT … FOR UPDATE SKIP LOCKED`, adopt Alembic for migrations (replacing `src/workbench/migrations.py`), and optionally wake snapshot streams with `LISTEN/NOTIFY` instead of the 1 s poll.
- **Why:** The shared-workspace design (`.agents/artifacts/realtime-review-workspaces/05-tdd-realtime-review-workspaces.md`) uses SQLite `BEGIN IMMEDIATE` and a hand-rolled migration list; these are the only parts that change on Postgres.
- **Pros:** Concurrent claims without a global write lock; standard migration tooling for expand/contract deploys.
- **Cons:** Alembic setup and a one-time conversion of the hand-rolled migrations.
- **Context:** See the TDD's Program Design ("Claims", "Migrations") and docs/AWS_MIGRATION_PLAN.md D-QUEUE and D-DEPLOY-SCHEMA.
- **Depends on / blocked by:** The RDS migration in docs/AWS_MIGRATION_PLAN.md.
