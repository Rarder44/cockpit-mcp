# 42 — "Delete all" button in the Commands header

## Request
A small button in the Commands table header, top right, that deletes every command in the table.

## Plan
- `plugin/index.html`: a `<button id="calls-clear">` in the commands card-head, pushed right.
- `plugin/style.css`: `.card-head .btn { margin-left: auto; }` (same trick the daemon-log
  summary uses for its Refresh button).
- `plugin/app.js`: the click sends `{cmd:"delete", id}` for every recorded call (the daemon has
  no bulk delete and one row at a time is the existing pattern), then clears the local list and
  re-renders — optimistic, exactly like the per-row delete. No confirmation dialog, same stance
  as Approve all/Deny all (issue 26): the operator asked for none.
- test: clicking the button sends one delete per recorded id and empties the table.

## Done-Solved: #calls-clear in the commands card-head (margin-left:auto), click sends one delete per
recorded id then empties the local list; optimistic like the row delete, no confirmation.
test_plugin 55/55.
