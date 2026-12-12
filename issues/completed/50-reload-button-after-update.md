# 50 — after an update installs, the button becomes a big Reload

## Request (operator, 2026-12-12)
After clicking "Install update vN" the button already shows "installing" with the spinning
wheel (issue 32 — unchanged). What was missing: when the install FINISHES, the page is still
running the old plugin code (the files on disk are new, but the browser loaded the old ones),
and the button just went back to green "up to date". The operator wants the same button to
become a big blue **Reload** with an exclamation mark; clicking it reloads the page so the
updated plugin loads fresh.

## Implementation
- app.js: new `installDone` state. renderUpdate() puts it FIRST: innerHTML
  `<span class="upd-reload-bang">!</span> Reload`, classes `upd-new upd-reload` (same blue),
  title "The update is installed — reload the page to load the new version". The click handler
  checks `installDone` before update/check: `window.location.reload()`.
  installUpdate()'s success path sets `installDone = true` (the log is still shown and the
  channel still reconnects in the background, so the page recovers even before the reload).
  The failure path is unchanged (error goes to the tooltip, button returns to its old state).
- style.css: `.upd-reload { font-size: 1.3em; }` + `.upd-reload-bang` (bold, spaced).
- tests/test_update.js: the old "after installing the button is green again" assertion is
  replaced by four checks: big blue Reload present, exclamation mark present, title wording,
  and click calls location.reload exactly once (stubbed). 18 passed; test_plugin.js 55 passed.

## Note
Cockpit serves the page in an iframe; window.location.reload() reloads the iframe from disk,
which picks up the new app.js/index.html/style.css the installer just copied.