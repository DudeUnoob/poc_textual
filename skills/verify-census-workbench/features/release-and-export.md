# Release checks and draft export

A reviewer can see missing lines that block approval and generate a draft for inspection.

## Sub-features

- `release-gate` surfaces missing lines and gates approval.
- `draft-export` creates a draft with data and audit downloads.

## How to get to it (user POV)

- From `Bastrop Township`, choose `Check rows & release`.
- Choose `Export draft`, then open `XLSX`, `CSV`, `JSON`, `Audit log`, or `Cell status by line`.

## Driving it with Playwright

**Preconditions** — The seeded review page has lines 1–3 and lacks lines 4–30.

- Run `workbench.spec.ts --grep 'sign in, claim, edit, save and export'`. After saving and skipping rows, return to the batch and open the release checks. Require the missing-lines message and the absence of `Approve and export`.
- Choose `Export draft` and require a `Draft export` heading and the three links checked by the spec (`Cell status by line`, `XLSX` and `Audit log`). For export-content changes, extend the journey to save and inspect the files, including the corrected surname in the draft and its corresponding audit event.

## Gotchas

- Approval is unreachable for the intentionally incomplete fixture. A successful-approval proof needs a complete review with zero release blockers. Report that path as blocked until the precondition is met.
- The existing spec checks download links. Downloaded bytes and contents require a separate assertion.
