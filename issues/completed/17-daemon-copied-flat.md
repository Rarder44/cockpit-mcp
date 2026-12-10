# 17 — install.sh copied the daemon flat: `No module named 'daemon'` persisted after a correct-looking install

Status: **completed**

## Symptom
Server: installer says `[ok] install daemon code in /usr/share/cockpit-mcp-daemon`, yet the unit
still dies with `No module named 'daemon'` (3rd report of the same error).

## Root cause (found by reading, proven by a 5-second loop)
`cp -a daemon/. "$DDEST/"` copies the *contents* of daemon/ flat into the work dir, but the unit
runs `python3 -m daemon.main` from there, which needs a `daemon/` **subdirectory** (a package).
The copy "succeeded" — to the wrong layout. Both copy paths (zip-sibling and GitHub-fetch) had it.

Feedback loop (Phase 1 of the diagnosing-bugs skill, done honestly this time before touching
code): `mkdir dest/daemon; cp -a daemon/. dest/; cd dest; python3 -c "import daemon"` →
ModuleNotFoundError, same as the server. After the fix: GREEN.

## Fix
- Both copy paths now target `$DDEST/daemon/` (zip path and fetch_daemon).
- `DDEST` is env-overridable so the test can run without root.
- `run()` shows the failing command's output instead of swallowing it (`>/dev/null 2>&1` was
  hiding real errors — the operator asked for "tons of logs"; the honest version shows them
  exactly when a step fails).
- The "already installed" check (`$DDEST/daemon/main.py`) is layout-correct, so the broken flat
  installs on existing hosts self-heal on the next run.

## Test
`tests/test_daemon_install.sh` (4 PASS): the layout requirement proven with real python (subdir
imports, flat does not — negative control), plus install.sh's dry-run plan targets the subdir.