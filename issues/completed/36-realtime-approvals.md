# 36 — Approvals must arrive in real time, with their buttons

## Symptoms (operator)
- A command from the MCP server appeared on the page only after a manual reload.
- When it appeared, the approve/reject buttons AND the Approve all / Deny all buttons were
  missing, so the parked call could not be answered.

## Root cause (read from the code)
- The daemon's protocol has `{"cmd": "watch"}`: it registers the connection in _WATCHERS so
  `broadcast()` can push "pending"/"resolved" events. **app.js never sends "watch"**, so the
  watcher set is empty and every event is dropped. The channel itself is already a persistent
  bidirectional connection (cockpit stream, same as podman.socket) - nothing new needed.
- After a reload the page only sends "recent", so the parked call shows up in the Commands
  table but never enters the page's `pending{}` map; the #approvals section (with ✓/✕ and
  Approve all/Deny all) renders only from `pending{}`.

## Plan
- `plugin/app.js`:
  - on channel "ready": also send `{cmd:"watch"}` and `{cmd:"pending"}`.
  - onLine: handle the pending response (daemon adds `"kind":"pending"`) by refilling the
    `pending{}` map from `msg.calls`, BEFORE the generic `msg.calls` branch.
  - reset pending{} on close so a reconnect refetches cleanly.
- `daemon/control.py`: the "pending" response gains `"kind": "pending"` so the page can tell it
  apart from "recent" (same calls shape).
- `daemon/approval.py`: the "pending" event carries `mode` too (the chip needs it; today the
  event-only path renders an empty mode chip).
- tests: extend test_plugin.js with one feature: ready sends watch+pending; a pending response
  renders the approvals section with the buttons.

## Done-Solved: ready handler now sends {cmd:"watch"} + {cmd:"pending"}; onLine gained a kind:"pending"
branch that refills pending{} from the calls (before the generic msg.calls branch, so the queue
never lands in the history table); control.py's pending answer carries "kind"; the pending EVENT
carries "mode" so the chip is not empty. test_plugin 47/47, test_control_socket 18/18,
test_approval 16/16.
Note: the transport was already real-time (persistent cockpit stream channel, like podman.socket);
the page simply never subscribed. No WebSocket needed.
