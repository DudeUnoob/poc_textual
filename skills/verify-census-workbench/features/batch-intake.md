# Batch intake and page manifest

A reviewer imports scans of any kind of record, checks page numbers, names the columns if the form is new and confirms the manifest before extraction is available.

## Sub-features

- `import-folder` uploads and finds a draft batch.
- `confirm-manifest` confirms individual pages and ranges, handles refusals and retries, and keeps focus near the next pending row.
- `any-record` imports pages that are not a census, names their columns and finds them by kind of record.
- `draft-controls` checks model choices, empty draft comparison, filters, and draft deletion.

## How to get to it (user POV)

- Choose `Import scans` on the batch list, then `Import and check pages`.
- Find an existing draft in `My batches` or `All batches`, open it, and use its `Pages` step.
- Open `Compare model drafts` under the batch's `Release` step to check whether review drafts exist.

## Driving it with Playwright

**Preconditions** — The fixture supplies a folder with `sheet_01.png` and distinct 66-row manifest batches, including one with rows 1–39 confirmed.

- Run `workbench.spec.ts --grep 'import a folder and confirm the manifest'`. Import `Bastrop import`, fill `Physical page for sheet_01.png` with `1`, and confirm. Require `Start reading` to become available. Under `More options` select `pearl`, choose both models, check the empty comparison, then find the batch with `U.S. census · 1920` in the `Kind of record` menu and with `Find a batch`, and clear both.
- Run `workbench.spec.ts --grep 'import a record that is not a census'`. Choose `Something else`, call it `Passenger list`, and check that no census year is asked for. After the page is confirmed, `Start reading` must stay away until a heading row is pasted into `Columns to read` and `Use these columns` is chosen. Then find the batch through the sidebar and reuse its columns in a new import.
- Run `manifest.spec.ts` for in-place focus and scroll, completing rows 40–66, refusal and response-loss handling, edits during save, and the form path with JavaScript disabled. The range journey confirms across covers and checks that the deleted draft disappears. The next pending box must end up above the bar that stays at the bottom.
- For a durability change, reload the batch and check the saved manifest count and physical page numbers. Keep the trace around each confirmation or deletion.

## Gotchas

- A manifest becoming ready is the end of the fixture journey. Clicking `Start reading` queues work and requires a worker to prove it completes.
- The response-loss journey deliberately drops a reply. Keep the retry and the final single confirmation in the proof.
