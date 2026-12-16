# 75 — An approved privilege grant leaves the page's gear list stale

## Operator report (2026-12-16, live test B of issue 67)

"I accepted, but nothing appeared inside the gear." The grant WAS applied - the model-side
response said `granted` with the system-scope note, and a write to the path succeeded under it
- but the gear window still showed the old writable-paths list.

## Root cause

The `priv_resolved` handler only removes the banner row. A system-scope grant changes settings
the page shows (the gear's writable-paths list, the Docker switch, the container policy), but
nothing re-fetches `settings` after the grant: the gear renders from the last fetch and stays
stale until the next manual reload. The operator cannot see what they just granted - or revoke
it from the gear, the place it is managed.

Second half of the staleness: the settings handler fills the `writablePaths` variable but not
the `paths-text` textarea (only `openPathsWin` sets that), so even a re-fetch would leave an
OPEN gear window showing the old list.

## Fix

- app.js: on `priv_resolved` with `decision === "approved"` -> `settingsRefresh = true` and
  re-send `settings`. Declined/timeout refresh nothing (no grant happened).
- settings handler: keep `paths-text` in sync with the list (the open window updates live);
  when the reply is a refresh (`settingsRefresh`), do NOT close the gear window - the close
  exists for the operator's own Save round trip ("the window closes with the fresh value in
  it"), and slamming it shut behind an approval would be worse than the staleness.
- tests/test_plugin_priv.js: approve -> settings goes out + window stays open; the settings
  reply fills paths-text with the granted path and the window is still open; decline -> no
  refresh sent; a plain settings reply (no refresh) still closes the window (old behaviour).

## Resolution

(to be filled in when done)
## Resolution

priv_resolved + approved -> settingsRefresh + settings refetch; the settings handler keeps
paths-text in sync and skips the window close while settingsRefresh is set. Declined/timeout
refresh nothing. tests/test_plugin_priv.js: 6 new checks (refetch out, window open, list fresh,
decline silent, plain reply still closes), 24 green; test_plugin.js 94 green.
