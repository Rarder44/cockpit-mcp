# 39 — Result chip stays stale after the command ran

## Symptom (operator)
After approving, the row's Result column kept showing the old state ("pending"/no result) and the
exit code only appeared after pressing Reload.

## Cause
The daemon pushes "pending" and "resolved" events but NEVER a completion event: `db.finish()` in
mcp_http (both the rejected/timeout path and the executed path) tells no one. And "resolved" is
broadcast at DECISION time (approval.decide, right after the human answers) — before the command
has run. So the page's reload-after-resolved fetches too early, and nothing pushes again.

## Fix
- `daemon/mcp_http.py`: after every `db.finish` broadcast `{"event":"done","id":row_id}` (all
  paths: executed, rejected, timed out — all of them finalize a row).
- `plugin/app.js`: on a "done" event drop the cached detail of that call (so an expanded row
  refetches its fresh output via the issue-38 path) and re-fetch the history.
- `daemon/control.py`: the protocol docstring mentions the done event.
- test: resolved-then-done sequence refreshes the chip with the exit code.

## Done-Solved: mcp_http broadcasts {"event":"done"} after every db.finish (executed, rejected, timeout);
the page drops the cached detail of the call and re-reads the history on "done". Protocol docstring
updated. Tests: test_plugin 53/53, test_approval 16/16, test_mcp_tools 20/20, test_integration 21/21.
