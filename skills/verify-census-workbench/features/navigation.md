# Moving between pages

Pages, filters and tabs change in place, from memory where the page was seen before.

## Sub-features

- `in-place` opens the main pages, batches and rows without loading a document.
- `filters` switches My batches, All batches, the kind and the period without a request.
- `held` keeps an open workbook as it was behind the other pages.
- `guard` asks before typed work is dropped, on a link and on Back.
- `left` takes no typing or shortcut on a page somebody agreed to leave.
- `account` shows nobody the pages of the person signed in before.
- `fresh` brings a remembered page up to date after a save.
- `fallback` loads ordinary documents where the browser has no Navigation API.

## Driving it with Playwright

**Preconditions**: Use the fixture's `moves` and `kept` batches. Take a line of `moves` that no other journey opens, because a row stays with the last tab that opened it.

- Run `navigation.spec.ts`. It counts document loads and requests while it moves around.

## Gotchas

- `page.goto` and `page.reload` load a document and empty the memory. Click a link to test moving in place.
- A hidden workbook is still in the DOM. Use roles, which skip hidden elements.
