# AWS Migration Plan: Census Review Workbench for analysts and reviewers

Status: PROPOSAL (draft 2026-11-28). Nothing here is provisioned. AWS costs are
estimates from on-demand list prices (us-east-2, ARM64). Check them in the AWS
Pricing Calculator before approval.

Drafted from three parallel research passes (infra, data, ops), then merged and
checked against the code on `main` (f0b1a43).

## 1. Goal and starting point

Goal: about 5 UT reviewers and 1 active extraction batch, using the workbench
from a browser with UT login, private scans and backups. No Supabase.

What `main` actually is today. This plan builds on it:

| Concern | Today on `main` | Evidence |
|---|---|---|
| Web | FastAPI + Jinja, uvicorn | `src/workbench/web.py` |
| Worker | One polling process, SELECT-then-UPDATE claim | `src/workbench/worker.py:40-46` |
| Crash recovery | Re-queues **every** `running` run at startup | `src/workbench/worker.py:24-37` |
| DB | SQLite WAL, `create_all` at web startup, no migrations | `src/workbench/db.py:126-141`, `web.py:52` |
| DB URL | `WORKBENCH_DATABASE_URL` is already configurable | `src/workbench/config.py:8` |
| Files | Local `data/workbench/{storage,runs,exports}`; `Page.stored_path` is an absolute path | `config.py:7-11`, `services.py:49-72` |
| Image serving | `FileResponse(page.stored_path)`; crop opens the full scan with PIL | `web.py:381-395`, `web.py:86-105` |
| Worker input | Passes the local `page.stored_path` to the extractor; writes run JSON to local disk | `worker.py:117-131` |
| Auth | None. Reviewer is free-text form input, checked only for non-empty | `web.py:462`, `web.py:506`, `services.py:278` |
| Review concurrency | Last write wins: `candidate.status = action`, no version check | `services.py:276-293` |
| Export versioning | max+1, then `mkdir(exist_ok=False)` (races under concurrent users) | `services.py:305-309` |
| SSE | 1 s DB poll, yields only on change, no keepalive | `web.py:361-379` |
| Secrets | `PORTKEY_API_KEY` env, or `_FILE` | `src/provider_config.py` |
| CI | pytest + `docker compose config` + `docker build`; no deploy | `.github/workflows/tests.yml` |
| Deploy | docker-compose, bound to 127.0.0.1 | `docker-compose.yml`, `docs/DEPLOYMENT.md` |

**Supabase is not on `main`.** It exists only on the unmerged branch
`origin/codex/supabase-architecture` (Supabase Auth/Postgres/Storage + Render).
That branch is abandoned. Its *requirements* carry over (`SUPABASE_ROADMAP.md`
on that branch); its vendor code does not:

- R-AUTH: ~~confirmed exact-domain UT email~~ superseded 2026-11-29 (D20): email + password accounts that only an admin can create, plus the app allowlist
- R-ROLES: member/admin only; no self-promotion; no last-admin removal
- R-AUDIT: append-only history with a server-derived actor
- R-LEASE: tab-scoped expiring row leases, revision checks, idempotency
- R-FENCE: a stale worker can never commit results
- R-STORE: private, immutable source scans
- R-RELEASE: primary review + independent 10% QA (not your own work)
- R-BACKUP: every 6 h, 30-day independent retention, alert 12 h / escalate 24 h, RPO 24 h, RTO 1 business day
- R-GATES: before prod: two-account concurrency test, access-denial tests, trial migration, private-file tests, isolated restore drill

## 2. Target architecture

```
 Reviewer browser
   │ HTTPS (ACM cert)                         Route 53 / UT DNS: census.<domain>
   ▼
 ALB (public subnets, 2 AZs, idle timeout 120 s, 80→443)
   │ listener action: authenticate-cognito ──► Cognito user pool (email + password, admin-invited)
   │ forwards x-amzn-oidc-data (signed JWT)
   ▼
 ECS Fargate "web" (ARM64 0.5 vCPU/1 GB; staging 1, prod 2)
   │  verify ALB JWT → reviewers table (allowlist, role) → route
   │  SG inbound: ALB SG only
   ├──── SQL (TLS) ─────────────► RDS PostgreSQL 16 (private subnets, encrypted)
   ├──── presigned GET /image ──► S3 scans bucket (private, SSE-KMS, versioned)
   │     streamed GET for /crop
   │
 ECS Fargate "worker" (1 vCPU/2 GB, desired=1, max=1, stop-before-start, stopTimeout 120 s)
   │  SKIP LOCKED claim + lease + fence ──► RDS
   │  download scan → /tmp ──► Portkey (internet egress via task public IP)
   │  run JSON + exports ──► S3 runs/ exports/
   │
 Secrets Manager: census/<env>/portkey-api-key (ECS `secrets` env injection)
 AWS Backup: RDS every 6 h ──copy──► backup-account vault (Vault Lock, 30 d)
 S3 replication ──► backup-account bucket (30 d noncurrent retention)
 CloudWatch logs/metrics/alarms ─► SNS email ;  CloudTrail + GuardDuty ;  AWS Budgets
```

### Component map (current → AWS)

