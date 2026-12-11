# 31 — Settings panel in the right border area, Commands full width

## Complaint about issue 29
The flex row split the page: the Commands card shrank and the panel sat inside the centered
column. The operator wants:
- Commands exactly as big as the Monlog (cockpit monitor) page: full width of the screen.
- The settings panel as a SMALL panel pinned in the right border area of the screen, not a
  second column next to the table.

## Plan
- `plugin/index.html`: remove the `.main-row` wrapper; the `<aside class="side-menu">` moves
  out of `<main>` and goes BEFORE it (so on narrow screens it falls back to a strip above).
- `plugin/style.css`:
  - `.main-row` rules deleted.
  - `.side-menu`: `position: fixed; top` under the top bar, `right: .7rem`, width ~12rem,
    floating card with the shadow.
  - `main`: full width like the Monlog page, but `margin-right` = panel width, so the panel
    lives in the reserved border strip and never covers the table. Below 64rem the panel
    becomes static above the content and the margin goes away.
- ids unchanged, no JS change.

## Done-Solved: aside moved out of <main> (before it), .main-row gone. .side-menu is position:fixed
right .7rem / top 4rem / 12rem wide; main keeps full width with margin-right 13.5rem reserving
the border strip. <64rem: panel static above content, margin gone. test_plugin.js 41/41.
