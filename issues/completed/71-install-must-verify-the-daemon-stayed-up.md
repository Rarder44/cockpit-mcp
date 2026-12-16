# 71 — install.sh must verify the daemon STAYED up, not just that restart returned 0

## Request (operator report, 2026-12-16)

The installer transcript ends "SUMMARY: 14 ok, 0 failed" — restart included — yet the socket
never appears and the page stays "daemon unreachable". The install reported success for a
daemon that was not running.

## Root cause

`run "restart cockpit-mcp" systemctl restart cockpit-mcp.service` treats exit 0 as success.
With `Type=simple`, `systemctl restart` succeeds the moment the process is FORKED: a daemon
that dies instantly (bad config — issue 70 is why that reason is invisible — or any crash)
still gets "[ok] restart", the SUMMARY says 0 failed, and the script exits 0. Nothing ever
checks that the service is actually active afterwards, nor that the control socket the page
dials exists. AGENTS.md is explicit about this shape: before waiting for an outcome, check
whether the action actually started (state transition, status file) and fail fast otherwise.

## Fix

After the restart (non-dry runs only):

1. Give the daemon ~1s to prove itself, then poll tightly (0.25s steps, short cap ~3s):
   success = `systemctl is-active --quiet cockpit-mcp.service` AND the control socket exists
   (`-S $RUNDIR/daemon.sock` — the very path the page dials, app.js SOCKET).
2. Active + socket → `[ok] cockpit-mcp is running and the control socket is there`.
3. Otherwise → `[FAIL] cockpit-mcp is NOT running after the restart` AND dump
   `journalctl -u cockpit-mcp -n 20` into the transcript (the only place a startup failure is
   written, see issue 70), so the reason is visible right where the operator is looking.
   journalctl missing → a line saying so. The [FAIL] makes SUMMARY non-zero → the script exits
   1 → the page (issue 69) shows this whole transcript.

Dry runs keep the old behaviour (a `[dry]` note; no polling, no systemctl calls).

## Tests

tests/test_daemon_install.sh gains:
- grep checks (the file's established style for systemctl behaviour: the dev machine may not
  have systemctl): the script queries is-active, checks the socket, dumps the journal.
- a functional run with fake bins on PATH (`id` pretending root, `systemctl` whose is-active
  says DEAD, `journalctl` printing a marker): the install must exit 1, say NOT running, show
  the journal marker, and the fake systemctl must have been queried. ~4s, no root, no network
  (the sibling daemon/ path is taken; the config is a temp file that "already exists").

## Resolution

(to be filled in when done)
## Resolution

After the restart: sleep 1, then poll (0.25s steps, 8 tries, `sleep 0.25 || sleep 1` fallback):
success = `systemctl is-active --quiet` AND `-S $RUNDIR/daemon.sock`. Dead → [FAIL] +
journalctl -n 20 dumped into the transcript (note when journalctl is absent). Dry runs keep the
old [dry] path. tests/test_daemon_install.sh: 4 grep checks + a functional run with fake bins
(pretend-root id, DEAD systemctl logging its calls, marker journalctl, exit-0 dnf) - dead daemon
→ "NOT running" + exit 1 + journal marker, 3.2s total, no root/network. 14 checks green.