| Concern | Current | AWS (proposed) |
|---|---|---|
| Compute | docker-compose web + worker | ECS Fargate: `web` service behind ALB, `worker` service (exactly one task) |
| Images | local build | ECR, immutable git-SHA tags, scan on push, keep the last 20 |
| Network | localhost | VPC, 2 AZs; ALB and tasks in public subnets (SG-locked, no NAT); RDS private; S3 gateway endpoint |
| TLS/DNS | none | ACM + Route 53 (or a UT-delegated subdomain) |
| Auth | none | ALB `authenticate-cognito` → Cognito user pool (email + password, self sign-up off, admin invite); app verifies the JWT and enforces the allowlist |
| Authz | free-text reviewer | `reviewers(email, role, active)`; identity from the JWT only |
| DB | SQLite | RDS PostgreSQL 16 (t4g.micro staging, t4g.small prod), Alembic |
| Queue | single-worker poll | Postgres `FOR UPDATE SKIP LOCKED` claim with lease + fence (no SQS) |
| Scans/runs/exports | local disk | S3 `scans/`, `runs/`, `exports/` behind a `ScanStore` interface (local backend kept for dev/tests) |
| Secrets | env / file | Secrets Manager, injected as env |
| Backups | none | RDS PITR + AWS Backup 6 h cross-account + S3 replication |
| CI/CD | test-only | GitHub Actions OIDC → ECR → staging (auto) → prod (manual approval) |
| Observability | stdout | CloudWatch Logs, EMF metrics, alarms, `llm_usage` ledger, Budgets |
| IaC | none | Terraform under `infra/` (bootstrap, modules, envs/staging, envs/prod) |

## 3. Key design decisions

**D-COMPUTE: ECS Fargate.** App Runner can't host the non-HTTP worker. Lightsail
has weak IAM and stores secrets in plain env vars. A single EC2 host with compose
is the cheapest fallback (about $30/mo), but it keeps SQLite, has no HA and needs
manual patching.

**D-NET: public subnets, no NAT.** Tasks get a public IPv4 (about $3.65/mo each)
and security groups allow inbound traffic from the ALB SG only. Private subnets
plus NAT and interface endpoints add about $60-70/mo; use them only if UT ISO
requires private tasks.

> Pilot (infra/mvp, Dec 2026): the EC2 deployment keeps the app's own accounts and
> adds self sign-up restricted to UT domains with emailed verification links sent via
> SES (`src/workbench/signup.py`, `infra/mvp/README.md`). If this plan moves to
> Cognito, the equivalent is self sign-up on + a pre-sign-up domain check.

**D-AUTH (revised by D20): email + password through Cognito, checked at the ALB,
with app authorization behind it.** A Cognito user pool holds the accounts.
Self sign-up is disabled, so an admin creates each user (`AdminCreateUser`), and
Cognito emails a temporary password that must be changed at first login.
Policy: minimum 12 characters; optional TOTP MFA; Cognito's default email
sender (fine for ~5 users; move to SES if invites exceed its daily cap).
Cognito handles password hashing, reset and lockout, so the app stores no
passwords. The ALB's `authenticate-cognito` action blocks anonymous traffic
before it reaches the app. The app verifies the signature of
`x-amzn-oidc-data` (ES256, key fetched by `kid` from the regional ALB key
endpoint, `signer` must equal our ALB ARN, `exp` checked), lowercases the
email, and requires an active `reviewers` row (roles live in the app, not
Cognito). Adding someone in the admin page does both: it creates the Cognito
user and the `reviewers` row. Deactivating someone disables the Cognito user
and sets `active=false`. No UT IdP, SAML or pre-sign-up Lambda.
Upgrade path: a UT SSO federation can be added to the same user pool later
without changing app code.

**D-QUEUE: Postgres claim with lease and fence.**
```sql
UPDATE extraction_runs SET status='running', worker_id=:w, fence=fence+1,
       lease_expires_at = now() + interval '120 seconds'
WHERE id = (SELECT id FROM extraction_runs
            WHERE status='queued' OR (status='running' AND lease_expires_at < now())
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING id, fence;
```
The worker heartbeats every 30 s with `WHERE id=:id AND fence=:f`. Every
`persist_extraction` commit carries the fence check; if 0 rows update, the
worker aborts without writing. Lease expiry replaces the startup requeue-all.
All lease math uses DB `now()`.

**D-WORKER-STOP: Fargate caps `stopTimeout` at 120 s** (compose uses 260 s).
One page can run up to 240 s × 3 attempts (`PORTKEY_TIMEOUT_SECONDS`,
`PORTKEY_MAX_ATTEMPTS`). On SIGTERM the worker stops claiming and releases its
lease, and it does not commit a page after the fence moves. The in-flight page
is redone, and that page's provider call may be billed twice. This is accepted
and logged.

**D-STORE: S3 API everywhere (D11).** One boto3 client with a configurable
`endpoint_url`: MinIO in docker-compose, moto in tests, S3 in AWS. New
`pages.s3_key` + `pages.s3_version_id` become the only file reference;
`stored_path` is dropped in a later contract migration once the cutover has
recorded it in the audit manifest. `/image` returns a 302 to a 300 s presigned
URL after authz. `/crop` reads the object and crops in-process through a
bounded LRU of 16 decoded scans keyed by `(s3_key, version_id)` (D13). The
worker downloads to `/tmp` and checks `pages.sha256`.

**D-REVIEW-CONCURRENCY:** `field_candidates.version` integer; decisions send
`expected_version`, and a mismatch returns 409 with the draft preserved in the
form. Row leases are ported from the Supabase branch's SQLAlchemy `ReviewLease`
(D8), 120 s, renewed on activity. `queue_query` skips rows with an unexpired
lease held by another session, and the lease is taken atomically on GET, so
concurrent reviewers each get a different row (D9).

