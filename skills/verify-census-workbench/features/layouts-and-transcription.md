# Layouts, templates and cell transcription

An analyst can adjust a detected form grid, reuse its structure on another scan, and correct a flagged transcription.

## Sub-features

- `edit-layout` changes headers, mappings, row labels and cell text.
- `reuse-template` copies the grid, labels and mappings without copying the source page's readings.
- `review-cell` saves a correction and finds it again in the reviewed queue.

## How to get to it (user POV)

- Choose `Layouts & templates` on the dashboard, then `Upload a scan`.
- Select `Reusable template` on a second page, or reopen the source page using the template library.
- From the editor, open `Transcribe cells` or `Review transcription`.

## Driving it with Playwright

**Preconditions** — The spec uploads two synthetic grids and the fixture simulates a provider disagreement.

- Run `layout.spec.ts`. Edit `Observed header 1` and `Mapped field 1`, split a row, label it `1B`, and enter `Sample entry`. Save as template `Register`, reload, and assert row label and text persist.
- Upload the second grid and apply `Register · v1`. Check that `Full name` and row `1B` carry across and the cell is empty. Save the page and use `Transcribe cells`.
- Choose `Send to both models`. Verify the `Allen` / `Allan` disagreement, save `Allin`, and reload into the reviewed queue to check the correction. Reopen the source through the library and verify a later page-only edit and original cell text persist.

## Gotchas

- Applying a template clears manual cell text in the destination draft after confirmation. Use `Undo` before saving to restore it. The source page keeps its own readings.
- The two responses come from the fixture's replacement of the external provider call. This verifies the workbench's review and correction flow. Model quality and provider availability require separate evidence.
