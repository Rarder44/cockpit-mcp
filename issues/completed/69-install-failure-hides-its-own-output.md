# 69 — A failed install shows an empty message: the failure details live on stdout, catch() drops them

## Request (operator report, 2026-12-16)

After the issue-68 fix the Install button found the real installer
(`/usr/share/cockpit/cockpit-mcp/install.sh`), but running it failed with:

    could not run /usr/share/cockpit/cockpit-mcp/install.sh:

...and nothing after the colon. The operator cannot see WHY the install failed.

## Root cause

Two facts combine:

1. `plugin/install.sh` reports every step on **stdout** (`say`/`fail`/`note`/`echo`), ending
   with `SUMMARY: N ok, M failed, K skipped` and `exit 1` when something failed. Its stderr
   stays empty except for the "must run as root" case.
2. `doInstall()` in app.js spawns with `err: "message"` (the rejection message = stderr) and
   its catch shows only `err.message || err`. The cockpit docs are explicit that the process
   that ran and produced output before failing hands it over as the **second argument** of the
   rejection handler: `catch((exception[, data]) => ...)`. doInstall ignores it.

So a normal failure (root, some step red, exit 1, empty stderr) renders as
"could not run X: " with nothing — the whole installer transcript, including which step
failed, is discarded. (The message also degrades to `String(err)` when `err.message` is the
empty string, which is what the operator saw.)

## Fix

- `doInstall`'s catch takes `(err, data)`: show the exit status / problem / message as the
  "why", and append the captured stdout when there is any — the operator sees the exact
  `[FAIL]` line and the SUMMARY.
- Wording: when output exists it says "the installer failed (<why>):" + the transcript;
  the old "could not run <path>: <why>" stays for the cases where nothing ran.

## Tests

tests/test_install_probe.js: the spawn stub becomes a fake promise that delivers
`(exception, data)` like cockpit does (a native Promise rejects with ONE argument, so the
second-argument contract was untestable before); a failing install now shows the exit status
AND the stdout transcript in the install log box.

## Resolution

Done. `doInstall`'s catch is now `function (err, data)`: the why is `err.message || err.problem
|| "exit status N"`, and when cockpit delivered pre-failure stdout it is appended under
"the installer failed (<why>):" — the operator sees the exact `[FAIL]` line and the SUMMARY.
The spawn stub in tests/test_install_probe.js became a fake promise for exactly this reason:
a native Promise rejects with ONE argument, so cockpit's (exception, data) contract was
untestable before and the dropped second argument went unnoticed.

Note for whoever debugs the operator's host next: the failure itself is whatever step went red
in that transcript — run `sudo sh /usr/share/cockpit/cockpit-mcp/install.sh` from a terminal to
see it directly; the likely candidates are the GitHub download in fetch_daemon (needs network +
python3), the package-manager step for bubblewrap, or the systemctl restart.