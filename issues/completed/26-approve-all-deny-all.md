# 26 — Approve All / Deny All for the whole approval queue

## What the operator asked for

Buttons that decide every parked command at once: approve the whole queue, or deny the whole
queue. No confirmation dialogs (issue 25 answer: the operator does not want safety nets here).

## Plan

- `plugin/index.html`: two buttons in the approvals `card-head`, next to the hint:
  `#appr-all-ok` ("Approve all", class `appr-ok`) and `#appr-all-no` ("Deny all", class `appr-no`).
  The existing per-row styles already fit text buttons, no new CSS expected.
- `plugin/app.js`: in `attachEvents`, one click handler per button: loop over `Object.keys(pending)`
  and send the existing per-id `approve` / `reject` command for each. No daemon change: the daemon
  already resolves one id at a time and answers `was_waiting: false` for ids nobody waits on, which
  is exactly what a race with the model disconnecting produces. Reject-all sends an empty reason;
  the daemon fills its default ("the operator did not approve this command").
- Test: a new section in `tests/test_plugin.js` — feed a pending event, fire the button, check one
  approve/reject was sent per pending id.

## Status

Done. Buttons in the approvals card head; handler loops the pending ids and reuses the existing
per-id commands, so nothing changed in the daemon. `tests/test_plugin.js` grew a section for it.