**D-CSRF (D7):** a double-submit CSRF token on every POST route, ported from the
branch's `validate_csrf`; missing or wrong token returns 403.

**D-RELEASE (D10):** a `releases` table and an admin-only release action. It
refuses if any queue item is still unreviewed, or if a QA-sampled item's checker
is the same person as its primary reviewer. Exports are DRAFT until released.
Jaden's rules (Q9) are needed before coding.

**D-DEPLOY-SCHEMA:** the rolling web deploy runs old and new code against one
schema, so migrations are expand/contract (add nullable -> backfill -> switch
code -> drop in a later release).

**D-BACKUP:** RDS automated backups (PITR, 30 d). AWS Backup plan every 6 h,
with copies to a vault in a separate backup account (Vault Lock, 30 d).
S3 versioning + replication to a backup-account bucket; delete markers are not
replicated. A backup-age metric warns at 12 h and pages at 24 h.

**D-IAC: Terraform** (≥1.10, S3 state with a native lockfile), pinned
providers, plan as a PR artifact, no laptop applies to prod. Every IAM role is
named `census-*` and carries the `census-boundary` permissions boundary, so the
scoped access in `docs/AWS_ACCESS_REQUEST.md` (Option B) is enough to apply it.

## 4. Cost (monthly estimate)

| Item | Staging | Prod (lean) | Prod (hardened) |
|---|---|---|---|
| Fargate web | $14 (×1) | $29 (×2) | $29 |
| Fargate worker | $29 | $29 | $29 |
| ALB | shared via host rule $0 | $22 | $22 |
| Public IPv4 | $7 | $15 | $15 |
| RDS PG16 + 20 GB gp3 | $14 (micro) | $28 (small, single-AZ) | $50 (Multi-AZ) |
| AWS Backup + cross-account copies | $2 | $8 | $8 |
| S3, ECR, Secrets, KMS, Route 53, logs | $6 | $12 | $12 |
| WAF (deferred, D3) | - | - | $15 |
| GuardDuty + CloudTrail | $2 | $5 | $12 |
| **Total** | **~$75** | **~$150** | **~$190** |

LLM spend through Portkey is billed separately. CLAUDE.md estimates
$0.05-0.10/image; the dual-model comparison roughly doubles that. Budget alarm:
$250/mo for AWS, plus an LLM ledger alarm set after the first measured batch.

## 5. Implementation sequence (one PR each)

App code (works on compose before any AWS exists):
0. **Pin review run** (D14): `batches.review_run_id`, completed runs only; review/export/release bound to it. Fixes a live bug on main.
1. **Alembic baseline** from current models; migrate task owns schema (`create_all` removed from web and worker); `WORKBENCH_ENV=production` refuses SQLite; `/healthz` checks alembic head (D17); CI runs `alembic check`.
2. **Postgres compatibility**: SQLite pragmas only on sqlite; `timestamptz`; `JSONB` on Postgres; `UNIQUE(exports.batch_id, version)`; CI matrix runs pytest on SQLite and a Postgres service container.
3. **Worker claim/lease/fence + SIGTERM** (D-QUEUE, D-WORKER-STOP); remove requeue-all; regression contract D12.
4. **S3 storage everywhere** (D11): boto3 + `endpoint_url`, MinIO in compose, moto in tests; worker scratch download; `/image` presign, `/crop` with a bounded LRU (D13); runs/exports to S3.
5. **Auth middleware** (flagged), ported from the branch's `access.py`/`admin.html` (D8): ALB JWT verification (ES256, `kid` key cache, `signer` = ALB ARN, `exp`), `reviewers` table, roles, last-admin transaction, server-derived reviewer, CSRF token (D7); remove the `reviewer` form field; CI grep rejects `supabase` imports.
6. **Audit + review concurrency**: `audit_events` (INSERT-only grant + trigger), `candidate.version` 409, ported review leases, lease-aware `queue_query` (D9).
6b. **Release gate** (D10, D15): `releases` table, admin release action, completeness check, 10% QA sampled from completed primary reviews with independent decisions bound to value+revision, DRAFT label on unreleased exports.
7. **SSE keepalive** comment every 15 s; **worker heartbeat + queue-age EMF metrics**; **`llm_usage` ledger** in `portkey_extract.py`.
8. **Dockerfile hardening**: explicit COPY allowlist + CI image-content check (D16), non-root user, pinned base digest, ARM64 build. Must merge before PR10.
9. **SQLite→Postgres + files→S3 migration script** with dry-run, manifest, sha256 verification, reconciliation report.

Infrastructure:

10. `infra/bootstrap` (state bucket) + `modules/network` + `modules/ecr` + CI build-and-push via OIDC.
11. `modules/database`, `modules/storage` (KMS, versioning, replication), `modules/secrets` (shells only).
12. `modules/alb` + `dns-tls` + Cognito user pool (email/password, self sign-up off) + `modules/ecs-service` (web, worker, migrate task def).
13. `modules/observability` (alarms, SNS, Budgets, GuardDuty, CloudTrail) + `modules/backup` (AWS Backup, vault, backup-age Lambda).
14. `deploy.yml`: build → staging (stop worker → migrate task → web rolling → worker start → smoke) → prod with a GitHub environment approval; circuit breaker rollback.

Go-live:

15. **Staging rehearsal** = R-GATES: two-account concurrency, access-denial, fenced-worker, private-file (presign expiry, no public ACL), trial migration on a copy of live data, isolated restore drill.
16. `docs/RUNBOOK.md` (reviewer access, admin duties, alarm entries, rollback, restore drill, key rotation), then the **prod cutover** (freeze → snapshot → migrate → reconcile → switch DNS), keeping the SQLite snapshot for 30 days.

