# Records Workbench verification map

Use this index with the [verification skill](../SKILL.md). Select every mapped entry point affected by the change.

## Baseline preconditions

- Build the current frontend and drive the isolated fixture. Require `Doctor OK`.
- Use the seeded reviewer credentials in the skill. The no-JavaScript row journey uses `nojs@example.edu` with the same password.
- The fixture provides Bastrop Township with three review rows, an 1860 household batch with four lines, a folder with one scan, deep page manifests, and a fictional two-sheet workbook.

## Driving conventions

- Run the selected spec through `tests/serve_workbench.py` with the evidence flags in the skill. Start a new fixture run for each independent proof.
- The feature commands below show arguments to pass after `tests/serve_workbench.py` and before the shared evidence flags.
- If a fixture precondition is missing, record the entry point and failed expectation. Fix the fixture or report the journey as blocked.

## Proof and skip reporting

- Capture the spec or test title, trace and resulting state. For mutations, reopen the saved view or inspect the downloaded file.
- Report pass or failure per entry point exercised. Record the reason for each blocked journey.

## Features

- [Batch intake and page manifest](batch-intake.md)
- [Row review](row-review.md)
- [Release checks and draft export](release-and-export.md)
- [Layouts, templates and cell transcription](layouts-and-transcription.md)
- [Spreadsheet intake](spreadsheet-intake.md)
- [Interface: command menu, theme, shortcuts, confirm](interface.md)
- [Moving between pages](navigation.md)
