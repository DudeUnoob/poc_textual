# Row review

A reviewer opens a row, checks the handwritten scan, saves a correction or skips the row, and moves through the queue.

## Sub-features

- `claim-row` opens a row from the review queue or a direct row link.
- `inspect-scan` adjusts the crop and saves row guides.
- `save-row` saves through the browser shortcut or the server-rendered form.

## How to get to it (user POV)

- Sign in, open `Bastrop Township`, and choose `Review 3 rows`.
- Open a direct row URL and use `Start reviewing` when JavaScript is disabled.

## Driving it with Playwright

**Preconditions** — Use the fixture's unused three-row Bastrop Township batch and tracked scan.

- Run `workbench.spec.ts --grep 'sign in, claim, edit, save and export'`. Open the queue and check the initial `Surname` is `Lewis`. Zoom, move focus, reset the crop, and mark two guides via `Find on scan` and `Calibrate multiple rows`.
- Change `Surname` to `Louis` and press Control+Enter. The next row shows `Brown` and still has guides. Choose `Skip this row` and check the next row shows `Smyth`. For changes to saved values, check the edit again through the exported draft or the saved row view.
- In a fresh run use `workbench.spec.ts --grep 'a reviewer can claim and save through the server-rendered forms'`. Sign in as `nojs@example.edu` from the direct row link, claim via `Start reviewing`, then use `Save row & next` and check the next row offers a new claim.

## Gotchas

- Use the correct fixture user for the server-rendered path. Keep the two browser modes in separate runs for independent evidence.
- The queue shows pending fields in priority order, then by field name. In the first fixture row, expect `Given Name` before `Surname`. Reopen a finished row to see all its saved fields. The spec does not assert field order.
- Guide placement is intentionally positional on the scan. Use the existing relative coordinates and keep the image decoded before clicking.
