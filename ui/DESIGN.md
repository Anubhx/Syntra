# Syntra design system: "the living workflow"

Intelligence in motion. Humans in control. One luminous line carries the work and stops, in amber, where a person decides.
The signed-out page can be atmospheric. The app uses the same line and tokens but stays quiet and quick to read.

| File | Holds |
|---|---|
| `src/tokens.css` | Tokens. A light set for print (the PDF reports read this file), and the dark set in `@media screen` |
| `src/styles/app.css`, `art.css` | App components and layout |
| `src/styles/flow.css` | The living line: strands, run progress, workflow canvas |
| `src/styles/landing.css` | The signed-out page |

## Colour (screen)

| Token | Value | Use |
|---|---|---|
| `--bg-canvas` / `-subtle` / `-surface` / `-hover` | #090b0c / #111516 / #171c1d / #1f2627 | Page, sidebar and nodes, fields and dialogs, hover |
| `--border-subtle` / `-default` / `-strong` | #1f2627 / #293031 / #6c7772 | Row rules, section rules, control borders (3:1) |
| `--ink-primary` / `-secondary` / `-muted` | #eaece6 / #a1aaa5 / #8b958f | Text |
| `--accent` | #d6e0d0 | Travelled line, primary button, focus. Dark text on it |
| `--hold-line` / `-ink` / `-bg` / `-surface` | #b9a77c / #d8c8a2 / #221e16 / #181712 | Only where something waits for a person (and incomplete runs) |
| `--ok-*`, `--bad-*` | muted green, muted red | Outcomes, always with an icon and a word |

Do not rename tokens: the reports depend on them. Keep the print set light.

## Type

Geist for everything, Geist Mono for times and IDs. One italic word in Newsreader per display heading, for emphasis.
Landing headline up to 4.25rem at weight 500. On a held run the heading is smaller so the decision leads.

## The living line

- `Strands` draws curves between elements marked `data-port`. It measures positions, so any layout works.
- States: idle (dim), lit (sage, draws in over 1.3s), held (amber). A soft current moves along it, and stops while a run is held.
- `GateRail` is the same line for run progress; `FlowEdge` in `WorkflowPage` for the editor canvas.
- `LivingWorkflow` is the landing sample: it runs to the approval point by itself and then really waits.

## Motion

- Slow and few: line drawing, node activation, one entrance per screen, ambient light (`Ambient`, WebGL).
- Ambient draws at half resolution and about 30 frames a second, only while visible. Without WebGL a static glow remains.
- "Pause motion" on the landing page stops all of it. `prefers-reduced-motion` opens the sample at the approval point, still.

## Layout and components

- Spacing 4 to 64px (`--space-1` to `-8`). Radius 4 and 6px in the app, 14 and 18px for workflow nodes.
- App sections are separated by hairlines, not cards. The approval card is the only lit object on a screen.
- One primary button per screen; the sidebar "New run" steps down while a decision or the New run form is showing.
- Errors sit by their field and take focus. Escape cancels a decision form. Dialogs return focus to their opener.
- Status words are honest: a simulated run is "Demo finished", never "Completed". Every run names its AI, and unsaved runs say "Temporary".
- Answers state that nothing outside Syntra was changed. The approval record shows who decided, from the session.
- Saving a workflow someone else changed shows both versions and asks; it never overwrites silently.

## Breakpoints

| Width | Change |
|---|---|
| 1100px | Hero stacks: message, then workflow |
| 860px | App sidebar becomes a drawer; page links hide |
| 600px | One column, 44px controls, workflow canvas replaced by the line and lists |
| 360px | Tighter gutters |
