# Spreadsheet intake

An analyst can inspect a workbook, map its columns, compare it with a scan, and export an unaligned draft with the original values and decisions.

## Sub-features

- `preview-workbook` inspects headers, merged cells, hidden rows and sheets, and formatted values.
- `map-columns` fills in exact matches, flags names used twice, and reuses saved names.
- `anchor-and-download` records mismatches and exports the source and decisions.

## How to get to it (user POV)

- Sign in, choose `Spreadsheets` in the sidebar, and use `Choose a workbook`.
- Expand `Check rows against a scan` to compare a row with a scan. Under `Reuse these names on another sheet`, use `Load saved names` to bring back a mapping.

## Driving it with Playwright

**Preconditions** — The fixture provides `fictional.xlsx` and a viewable Bastrop Township reference scan.

- Run `spreadsheets.spec.ts`. Choose the workbook and check for two sheets, one hidden, and suggested header row 2. Choose `D3` and verify original value `23` and displayed padding `00023`.
- Set `Each row is a` to `Person`. Check that `Line Number` is filled in and the duplicate Age headers stay unnamed. Name both Age, confirm the `Used twice` warning, then change one to Alternate age.
- Select the Bastrop Township batch and `sheet_01.jpg` reference scan, decode the image, and choose `Mismatch at row 3`. Download the mapping, clear a mapping and reload the profile to verify the value is restored.
- Download the JSON and XLSX using the public buttons. Inspect the saved JSON for `unaligned`, the row 3 mismatch, source values `3/12`, `0`, `None`, and formula text `=C3+1`. Keep the XLSX beside it. Switch to the hidden sheet and check that loading the first sheet's profile is refused.

## Gotchas

- The fixture workbook deliberately has repeated line numbers, duplicate columns and an uncached formula. An unaligned draft is the expected outcome.
- The spec checks the downloaded XLSX ZIP signature. If changing XLSX cell serialization, also open the downloaded workbook and verify the affected cells.
