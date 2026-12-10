# 13 — Phase 6: packaging and self-install

Status: **in progress**

## Goal
A clean target gets a working system from the page alone: the plugin detects that the daemon is not
installed and installs it.

## The constraint that shapes it
A plugin cannot discover its own install path at runtime (cockpit #12358). So the page cannot simply
say "run my own install.sh". It has to find it.

Chosen approach: probe a short list of known Cockpit package directories with `cockpit.file().read()`
and use the first one that exists. That keeps the plugin a plain directory copy, which is the whole
point of having no build step, and needs no root to discover anything.

## What the installer does
- Install `bubblewrap` (containment), `libcap-utils` (capsh, for the CAP_KILL drop) and
  `util-linux` (setpriv, for the user tier) via whichever package manager exists: apk, dnf, apt.
- Create `/var/lib/cockpit-mcp` (history) and `/run/cockpit-mcp` (socket).
- Write `config.ini` if absent, from the shipped defaults.
- Write and enable the systemd unit, then start it.
- Print a summary and fail loudly per step rather than silently.

## Testability
`install.sh --dry-run` prints what it would do and touches nothing, so the sequence can be verified
without root on a real system. The full install is not verifiable here.

## Deliberate
Installing a root systemd service is **not** done silently on page load. The page shows an
"Install" button and the operator presses it.

## How it was solved

`plugin/install.sh` detects the package manager (apk / dnf / apt-get), installs `bubblewrap`,
`libcap-utils` and `util-linux`, creates `/var/lib/cockpit-mcp` and `/run/cockpit-mcp`, writes
`config.ini` from the shipped defaults if absent, writes and enables the systemd unit, and starts it.
Every step reports itself and the script ends with a summary, so a partial failure names what is
missing. `--dry-run` prints the sequence and touches nothing, which is what makes it testable.

The page probes the known package directories for `install.sh` and shows an **Install** button when
the daemon is unreachable. Installing is never done silently on page load - the operator presses it,
and the output goes into a log box on the page.

## Verified on the real target
- `--dry-run`: 10 ok, 0 failed, 1 skipped, correctly choosing `apk` and noting that systemd is
  absent (this container runs s6).
- Real install as root: 10 ok, 0 failed - directories, config and dependencies all created.
- **The whole stack on the target**: daemon started with the installed config, `tools/list` answered
  over HTTP, a write attempt parked on the page, the page rejected it with a reason, the client
  received `the operator did not approve this command. Reason given: not in this session` with
  `isError: true`, and `/etc/leak` was **not** created.

## Two bugs found by trying to run two daemons
1. A second instance that failed to bind its port left a **stale socket file** behind, so the page
   would dial it and get "connection refused". Fixed: clean up on that exit path.
2. Worse: `serve()` unconditionally unlinked the socket, so a second instance could **steal the path
   from a running one** and leave it deaf. Fixed: probe the socket first and refuse if something
   answers. Now covered by `tests/test_control_socket.py`.

## Left for later
The systemd unit is written but untested - no systemd on this target. On a host with systemd the
operator gets the service; here the script says how to start it by hand.