## 6. Open questions (block specific steps)

| # | Question | Owner | Blocks |
|---|---|---|---|
| Q1 | Which AWS account/org? UT-managed or project account? Billing cost center? | Mia / UT IT | 10 |
| Q2 | ~~UT SAML/OIDC~~ resolved by D20: Cognito email + password, no UT IdP | - | - |
| Q3 | UT data classification for Ancestry-sourced scans and transcripts | UT ISO | 15 |
| Q4 | Does the Ancestry licence allow cloud copies, a second-account backup and third-party AI processing? | Jaden | 11, 15 |
| Q5 | Is AI vendor processing (Portkey → Anthropic/OpenAI) approved? DPA/retention terms? | UT ISO | 15 |
| Q6 | Campus-only access, or public behind login? | UT ISO | 12, WAF |
| Q7 | Who owns the DNS name? | UT IT | 12 |
| Q8 | Where does the live `data/workbench` sit today (host path)? | Damodar | 16 |
| Q9 | Release rules: who may release, what counts as independent QA, is 10% per batch or per reviewer? | Jaden | 6b |

## 7. Risks

- Public exposure before auth: licensed scans served unauthenticated. Mitigation: the ALB OIDC action ships in the same PR that creates the listener, with no DNS before it.
- Double worker: stop-before-start, `max=1`, plus fencing make an accidental second worker harmless.
- ALB header spoofing: tasks accept traffic only from the ALB SG, and the JWT signature and signer are verified.
- Presigned URL leakage: 300 s TTL, authz before signing, `Cache-Control: no-store`.
- Migration drift (naive datetimes, JSON): rehearsal plus reconciliation report.
- Silent LLM cost doubling from dual-model runs: the `llm_usage` ledger and alarm come before the first batch.

---

# Eng review (/plan-eng-review, 2026-11-28)

Target: this plan (docs/AWS_MIGRATION_PLAN.md), drafted in-session from the
infra/data/ops pane passes; review evidence = code on `main` f0b1a43 and
`origin/codex/supabase-architecture` ce72731.

## Scope record

feature answers: D3=A (defer WAF), D4=A (single-AZ RDS + PITR), D5=A (keep
separate backup account); structure: A (original arrangement, 10 Terraform
modules + bootstrap, 16 PRs; answer D6); accepted scope: plan §1-7 as written,
WAF excluded from v1 (TODO tied to Q6), prod RDS single-AZ (`multi_az=false`),
cross-account backup kept; pending remedies: none (R1=D7 A, R2=D8 A).
Scope Challenge result: scope reduced per recommendation (WAF deferred).

Reality rows (gstack-plan-reality unavailable: `bun` not installed; rows worked by hand):
- REALITY: premise-table finding 7 premises, unverified=3 (live data/workbench location; models on Postgres unmodified; UT SAML/OIDC availability) docs/AWS_MIGRATION_PLAN.md:§6
- REALITY: already-done finding SQLAlchemy `ReviewLease`, `access.py` principal/CSRF middleware, admin.html, review_busy.html exist on origin/codex/supabase-architecture src/workbench/leases.py:1
- REALITY: surface-check pass Fargate stopTimeout max 120 s and ALB JWT signer check confirmed against AWS docs docs/AWS_MIGRATION_PLAN.md:§3
- REALITY: binding-decisions pass AWS + no Supabase (user), D1-D6 answers honored docs/AWS_MIGRATION_PLAN.md:§1
- REALITY: numbers finding pane estimates disagreed ($100 vs $277 prod); reconciled table is estimate-only, no calculator run docs/AWS_MIGRATION_PLAN.md:§4
- REALITY: deferred-asks pass no linked issue
- REALITY: pr-count finding 16 PRs, each needs review + CI; infra PRs 10-14 need plan artifacts and an AWS account (Q1) before any can merge docs/AWS_MIGRATION_PLAN.md:§5
- REALITY: transaction-semantics finding fence check must share the persist transaction (worker.py:132 persist_extraction then commit) src/workbench/worker.py:132
- REALITY: prior-art finding Supabase branch code diverged from main; port, don't cherry-pick src/workbench/access.py:1

## Decision ledger

### R1: CSRF protection on mutating routes
Finding: S1, CRITICAL, confidence 8/10, src/workbench/web.py:459 / web.py:505 (POST forms, no token), reviewer: lead
Plan baseline: plan §3 D-AUTH has no CSRF control (original proposal)
Runtime evidence: main has no CSRF; Supabase branch access.py had `validate_csrf` + `CSRF_PUBLIC_POSTS`
Question D7: CSRF token vs SameSite-only. Header: CSRF.
Options: A) CSRF token (recommended) / B) SameSite only
State: approved
Actual answer: A) CSRF token (D7)
Accepted scope: PR5 adds double-submit CSRF token on all POST routes (/batches, /runs/*, /pages/*, /review/rows/*, /candidates/*, /batches/*/exports), templates send it; tests: missing/wrong token -> 403 per route.

