# 55 — 3-second auto-refresh of the container list (operator's request)

## The request
Make the refresh button automatic: refresh every 3 seconds — and whether 3s is too fast /
could cause problems.

## Assessment
- Daemon side: harmless. One read-only containers/json?all=1 list call per refresh; the daemon
  is used to far heavier polling (Cockpit itself does similar).
- Page side (the real risk): rebuilding the list every tick would restart the name marquees and
  could yank a dropdown out from under the operator mid-click.

## What was built (both guards)
- The poll arms ONLY while the Docker section is open (switch on); it stops the moment the
  switch goes off.
- The list handler re-renders ONLY when the content changed (JSON signature compare): identical
  data = zero visual disturbance, the marquees keep running.
- 3s as asked (POL_MS in app.js — one constant to tune if wanted).
- Rights never depend on this: absence = read-write is enforced at the proxy with or without
  the page (issue 54's rule), so a missed tick can never leave a container uncontrolled.

## Tests
plugin 74 (5 new: arm-on-toggle, tick asks for the list, unchanged-no-re-render, changed-
re-render, stop-on-switch-off). The old "does not poll" check stays but is rescoped: its 400ms
window is shorter than the 3s cycle; the poll itself is now tested explicitly with fake timers.
## Closed
Complete since its round (plugin 74/74, both guards built). The 3s poll was live-confirmed in the
Compose round: the two new containers appeared on the page without a manual refresh. The file was
left in issues/ by oversight; moving to completed.
