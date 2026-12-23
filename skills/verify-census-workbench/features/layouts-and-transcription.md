# Layouts, templates and cell transcription

An analyst can adjust a detected form grid, reuse its structure on another scan, and correct a flagged transcription.

## Sub-features

- `edit-layout` changes printed headings, column names, row labels and cell text.
- `reuse-template` applies saved structure and preserves each page's own text and edits.
- `review-cell` saves a correction and finds it again in the reviewed queue.

## How to get to it (user POV)

- Choose `Templates` in the sidebar, then `Upload a scan`.
- Open the `Template` menu on a second page, or reopen the source page using the template library.
- From the editor, open `Transcribe cells` or `Review transcription`.

## Driving it with Playwright

**Preconditions** — The spec uploads two synthetic grids and the fixture simulates a provider disagreement.

- Run `layout.spec.ts`. Paste a heading row into `Column 2 name` and check that columns 2 to 4 are named in order. Edit `Column 1 printed heading` and `Column 1 name`, split a row, label it `1B`, and enter `Sample entry`. In the `Template` menu save it as `Register`, reload, and assert row label and text persist.
- Upload the second grid and choose `Use Register · v1`. Check that `Full name` and row `1B` carry across and the cell is empty. Save the page and use `Transcribe cells`.
- Choose `Send to both models`. Verify the `Allen` / `Allan` disagreement, save `Allin`, and reload into the reviewed queue to check the correction. Reopen the source through the library and verify a later page-only edit and original cell text persist.

## Gotchas

- The two responses come from the fixture's replacement of the external provider call. This verifies the workbench's review and correction flow. Model quality and provider availability require separate evidence.
