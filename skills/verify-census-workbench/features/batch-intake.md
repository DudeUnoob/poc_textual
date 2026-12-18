# Batch intake and page manifest

A reviewer imports scans, checks physical page numbers and confirms the manifest before extraction is available.

## Sub-features

- `import-folder` uploads and finds a draft batch.
- `confirm-manifest` confirms individual pages and ranges, handles refusals and retries, and keeps focus near the next pending row.
- `draft-controls` checks model choices, empty draft comparison, filters, and draft deletion.

## How to get to it (user POV)

- Choose `Import another batch` from the dashboard, then `Import and check pages`.
- Find an existing draft in `My batches` or `All batches`, open it, and use `Page manifest`.
- Open `Compare model drafts` from the batch to check whether review drafts exist.

## Driving it with Playwright

**Preconditions** — The fixture supplies a folder with `sheet_01.png` and distinct 66-row manifest batches, including one with rows 1–39 confirmed.

- Run `workbench.spec.ts --grep 'import a folder and confirm the manifest'`. Import `Bastrop import`, fill `Physical page for sheet_01.png` with `1`, and confirm. Require `Start extraction` to become available. Select `pearl`, check `Also run the other pipeline for comparison`, and select `Both models` under `Models to use`. Check the empty comparison, then find the batch with `Filter batches` and clear the filters.
- Run `manifest.spec.ts` for in-place focus and scroll, completing rows 40–66, refusal and response-loss handling, edits during save, and the form path with JavaScript disabled. The range journey confirms across covers and checks that the deleted draft disappears.
- For a durability change, reload the batch and check the saved manifest count and physical page numbers. Keep the trace around each confirmation or deletion.

## Gotchas

- A manifest becoming ready is the end of the fixture journey. Clicking `Start extraction` queues work and requires a worker to prove it completes.
- The response-loss journey deliberately drops a reply. Keep the retry and the final single confirmation in the proof.
