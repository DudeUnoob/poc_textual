# Records Workbench design system

One file holds every colour, size and duration: `frontend/styles/tokens.css`. Change a value there
and the whole app follows. Nothing else in `frontend/` may contain a colour value.

## The idea

The Workbench looks like the ledgers it reads.

- **Margin rule.** A double rule runs down every ordinary page. Years, step numbers, line numbers
  and people hang in the margin beside it. It folds away under 860 px.
- **Ticks.** Progress is drawn as ruled strokes, one mark for each step of the work. A state has its
  own shape as well as its colour: short is to do, full is done, broken is set aside, a dot is taken.
- **Reading rule.** On the review desk a lens moves over the handwriting. The value that will be
  saved sits right under the ink. Saving a row slides the paper up one line.

## Colour

Five colours make the palette.

| Colour | Value | In the light theme |
|---|---|---|
| Porcelain | `#fffcf7` | The page |
| Frosted mint | `#e4f0d0` | The sidebar, and the column or row that is selected |
| Tea green | `#c2d8b9` | The chosen page in the sidebar, the sign-in panel |
| Powder blue | `#a1b5d8` | Main buttons, the slip under the handwriting, the margin rule |
| Slate grey | `#738290` | The mark, the edges of fields, the focus ring |

They are too light for body text on a light page, so text uses darker shades of slate, and the
lens outline uses a darker powder blue. Amber, red and green carry meaning and nothing else.

A colour token holds its light and its dark value side by side with `light-dark()`.

| Token group | Use it for |
|---|---|
| `--color-background`, `--color-sidebar`, `--color-surface*` | Ground, sidebar, tables, fields, menus |
| `--color-text-primary`, `-secondary`, `-muted` | Text. All three reach 4.5:1 on every ground |
| `--color-border-subtle`, `--color-border`, `-strong`, `-field` | Lines. A field's edge reaches 3:1 |
| `--color-action-*` | The one main button on a screen |
| `--color-selection`, `--color-hover`, `--color-focus-ring` | Selected, pointed at, focused |
| `--color-lens*`, `--color-echo*`, `--color-slip*` | Marks laid over a scan. Paper stays paper, so these do not change in the dark |
| `--color-success*` | Settled |
| `--color-warning*` | Needs a look |
| `--color-danger*` | Not read, or cannot be undone |
| `--color-info*` | Carried down from another line |
| `--person-1` to `--person-4` | Reviewers' initials |

Colour never carries a meaning alone. A word, an icon or a shape goes with it.

`--brand-50` to `--brand-950` is the brand ramp. Use a role token in a component, not the ramp.

## Type

| Face | Token | Use |
|---|---|---|
| Geist | `--font-sans` | The interface |
| Geist Mono | `--font-mono` | Line numbers, keys, identifiers |
| Atkinson Hyperlegible Next | `--font-read` | Every transcribed value, because it keeps I, l, 1, O and 0 apart |
| Newsreader | `--font-editorial` | Sign-in, an empty list, a finished queue. Nowhere else |

All four are bundled. Nothing loads from a font service. Sizes run from `--text-meta` (12 px) to
`--text-display`.

## Space, shape and depth

- Space is in fours, `--space-1` to `--space-20`.
- Radii: 6 px small, 8 px controls, 11 px menus, 12 px panels, 16 px dialogs.
- `--shadow-1` content, `--shadow-2` raised controls, `--shadow-3` menus, `--shadow-4` dialogs.
- Breakpoints: 720 px is a phone, 860 px loses the sidebar, 1180 px gains a second column.

## Motion

Presses take 80 ms, hovers 120, controls 160, menus 170, panels 220, dialogs 240. Nothing waits for
an animation to end. With reduced motion, things change place at once.

## Components

| Component | File | Notes |
|---|---|---|
| Sidebar, phone tab bar, account menu, theme | `components/shell.tsx` | `places` is the only list of main pages |
| Command menu and shortcuts sheet | `components/command.tsx` | `useCommands` adds a page's own commands, `useKeysList` its keys |
| Confirm dialog | `components/confirm.tsx` | `await ask({ title, body, action, danger })`. Cancel has the focus |
| Tooltip | `components/tips.tsx` | Give the element a `title`, and `data-keys` for a shortcut. Without JavaScript the browser shows the title |
| Unsaved work | `useGuard` in `components/ui.tsx` | Call it on any screen that holds typed work, so leaving asks first |
| Form, menu, avatar, breadcrumb, alert, progress | `components/ui.tsx` | `Post confirm={…}` asks before it sends |
| Scan strip, lens, height handle | `components/scan.tsx` | |
| Empty and error drawings | `components/plate.tsx` | |

What this browser remembers (theme, sidebar, strip height, single-key shortcuts) goes through
`lib/prefs.ts` and never reaches the server.

## Keys

| Key | Where | What |
|---|---|---|
| Ctrl K | Everywhere | Command menu. In a batch, `3 12` opens page 3, line 12 |
| `/` | Everywhere | Go to the search field on the page |
| `[` | Everywhere | Show or hide the sidebar |
| `?` | Everywhere | List the shortcuts |
| Enter, Shift Enter | Review | Next cell, previous cell |
| Ctrl Enter | Review | Save the row and open the next |
| Ctrl D | Review | Copy from the line above |

`/`, `[` and `?` can be turned off in the shortcuts sheet, for people who dictate.

## Before you add something

1. Use a role token. If none fits, add one to `tokens.css` with both values.
2. Give one screen one main button.
3. Check it at 390, 1024 and 1440 px, in both themes, with the keyboard and with reduced motion.
4. Make every target 44 px on a phone.
5. Say "page", "row", "column" and "record" unless the batch is a census batch.
