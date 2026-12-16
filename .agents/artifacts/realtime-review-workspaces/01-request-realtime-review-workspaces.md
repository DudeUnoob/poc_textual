---
type: request
repos:
  - identifier: poc_textual
    sha: 2d1703578d0aa563534df852d0e75345cd3a88f4
---

# Original Request: Realtime Review Workspaces

> I want to think of high level architectures for creating the new /show-me design and system architecture for realtime workspaces when different analyzers/reviewers come in and use this tool to work and verify with the census records. We need to think critically about this system.

Desired result: a product and system design for a shared workspace in which several analysts and reviewers work on and verify census records at the same time. Compare high-level architectures critically, explain them visually in the `/show-me` style, and run `/plan-eng-review` on the technical design.

Flow: research questions → research → PRD → TDD (with `/plan-eng-review`) → outline or implementation.

## Source Pointers

- `src/workbench/` — the current review workbench (FastAPI, SQLAlchemy, Jinja templates)
- `infra/mvp/` — the current minimal AWS deploy (branch `mvp-aws-deploy`)
- `docs/AWS_MIGRATION_PLAN.md` — target AWS architecture and its earlier eng review (2026-11-28)
- `origin/codex/supabase-architecture` — earlier work on review leases and access control

## Clarifications (2026-12-03)

- "Analysts" and "reviewers" are the same role and the terms are interchangeable.
- Different people upload and work on different batches at the same time.
- Each person can see the batches they uploaded or worked on, and pick up where they left off.
