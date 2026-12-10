# 10 — Phase 3: approval queue and execution modes

Status: **in progress**

## Goal
Proves R6 and R7: per connection a mode, `auto` runs immediately, `approval` parks the call until a
human decides on the page, and a rejection comes back to the model as a structured error with an
optional typed reason.

## Design
- `daemon/approval.py`: a queue keyed by the history row id, guarded by one `threading.Condition`.
  The tool call blocks on it up to `approval_timeout_sec`; on expiry the call is marked `timeout`.
- The decision is stored in the same `calls` table (`approval` column: pending / approved /
  rejected / timeout / auto), so the queue and the history cannot drift apart.
- `control.py` gains `pending`, `approve`, `reject`, and a `watch` command so the page gets pushed
  events instead of polling.
- A rejection returns `isError: true` with the reason, because a refusal is a tool *result*: the
  model must see why, not a protocol error.

## What is deliberately NOT built on
MCP elicitation. It asks the user behind the MCP client, not the person watching the Cockpit page,
and its wire behaviour changed in the 2026-07-28 revision. We own the protocol instead — see
`DESIGN-analysis.md` §5.1.

## Done when
A parked call appears in the queue, is rejected with a reason from the control socket, and the model
receives that reason verbatim; and a timeout produces "not approved (timeout)".

## How it was solved

`daemon/approval.py` holds only "which calls are still waiting", keyed by the history row id, with one
`threading.Condition`. The decision itself is written to `calls.approval`, so the queue and the
history cannot drift apart.

- `auto` returns immediately.
- `approval` parks, pushes a `pending` event, and blocks up to `approval_timeout_sec`. On expiry the
  call is marked `timeout` and the model is told "nobody answered in time" — it does not run.
- A rejection returns `isError: true` with the operator's reason, or a default reason if the box was
  left empty. A refusal is a tool **result**, so the model sees why.

`control.py` gained `pending`, `approve`, `reject` and `watch`. `watch` keeps a connection open and
the daemon pushes events, so the page does not poll; events carry the argv so the page need not
fetch it.

## Bugs the tests caught
1. `approval.QUEUE.resolve(db.CON, ...)` passed the connection to a bound method — `self` became the
   connection.
2. The `watch` branch of `handle_line` referenced `conn`, which was not a parameter.
3. Two older tests broke once the default tier became `read_only`: on a machine without bubblewrap the
   daemon correctly refuses, so the protocol and history tests failed for the wrong reason. They now
   use `tier=admin` explicitly, with a comment saying why.
4. A missing binary is now reported by `sh` (the limits wrapper) rather than by Python's
   `FileNotFoundError`, so the assertion accepts either wording.

## Results
`tests/test_approval.py`: **16 passed**. All five suites pass locally and on the target.

## Left for later
The timeout is per call and the model waits for it; the request/poll shape (two tools) from
`DESIGN-analysis.md` §5.2 is still not built. If a real client's timeout is shorter than ours, that
is the change to make.
