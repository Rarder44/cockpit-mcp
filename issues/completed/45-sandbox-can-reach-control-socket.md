# 45 — sandbox can reach the daemon's control socket

## Observation (live, 2026-12-12, read_only tier, checkbox off)
`/run/cockpit-mcp/` is fully visible inside the sandbox (ro-bound /run) and `connect()` on unix
sockets is NOT stopped by a ro mount (measured in issue 27's analysis). From a read_only command:

- `connect('/run/cockpit-mcp/daemon.sock')` → YES, and a harmless `{"cmd":"recent","limit":2}`
  came back with the history — including the very call running the query.
- The protocol (daemon/control.py) exposes WITHOUT authentication: `token` (the system Bearer
  token itself), `set_settings` (tier/mode/docker checkbox, persisted), `approve`/`reject`
  (parked commands — a sandboxed command could approve ITSELF, defeating approval mode),
  `delete` (wipe history), `connections`, `search`, ...
- `docker-ro.sock` lives in the same directory: with the checkbox OFF the model can still use the
  read-only Docker API through `/run/cockpit-mcp/docker-ro.sock`, bypassing the operator's choice.
  (Only read-only, but still a bypass.)

The socket is 0666, so even the user tier (uid 1000) can connect.

## Fix
Punch an empty tmpfs over `/run/cockpit-mcp` inside the sandbox — the sandboxed commands have no
legitimate need for that directory; the Cockpit page connects to it from the HOST side. Add the
path to HIDE_SOCKETS (the conditional-punch mechanism, issue 27) so it applies wherever punches
are built, and apply the punches to the USER tier too (it currently gets none: no /run/dbus punch
either — the same ro-mount-does-not-stop-connect logic applies to it).

## Side observation (NOT fixed here)
The user tier never got the /run/dbus punch, so D-Bus connect() works from it as well (the socket
is 0666-ish and connect is not a file write). With this fix the user tier gets the dbus punch too
via the shared _punches().

## Steps
1. [x] issue written
2. [x] sandbox.py: HIDE_SOCKETS += /run/cockpit-mcp; punches for the user tier
3. [x] tests/test_sandbox.py: directory empty inside read_only and user sandboxes (skipped on the
      Alpine target: the daemon is not installed there; live verify below is the real proof)
4. [x] docs: README
5. [x] commit+push (3f0397a, v32), operator updated, live verified: /run/cockpit-mcp empty
      inside the sandbox, connect() to daemon.sock and docker-ro.sock -> ENOENT, docker.sock
      still masked, EROFS and host-kill-blocking sanity checks still pass (call 64).