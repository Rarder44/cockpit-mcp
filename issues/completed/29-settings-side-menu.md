# 29 — Move the settings controls into a right side menu

## Request
The tier/mode combo boxes and the Docker/Podman checkbox currently sit in a horizontal
settingsbar under the top bar. The operator wants them in a small vertical menu placed
to the RIGHT of the Commands card, in the empty space next to the centered page.

## Plan
- `plugin/index.html`: remove the `.settingsbar` div from under the header; wrap the
  Commands `<section>` and a new `<aside class="side-menu">` in a `.main-row` flex div.
  The aside holds the same controls (SAME ids: set-tier, set-mode, set-docker, docker-warn),
  stacked vertically with the hints under each control.
- `plugin/style.css`: add `.main-row` (flex, gap .9rem, wrap on narrow screens) and
  `.side-menu` (card-like, fixed ~14rem, sticky-ish at top, column layout). Restyle the
  `.set` labels to stack in the column. The old `.settingsbar` rules get replaced.
- `plugin/app.js`: NO change — everything is accessed by id, ids stay the same.

## Done-Solved: moved the three controls (ids unchanged, so no JS change) into an `<aside class="card
side-menu">` inside a new `.main-row` flex wrapper next to the Commands card. `.main-row > .card`
gets flex:1, the aside is a sticky 14rem column; below 60rem wide the row stacks vertically. The
old `.settingsbar` CSS block was replaced by the `.side-menu` block. `node tests/test_plugin.js`:
41/41 pass.
