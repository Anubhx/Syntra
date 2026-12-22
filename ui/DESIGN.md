# Syntra design system: "the signature line"

One line carries the work and stops, in amber, where a person must decide.
Tokens live in `src/tokens.css`; layout and components in `src/styles/app.css`; art direction in `src/styles/art.css`, the signed-out page in `src/styles/landing.css`.

## Colour

| Token | Value | Use |
|---|---|---|
| `--bg-canvas` / `--bg-surface` / `--bg-subtle` / `--bg-hover` | #eef1f4 / #ffffff / #f5f7f9 / #e8ecf2 | Page, fields and decision, sidebar, hover |
| `--ink-primary` / `-secondary` / `-muted` | #131a26 / #424c5e / #5a6577 | Text; `--ink-primary` also fills dark bands |
| `--border-subtle` / `-default` / `-strong` | #e0e4ea / #cdd3dc / #7e899b | Row rules, section rules, control borders |
| `--accent` / `-hover` / `-soft` | #2a45c4 / #21379f / #e8ecfc | Primary action, links, focus, selection |
| `--hold-ink` / `-bg` / `-line` | #714000 / #fff3d6 / #c27c00 | Only for "waiting on a person" (and incomplete) |
| `--ok-ink` / `-bg`, `--bad-ink` / `-bg` | #0d6340 / #e3f4ec, #9c231b / #fcebe9 | Success, failure |

Status is always icon plus word, never colour alone. No gradients or glass. Text on dark bands is #fff or #c9d1e0.
The PDF report scripts read these variable names, so do not rename them.

## Typography

- UI and display: Schibsted Grotesk 400/600/700. IDs and times: IBM Plex Mono, slashed zeros.
- Steps: `--text-xs` .75, `-sm` .875, `-md` 1, `-lg` 1.25, `-xl` 1.75rem. Display sizes use `clamp()`.
- Landing headline: up to 3.25rem, one sentence per line. On phones `max(1.375rem, (100vw - 2rem) / 13.4)`, so it still grows with the reader's text size.
- On a held run the heading is deliberately smaller than usual so the decision leads.

## Spacing, borders, radius

- Spacing: 4, 8, 12, 16, 24, 32, 48, 64 (`--space-1` to `--space-8`).
- Radius: 4px controls (`--radius-sm`), 6px containers (`--radius-md`).
- Sections are separated by a 2px ink rule, rows by 1px hairlines. No section cards.
- A box means "act here or type here": the decision (2px amber, offset amber shadow), fields, dialogs, alerts.
- Control height 36px, 44px at phone width.

## Signature line (`components/GateRail.tsx`)

- Steps follow the saved flow in execution order.
- States: Done (filled), Working (accent spinner), Waiting (hollow dot), Stopped here (red cross), Not run (ended runs).
- Held: an amber bar breaks the line after the gated step, labelled "Held for you".
- `preview` (workflow editor): no states; the bar reads "Stops here" after the first fixed checkpoint.
- Horizontal at every width; stacks only when its container is under 17rem (very large text).

## Signed-out line (`components/SignatureLine.tsx`)

The landing page shows the gate as a station of its own: Plan, Research, Review, **Human approval**, Execute.

- One track. Solid and ink once travelled, dashed until then; it draws in once, step by step.
- The approval station is the only large node: 56px amber square, pausing pulse three times, then still.
- In the hero it drops into the sample product window, which is aligned under it (70% across).
- Phases: held, working (after a send back), done, rejected (red).
- Below 600px the track turns upright.
- Page order: hero with working sample, four agents (stepped), risk gate, lifecycle, record, sign up.

## Component states

- Button: primary, secondary, danger, quiet; hover, focus, pressed (1px), busy (spinner, `aria-busy`), disabled.
- One primary action per screen. The sidebar "New run" steps down to secondary while a decision or the New run form is on screen.
- Forms: errors appear beside the field, are tied to it (`aria-invalid`, description) and take focus. Escape cancels a decision form and returns focus.
- Data views: loading skeleton, empty, error with recovery, not found.
- Dialogs and drawer: focus is trapped and returns to the opener.

## Motion

- One entrance per screen (260ms), line draws in (420ms), gate bar drops (320ms), press feedback. Easing `--ease`.
- The landing page draws its line and lists sample activity once on load; scrolling is never hijacked.
- `prefers-reduced-motion` removes all animation and transitions.

## Breakpoints

| Width | Change |
|---|---|
| ≥1160px | Run sections put the heading in a left column |
| ≤860px | Sidebar becomes a drawer; landing columns stack |
| ≤600px | 44px controls, restacked tables, workflow canvas hidden (the line and lists remain) |
| ≤360px | Tighter gutters and labels |