### R2: Port vendor-neutral code from the Supabase branch
Finding: S2, INFORMATIONAL, confidence 8/10, origin/codex/supabase-architecture:src/workbench/leases.py:1, reviewer: lead
Plan baseline: plan §5 PR5/PR6 write auth middleware and review leases new
Runtime evidence: branch `ReviewLease` is SQLAlchemy-only (no Supabase import); access.py is mode-switched on `supabase_mode()`
Question D8: port and adapt vs write fresh. Header: Port code.
Options: A) Port and adapt (recommended) / B) Write fresh
State: approved
Actual answer: A) Port and adapt (D8)
Accepted scope: PR5/PR6 port leases.py, access.py, admin.html, review_busy.html + tests from origin/codex/supabase-architecture; identity source = ALB JWT; CI grep fails on any `supabase` import.

### R3: Lease-aware review queue
Finding: A1, CRITICAL, confidence 9/10, src/workbench/web.py:401 `candidate = session.scalar(queue_query(batch_id, exclude_candidate_id=skip)...)`, reviewer: lead
Plan baseline: leases block a second editor; queue unchanged
Runtime evidence: queue_query (services.py:184-209) has no lease filter; every reviewer gets the same top row
Question D9: lease-aware queue vs busy page. Options: A) Lease-aware queue (recommended) / B) Busy page only
State: approved
Actual answer: A (D9)
Accepted scope: PR6 queue_query excludes rows with an unexpired lease held by another session; atomic lease on GET; test: two sessions receive different rows.

### R4: Release gate (R-RELEASE)
Finding: A2, CRITICAL, confidence 8/10, src/workbench/db.py:81 `qc_sampled` is the only QA trace; no release record, reviewer: lead
Plan baseline: R-RELEASE listed in section 1, no PR implemented it
Runtime evidence: create_export (services.py:305) runs with no completeness or independence check
Question D10: build now vs defer with DRAFT label. Options: A) Build it now / B) Defer, draft label (recommended)
State: approved
Actual answer: A (D10), against recommendation
Accepted scope: PR 6b releases table + admin release action + completeness and independence checks + DRAFT label; blocked on Q9 (Jaden's rules).

### R5: Storage shape
Finding: A3, INFORMATIONAL, confidence 8/10, plan section 3 D-STORE (two backends; stored_path + s3_key split ownership), reviewer: lead (design-twice)
Plan baseline: ScanStore with local + S3 backends
Runtime evidence: services.py:49-72 writes absolute local paths
Question D11: S3 API everywhere vs two backends. Options: A) S3 API everywhere (recommended) / B) ScanStore local + S3
State: approved
Actual answer: S3 API everywhere (D11)
Accepted scope: PR4 boto3 + endpoint_url; MinIO in compose; moto in tests; s3_key sole reference; stored_path dropped by contract migration after cutover.

### R6: Regression contract for worker recovery
Finding: T1, CRITICAL (regression rule), confidence 9/10, tests/test_workbench.py:194 covers worker.py:24-37, reviewer: lead
Plan baseline: D-QUEUE replaces requeue-all with lease expiry
Runtime evidence: existing test asserts startup requeue
Question D12: full vs minimal contract. Options: A) Full contract (recommended) / B) Minimal
State: approved
Actual answer: A (D12)
Accepted scope: preserve resume-from-last-committed-page, zero duplicate FieldCandidates per (run,page), worker_recovery progress event; intended change: recovery after lease expiry <=120 s; stale-fence commit rejected; run on SQLite + Postgres with controllable DB clock.

### R7: Crop cache
Finding: P1, INFORMATIONAL, confidence 7/10, src/workbench/web.py:395 `render_row_crop(page.stored_path, line, schema, field)` per request, reviewer: lead
Plan baseline: "optional LRU cache"
Runtime evidence: one full-image open per crop request; per-screen scale unknown
Question D13: bounded LRU vs none. Options: A) Bounded LRU (recommended) / B) No cache
State: approved
Actual answer: A (D13)
Accepted scope: LRU of 16 decoded scans keyed by (s3_key, version_id); test: second crop of same page makes no S3 call; resize web task if RSS > 70%.

### R14: Authentication mechanism (user-directed reversal of D-AUTH)
Finding: user direction 2026-11-29: "simple username/email and password for now. No UT IT auth"
Plan baseline: D-AUTH = ALB OIDC → Cognito federated to UT SAML; R-AUTH UT-domain email
Runtime evidence: main has no auth (web.py:462, 506)
Question D20: user instruction (no menu). Mechanism chosen by the lead: Cognito user pool email+password behind ALB authenticate-cognito (no app-stored passwords).
State: approved
Actual answer: email + password, no UT IdP (D20)
Accepted scope: Cognito pool with self sign-up off, admin invite, 12-char policy, optional TOTP; ALB authenticate-cognito; app JWT verification + reviewers allowlist/roles unchanged; admin page creates and disables Cognito users; Q2 dropped; R-AUTH domain rule removed.
History: superseded D-AUTH (UT SAML federation via Cognito, pre-sign-up domain Lambda).

## Outside voice (Codex gpt-6.2-astra, read-only, 2026-11-29): 14 findings, VERDICT: FINDINGS

