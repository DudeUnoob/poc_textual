# Row review

A reviewer opens a row, checks the handwritten scan, saves a correction or skips the row, and moves through the queue.

## Sub-features

- `claim-row` opens a row from the review queue or a direct row link.
- `inspect-scan` adjusts the crop, saves row guides, and moves the highlight to the cell in hand.
- `fill-household` carries dwelling and family numbers down, notes unmarked race, and adds a column the reader missed.
- `save-row` saves through the browser shortcut or the server-rendered form.

## How to get to it (user POV)

- Sign in, open `Bastrop Township`, and choose `Review 3 rows`.
- Open a direct row URL and use `Start reviewing` when JavaScript is disabled.

## Driving it with Playwright

**Preconditions** — Use the fixture's unused three-row Bastrop Township batch and tracked scan.

- Run `workbench.spec.ts --grep 'sign in, claim, edit, save and export'`. Open the queue and check the initial `Surname` is `Lewis`. Zoom, move focus, reset the crop, and mark two guides via `Find on scan` and `Line up several rows`.
- Change `Surname` to `Louis` and press Control+Enter. The reader returned few columns, so the first press asks about the empty cells and the second one saves. The next row shows `Brown` and still has guides. Its `Given Name` cell says `check`, and `looked at` once focus has been there and left. Choose `Skip this row` and check the next row shows `Smyth`. For changes to saved values, check the edit again through the exported draft or the saved row view.
- Run `sheet.spec.ts` for the household batch. Line 1 shows `not marked?` for race, comes back after a reload without asking about another tab, and takes an added `Real Estate Value`. Line 2 shows dwelling `12` and family `14` with `from line 1`. Finish the four lines with Control+Enter and check the values in the downloaded CSV.
- In a fresh run use `workbench.spec.ts --grep 'a reviewer can claim and save through the server-rendered forms'`. Sign in from the direct row link, claim via `Start reviewing`, then use `Save row & next` and check the next row offers a new claim.

## Gotchas

- Use the correct fixture user for the server-rendered path. Keep the two browser modes in separate runs for independent evidence.
- Guide placement is intentionally positional on the scan. Use the existing relative coordinates and keep the image decoded before clicking.
