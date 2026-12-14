# 65 — remote-run-tests.sh feeds the .sh tests to python3

## Found while

Running the full suite remotely for issue 64: `tools/remote-run-tests.sh` with no args runs
`ls tests/test_*`, which includes `test_daemon_install.sh` and `test_generate_install.sh` — the
case statement only special-cases `*.js` (node) and sends everything else to `python3`, so both
die with `SyntaxError` and OVERALL says "at least one test FAILED" even when every real test
passed. Pre-existing since the install regression tests were added (issue 21, bf9f8dd); earlier
full runs must have listed the .py tests explicitly.

## Fix

Add a `*.sh) bash "$t"` branch to the case statement (the two install tests are POSIX sh with a
regression harness of their own). Then the default full run is meaningful again.

## Status

- [x] issue written
- [ ] case branch + a remote full run all-green
## Second half (found while testing the fix)

With the .sh branch in place, test_generate_install.sh ran but failed: it needs
`tools/generate_install.sh` on the target, and the runner only syncs `daemon tests plugin
config-DEFAULT.ini`. Fix: sync `tools/` too in BOTH transport paths, excluding `tools/remote.env`
(the credentials must not travel). test_daemon_install.sh needs nothing extra (passed already).

## Resolution (2026-12-14)

`*.sh) bash "$t"` branch added to the runner's case statement; `tools/` now syncs in both
transport paths (scp + tar pipe for sshpass, tar list for the ssh-run.py fallback) with
`--exclude=tools/remote.env` so the credentials stay home. The 05-RUN-AND-TEST.md note that
documented the old behaviour is rewritten. Verified: the default full run on the target is now
green - 379 PASS, 0 FAIL, exit=0, with both .sh tests executing.