Folded in as necessary implementation of approved contracts (no new choice; cited approval):
- O5 (High) fence every worker-owned transition (progress, complete, cancel, fail at worker.py:115/146/174), and upload attempt-specific run JSON whose object version is published in the fenced page transaction; test a late failure and a late success. Cites R-FENCE, D12.
- O6 (High) heartbeat on an independent DB session during the provider call (one call can block up to 240 s, longer than the 120 s lease); `cancel_requested` included in the lease-expiry reclaim and finished as `cancelled`; test a slow successful call and a stop right after cancel. Cites D-QUEUE, D12.
- O7 (High) export reserves its ID first, writes under its own S3 prefix, and becomes visible only after all object versions are recorded. Cites PR2 unique export, D11.
- O9 (High) auth port fails closed: production refuses to start without its auth config; no LocalPrincipal admin fallback outside tests; health path unified to `/healthz` and reachable without a session; test a valid UT user who is absent from the allowlist. Cites D8, R-AUTH.
- O10 (High) restore drill runs with prod credentials and keys unavailable (backup-account KMS key), opens a restored scan, downloads a released export, verifies hashes; backup age measured from the newest complete recoverable set (DB snapshot + matching S3 versions). Cites D5, R-GATES.
- O11 (High) source inventory (Q8) moves before rehearsal; classify fileless/rejected pages and container paths under /app; reset PG sequences; rehearsal ends by creating a batch, decision and export on the migrated system. Cites PR9, PR15.
- O12 (Medium) leases keyed per tab (not a cookie shared across tabs); idempotency receipt persisted with decision + audit; tests for same-account two tabs and a lost-response retry. Cites R-LEASE, D8.
- O13 (Medium) progress.py:76 `datetime.now(timezone.utc).replace(tzinfo=None)` made tz-aware; status + SSE exercised against a running Postgres-backed job in PR2. Cites PR2.

### R8: Pin review, export and release to an explicit completed run
Finding: O1, CRITICAL, confidence 9/10, src/workbench/services.py:176 `select(func.max(FieldCandidate.run_id))`, reviewer: codex (verified by lead); pre-existing on main
Plan baseline: review/export use the latest run with any candidates (current behavior)
Runtime evidence: web.py:262 adds one ExtractionRun per selected model; a partial second run hides the first
State: approved
Actual answer: A) Apply (D14)
Accepted scope: New PR 0 before PR1: batches.review_run_id; only completed runs selectable; review queue, export and release bound to it; backfill existing batches to their best completed run; test the partial-second-run case. Fixes a live main bug.

### R9: QA sample drawn from completed primary reviews
Finding: O2, CRITICAL, confidence 9/10, src/workbench/services.py:150 `not run.model.startswith('@')` then :157 `sampled = can_auto_accept and ...`, reviewer: codex (verified by lead)
Plan baseline: D10 release gate checks independence of qc_sampled items
Runtime evidence: Portkey runs never auto-accept, so qc_sampled is always False and the gate passes vacuously
State: approved
Actual answer: A) Apply (D15)
Accepted scope: PR 6b samples 10% of completed primary reviews into a QA stage; QA decision bound to the reviewed value + revision; release requires every sampled item to have an independent decision. Sampling unit per Q9.

