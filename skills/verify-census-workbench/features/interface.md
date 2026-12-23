# Interface

What every page shares: the command menu, the theme, the shortcuts, the scan strip's height, and the question asked before typed work is dropped.

## Sub-features

- `command-menu` finds a batch by name or place, or opens a line from `1 3`.
- `theme` keeps System, Light or Dark in this browser.
- `shortcuts` lists every key and turns the single-key ones off.
- `strip` shows the value that will be saved under the handwriting, and keeps its height between rows.
- `confirm` asks before deleting a batch, replacing column names or leaving a changed row. A note alone counts as a change.
- `leave` asks before typed names, corrections or a changed row are dropped.
- `phone-places` puts the main pages in the account menu on the review desk and the layout editor, which have no tab bar.

## How to get to it (user POV)

- Press Control+K, or choose `Find or do anything` in the sidebar. On a phone, use the magnifier.
- Open the account menu at the foot of the sidebar for the theme and the shortcuts.
- Drag the handle under the scan strip, or focus it and use the arrow keys.

## Driving it with Playwright

**Preconditions**: Use the fixture's `interface` and `handover` batches.

- Run `interface.spec.ts`. It opens the batch and then line 3 from the command menu, sets Dark and reloads, turns off the single-key shortcuts, changes the strip's height, and checks that `Cancel` keeps a typed surname. It also runs a menu command with Control+Enter and checks that the row was not saved, sets a cell aside and checks that the page is not called finished, and opens the main pages from a row on a phone with and without JavaScript.
- The confirm dialog is `role="alertdialog"`. Click its button by name, such as `Delete batch`.
- The question before leaving for another page is the same `alertdialog`. Signing out, reloading and closing ask with a browser dialog instead. Answer that in a `dialog` handler, because the click waits for the answer. `spreadsheets.spec.ts` shows how.

## Gotchas

- The command menu's field is `Search batches and commands`. `Find a batch` is the field on the batch list.
- Single-key shortcuts do nothing while a field has the focus.
- A row stays reserved for the tab that opened it, so each test that types on the desk needs a line of its own.
