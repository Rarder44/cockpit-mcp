# 19 — Page shows "Daemon unreachable on /run/cockpit-mcp/daemon.sock - [Errno 13] Permission denied"

## Symptom (server, real Cockpit)
The page cannot reach the daemon: connect() to the unix socket fails with EACCES, so the banner
says "Permission denied" and offers the Install button even though the daemon is running.

## Analysis
- The daemon runs as root (systemd unit, no User=). `control.serve()` binds the socket with the
  default umask (022) → `srwxr-xr-x root:root`, and `/run/cockpit-mcp` is `drwxr-xr-x`.
- Connecting to a unix socket needs WRITE permission on the socket file. The connecting process on
  the server side is not root → EACCES. (A missing socket would say "No such file"; a dead daemon
  would say "connection refused" — EACCES means the socket is there but not connectable.)
- cockpit-podman hits the same wall and ships `podman.socket` with `SocketMode=0666`. We are not
  socket-activated, so the equivalent is a chmod after bind in `serve()`.

## Fix (doing now)
- `daemon/control.py serve()`: after `srv.bind(path)`, `os.chmod(path, 0o666)` with a NOTE comment
  explaining the trade-off (any local user may connect; machine access is the trust boundary,
  same as the Cockpit page itself).
- Test: `tests/test_control_socket.py` gains a check that the socket is world-connectable.

## Result
`serve()` now chmods the socket to 0666 right after bind (with a NOTE about the trust boundary).
Self-healing on the server: the next daemon start unlinks the stale socket, rebinds and applies
the new mode - no manual fix needed beyond getting the new daemon code there. Test:
`tests/test_control_socket.py` 15/15 PASS, including `socket is connectable by non-root`.
On the server: update the daemon code (new release, or re-copy daemon/ to
/usr/share/cockpit-mcp-daemon and restart) - the fix lives in daemon/control.py.