### R10: Allowlist runtime image contents
Finding: O3, HIGH, confidence 9/10, Dockerfile:8 `COPY . .` with .dockerignore missing data/mapping/, reviewer: codex (verified by lead)
Plan baseline: PR10 pushes the existing Dockerfile image to ECR
Runtime evidence: data/mapping contains 2 workbooks + 1 geolocated .qgz; today's image includes them
State: approved
Actual answer: A) Apply (D16)
Accepted scope: PR8 Dockerfile copies an explicit allowlist (src/, prompts/, schemas/, configs/, requirements*.txt); CI lists image contents and fails on data/ or *.xlsx/*.qgz; must merge before PR10's first ECR push.

### R11: Fail closed on missing prod DB config; readiness checks migration head
Finding: O4, HIGH, confidence 9/10, src/workbench/config.py:8 sqlite default; web.py:60-64 `SELECT 1` health, reviewer: codex (verified by lead)
Plan baseline: env var set in task definition; /healthz unchanged
Runtime evidence: a missing var silently yields per-task SQLite that passes health
State: approved
Actual answer: A) Apply (D17)
Accepted scope: PR1/PR2: WORKBENCH_ENV=production requires a postgresql URL and refuses SQLite; /healthz checks alembic current == head; create_all removed from web lifespan and worker main (migrate task owns schema); tests for both refusals.

### R12: Page-level line reconciliation and add-missed-row before release
Finding: O8, HIGH, confidence 6/10, src/portkey_extract.py:109 accepts lines 1-100; review edits only emitted candidates, reviewer: codex (partially verified)
Plan baseline: not in plan
Runtime evidence: extractor accepts any nonempty unique line set; no UI to add an omitted person
State: approved
Actual answer: D) Defer (D18, user 2026-11-29: "that's fine let it be")
Accepted scope: no code in this migration; TODOS.md entry for line reconciliation + add-missed-row.

### R13: Reopen D13 crop-cache capacity (count vs bytes)
Finding: O14, MEDIUM, confidence 6/10, src/workbench/web.py:88 full decode; D13 fixed 16 entries on a 1 GB task, reviewer: codex
Plan baseline: D13 approved: LRU of 16 decoded scans
Runtime evidence: 16 × 5000×5000 RGB ≈ 1.12 GiB (estimate; actual scan size unmeasured)
History: D13 answer A retained; reopened for a concrete new risk (OOM before the RSS alarm)
State: approved
Actual answer: B) Keep D13 (D19, user 2026-11-29: "that's fine let it be")
Accepted scope: 16-entry LRU as approved in D13; residual risk: OOM on a 1 GB web task with very large scans, caught by the ECS restart + RSS alarm.

Approval readiness: PASS for R1-R14 (D7-D20); folded O5-O7 and O9-O13 cite R-FENCE/D12, D-QUEUE, PR2/D11, D8/R-AUTH, D5/R-GATES, PR9/PR15, R-LEASE/D8 and PR2.

## NOT in scope

- AWS WAF: deferred by D3. TODO tied to UT ISO answer Q6.
- Multi-AZ RDS: deferred by D4. One Terraform flag when the RTO tightens below 1 business day.
- SQS or multi-worker scaling: one active batch is the stated envelope. Postgres lease + fence covers it.
- Selective auto-acceptance for Portkey models: still disabled until model-scoped held-out calibration exists (docs/DEPLOYMENT.md).
- Page-level line reconciliation / add-missed-row (O8): undecided (R12). Not scheduled.

## What already exists

- `WORKBENCH_DATABASE_URL` (src/workbench/config.py:8): Postgres needs no new config path.
- `pages.sha256` (src/workbench/db.py:38): reused as the S3 integrity check and for restore-drill sampling.
- Provider retry/redaction in `src/portkey_extract.py` with ★★★ tests: unchanged.
- SSE snapshot design (web.py:361-379): reconnect-safe already; only a keepalive is added.
- On origin/codex/supabase-architecture: SQLAlchemy `ReviewLease`, `access.py` principal/CSRF middleware, `admin.html`, `review_busy.html` and their tests are ported (D8), with the fail-closed fixes from O9. Supabase store, storage and RPC code is not reused.

## Failure modes

| New path | Realistic failure | Handling / test | User sees |
|---|---|---|---|
| Dual-model runs → review/export | second run fails after 1 page; batch exports 1 page | D14 pin + test | clear (must pick completed run) |
| Release gate | QA sample empty for @models | D15 + test | clear (gate refuses) |
| Task config | missing DB URL → per-task SQLite | D17 refusal + alembic-head health | deploy fails, ECS rolls back |
| Worker lease | 240 s provider call outlives 120 s lease | O6 independent heartbeat + slow-call test | none (correct) |
| Stale worker | late failure overwrites successor status | O5 fenced transitions + test | none (correct) |
| ALB → app | unsigned or spoofed header | JWT sig/signer/exp test, SG ALB-only | 401 |
| S3 crop | cache over memory on 1 GB task | kept D13 (D19); ECS restart + RSS alarm | task OOM restart (visible as 502) |
| Extraction | model omits a person | deferred (D18, TODOS.md); no test, no handling | **silent (accepted risk)** |
| Image build | research data in ECR | D16 allowlist + CI content check | CI fails |
| Restore | prod-account loss | O10 drill without prod keys | drill report |

Critical gaps flagged: 4 (dual-model partial run, vacuous QA, SQLite split, omitted person). 3 have approved remedies; 1 is open (R12: silent, untested, unhandled).

## Worktree parallelization strategy

| Step | Modules touched | Depends on |
|------|----------------|------------|
| PR0 pin review run | src/workbench (services, web, db) | — |
| PR1-2 Alembic + Postgres + fail-closed | src/workbench (db, config, web, worker), alembic/, CI | PR0 |
| PR3 worker lease/fence | src/workbench (worker, services, progress) | PR1-2 |
| PR4 S3 everywhere + LRU | src/workbench (services, web, worker), docker-compose | PR1-2 |
| PR5 auth + CSRF (ported) | src/workbench (access, auth, web, templates) | PR1-2 |
| PR6 / 6b review concurrency + release | src/workbench (services, leases, templates) | PR5 |
| PR7 keepalive, metrics, llm_usage | src/workbench (web, worker), src/portkey_extract | PR3 |
| PR8 Dockerfile allowlist | Dockerfile, CI | — |
| PR9 migration script | scripts/ | PR4, PR5 |
| PR10-13 Terraform | infra/ | PR8 (for ECR push) |
| PR14 deploy.yml | .github/workflows | PR10-13 |
| PR15-16 rehearsal, runbook, cutover | docs/, ops | all |

Lane A: PR0 → PR1-2 → PR3 → PR7 (src/workbench core, sequential)
Lane B: PR8 → PR10 → PR11 → PR12 → PR13 → PR14 (infra/, CI, independent of app code)
Lane C: after PR1-2, PR4 and PR5 in separate worktrees; then PR6/6b on PR5
Execution order: launch A + B. After PR1-2 merges, launch C. Merge all, then PR9, PR15, PR16.
Conflict flags: PR3, PR4 and PR5 all touch src/workbench/web.py and services.py; rebase in merge order PR3 → PR4 → PR5.

## Implementation Tasks
Synthesized from this review's findings. Each task derives from a specific
finding above. Run with Claude Code or Codex; checkbox as you ship.

- [ ] **T1 (P1, human: ~1 day / CC: ~25 min)** — review/export — Pin review, export and release to a completed run
  - Surfaced by: Outside voice O1 / D14 — services.py:176 max(run_id)
  - Files: src/workbench/services.py, web.py, db.py, templates/batch.html, tests/test_workbench.py
  - Verify: pytest -k partial_second_run
- [ ] **T2 (P1, human: ~2 days / CC: ~40 min)** — release — Build the release gate with real QA sampling
  - Surfaced by: Architecture A2 / D10 + O2 / D15 — db.py:81, services.py:150-157
  - Files: src/workbench/services.py, db.py, web.py, templates/
  - Verify: pytest -k release (incomplete, self-QA, empty-sample refusals)
- [ ] **T3 (P1, human: ~2 h / CC: ~10 min)** — image — Explicit COPY allowlist + CI content check
  - Surfaced by: O3 / D16 — Dockerfile:8, .dockerignore
  - Files: Dockerfile, .github/workflows/tests.yml
  - Verify: CI step fails when a data/ file is added to the build context
- [ ] **T4 (P1, human: ~1 day / CC: ~30 min)** — db — Alembic, Postgres compatibility, fail-closed config, alembic-head health
  - Surfaced by: Scope/PR1-2, O4 / D17, O13
  - Files: src/workbench/db.py, config.py, progress.py, web.py, worker.py, alembic/
  - Verify: pytest on SQLite and on a Postgres 16 service; alembic check
- [ ] **T5 (P1, human: ~1.5 days / CC: ~40 min)** — worker — Lease/fence claim, fenced transitions, independent heartbeat, cancel reclaim
  - Surfaced by: D12 regression contract, O5, O6 — worker.py:24-46, 115-174
  - Files: src/workbench/worker.py, services.py, progress.py, tests/
  - Verify: D12 tests + slow-call + late-failure + cancel-then-stop tests
- [ ] **T6 (P1, human: ~1.5 days / CC: ~35 min)** — storage — S3 everywhere, LRU crops, ID-first exports
  - Surfaced by: D11, D13, O7 — services.py:49-72, 305-344; web.py:381-395
  - Files: src/workbench/services.py, web.py, worker.py, docker-compose.yml, tests/
  - Verify: moto tests; second-crop-no-GET; concurrent export test
- [ ] **T7 (P1, human: ~1.5 days / CC: ~40 min)** — auth — Port access/leases fail-closed; ALB JWT; CSRF; allowlist/roles; tab leases + receipts
  - Surfaced by: D7, D8, D9, O9, O12 — web.py:401, 462, 506
  - Files: src/workbench/access.py, auth.py, leases.py, web.py, templates/
  - Verify: JWT/CSRF/allowlist/last-admin/two-tab/lost-response tests; admin invite creates Cognito user + reviewers row (moto cognito-idp)
- [ ] **T8 (P1, human: ~3 days / CC: ~1.5 h)** — infra — Terraform modules + deploy.yml
  - Surfaced by: plan §5 PR10-14, D3-D6
  - Files: infra/, .github/workflows/deploy.yml
  - Verify: terraform validate/plan artifact in CI; staging smoke
- [ ] **T9 (P1, human: ~2 days / CC: ~45 min)** — cutover — Migration script, rehearsal and restore drill as specified
  - Surfaced by: O10, O11 — services.py:56-67, docker-compose.yml:24
  - Files: scripts/migrate_sqlite_to_postgres.py, docs/RUNBOOK.md
  - Verify: rehearsal report + post-cutover create batch/decision/export; drill without prod keys
- [ ] **T10 (P2, human: ~2 h / CC: ~10 min)** — web — SSE keepalive, worker heartbeat/queue-age metrics, llm_usage ledger
  - Surfaced by: plan PR7, infra pane SSE finding — web.py:361-379
  - Files: src/workbench/web.py, worker.py, src/portkey_extract.py
  - Verify: 20 s idle SSE keepalive test; ledger row per call
- [ ] **T11 (P3, human: ~1 h / CC: ~5 min)** — infra — WAF if UT ISO requires it (TODO, D3)
  - Surfaced by: Scope Challenge D3
  - Files: infra/modules/
  - Verify: Q6 answer recorded

## Unresolved decisions that may bite you later

- none. D18 was deferred to TODOS.md, D19 kept D13 as approved, and D20 switched auth to Cognito email + password.

## Completion summary

- Step 0: Scope Challenge — scope reduced per recommendation (WAF deferred)
- Reality rows: 9/9 applicable rows emitted (PLAN_REALITY unavailable: bun missing), 3 unverified premises
- Architecture Review: 4 issues found
- Code Quality Review: 4 issues found
- Test Review: diagram produced, 31 gaps identified (1 regression contract)
- Performance Review: 2 issues found
- NOT in scope: written
- What already exists: written
- TODOS.md updates: 2 items (WAF via D3, line reconciliation via D18)
- Failure modes: 4 critical gaps flagged (3 remedied, 1 accepted as deferred: omitted person, D18)
- Unresolved decisions: 0 in this review
- Outside voice: codex (gpt-6.2-astra), completed, 14 findings (2 Critical, 9 High, 3 Medium); 8 folded, 4 approved (D14-D17), D18 deferred, D19 kept
- Parallelization: 3 lanes, 2 parallel / 1 sequential
- Lake Score: 5/12

## Suppressed findings (confidence ≤ 4)

- none

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 0 | — | — |
| Outside Review | codex (`codex exec`, plan-review) | Independent 2nd opinion | 1 | completed | 14 findings: 8 folded, 4 accepted, 1 deferred, 1 kept as-is |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 1 | ISSUES OPEN | 11 issues, 4 critical gaps (1 accepted) |
| Design Review | `/plan-design-review` | UI/UX gaps | 0 | — | — |
| DX Review | `/plan-devex-review` | Developer experience gaps | 0 | — | — |

- **OUTSIDE COVERAGE:** codex (openai, gpt-6.2-astra), plan-review phase, completed, VERDICT: FINDINGS (14). Result validator not run (bun missing); markers checked manually.
- **CROSS-MODEL:** Claude and Codex agree on auth-before-exposure, fencing and the S3 move. Codex alone found O1 (partial-run export), O2 (vacuous QA), O3 (data/mapping in image) and O4 (SQLite fallback); the lead verified all four in code.
- **VERDICT:** NOT CLEARED. Eng review status is issues_open: the approved remedies are mapped work (T1-T11), not yet built. Ready to implement. eng review required.

NO UNRESOLVED DECISIONS
