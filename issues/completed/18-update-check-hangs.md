# 18 — Update check hangs on "Checking for updates…" with no way to see why

Status: **in progress**

## Symptom (server, real Cockpit)
After installing, the page stays on "Checking for updates…" forever. The spawn promise never
settles (or settles into a path we cannot see), and the page has neither a timeout nor any log.

## What we know
- The check runs `cockpit.spawn(["curl","-fsSL", api])` with no options, no timeout, no logging.
- The installer's curl from the same machine worked, so basic connectivity is fine — but the
  spawn runs through cockpit-bridge as the Cockpit session user, which can differ (env, proxy).
- Without logs we are guessing. The operator cannot open devtools easily either.

## Fix
- `checkUpdate()`: try/catch around the spawn call itself, a 15 s watchdog that turns a stuck
  check into a visible "timed out" status, and `console.log` breadcrumbs at every step
  (start, raw response head, parsed tag, finish, error).
- `installUpdate()`: same breadcrumbs.
- Test: a spawn that never settles must end in the timeout status, not hang.
## How it was solved

`checkUpdate()` now: try/catch around the spawn call itself (a spawn that cannot start says so),
a 15 s watchdog (`UPDATE_CHECK_TIMEOUT`) that turns a stuck check into a visible "timed out"
status, and `console.log("[update] ...")` breadcrumbs at every step — start, response head,
parsed tags, finish, errors — in both check and install. Test: a never-settling spawn ends in
the timeout status (18 PASS in test_update.js).

The root cause on the server is still unknown until the operator sees the new status/console:
the likely suspects are the cockpit-bridge spawn not settling (auth/PATH/proxy differences
between the ssh shell and the bridge) or curl hanging on the API host from the bridge's
environment. The breadcrumbs + timeout make the next report decisive.
