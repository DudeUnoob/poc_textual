# Spreadsheet intake

An analyst can inspect a workbook, map its columns, compare it with a scan, and export an unaligned draft with the original values and decisions.

## Sub-features

- `preview-workbook` inspects headers, merged cells, hidden rows and sheets, and formatted values.
- `map-columns` suggests exact matches, flags duplicate targets, and reuses saved profiles.
- `anchor-and-download` records mismatches and exports the source and decisions.

## How to get to it (user POV)

- Sign in, choose `Check a spreadsheet`, and use `Choose a workbook`.
- Expand `Compare a scan and record a manual anchor` to compare a row with a scan. Use `Load a saved mapping` to bring back a mapping.

## Driving it with Playwright

**Preconditions** — The fixture provides `fictional.xlsx` and a viewable Bastrop Township reference scan.

- Run `spreadsheets.spec.ts`. Choose the workbook and check for two sheets, one hidden, and suggested header row 2. Choose `D3` and verify original value `23` and displayed padding `00023`.
- Choose `Person` and `Fill blank mappings with exact matches`. Check that the duplicate Age headers stay unmapped. Assign both to Age, confirm the duplicate-target warning, then change one to Alternate age.
- Select the Bastrop Township batch and `sheet_01.jpg` reference scan, then wait for the image to decode. Enter `Different line` under `Printed line or other evidence` and choose `Mismatch at row 3`.
- Enter `Pilot` under `Form or schedule` and choose `Download mapping`. Clear column B, load the saved profile and accept the confirmation. Verify that column B returns to `Age`.
- Download the JSON and XLSX using the public buttons. Inspect the saved JSON for `unaligned`, the row 3 mismatch, source values `3/12`, `0`, `None`, and formula text `=C3+1`. Keep the XLSX beside it. Confirm the switch to the hidden sheet and check that loading the first sheet's profile is refused.

## Gotchas

- The fixture workbook deliberately has repeated line numbers, duplicate columns and an uncached formula. An unaligned draft is the expected outcome.
- The spec checks the downloaded XLSX ZIP signature. If changing XLSX cell serialization, also open the downloaded workbook and verify the affected cells.
