# 21 — Update never updates the daemon; "Install" shows "not-found"

Status: **completed**

## What the operator reported (after updating to v9)
- Daemon log: `/var/log/cockpit-mcp.log` does not exist -> the RUNNING daemon is still the old
  code (no tee), or not running at all.
- Banner still "[Errno 13] Permission denied" -> still the old control.py (no chmod), or a stale
  socket file left by a dead daemon (permission check happens before connect, so a stale root-owned
  0755 socket gives EACCES to a non-root connector forever).
- Clicking "Install" shows "not-found" in the log box under Commands -> cockpit.spawn could not
  exec the script. install.sh has `#!/usr/bin/env bash`; on a host without bash (Alpine-style)
  exec fails with ENOENT and cockpit calls that "not-found". Same for the updater's
  `spawn(["bash", ...])`.

## Root causes (read from the code, all three real)
1. `plugin/install.sh`: the release path (no sibling daemon/) has
   `elif [ -f "$DDEST/daemon/main.py" ]; then note "... leaving it alone"` — a release ALWAYS ships
   new daemon code, so updates skip it forever. This is why v9 changed nothing on the server.
2. The unit step runs `systemctl start`, a no-op on a running service: the old process would keep
   running even with new code.
3. bash dependency: shebang `#!/usr/bin/env bash` + `spawn(["bash", ...])` in app.js.

## Fix (doing now)
- install.sh: when there is no sibling daemon/, ALWAYS fetch the release zip and refresh
  `$DDEST/daemon/` (overwrite). Shebang to `#!/bin/sh` (script is POSIX: no [[, no arrays).
- Unit step: `systemctl restart` instead of `start` (restart also starts a stopped service).
- app.js: updater spawns `sh` not `bash`; doInstall spawns `["sh", path]` so a missing bash cannot
  break the button; close-event problem "not-found" becomes a plain sentence ("the socket file
  does not exist - the daemon is not running"); install-failure messages say which step failed.
- Tests: test_daemon_install.sh gains "an existing install is REFRESHED, not left alone",
  "restarts instead of starts", "valid POSIX sh" (9/9); test_update.js expects `sh` (21/21);
  test_plugin.js checks the not-found sentence (30/30); test_generate_install.sh checks the pure
  installer is POSIX sh (15/15).

## Still open: what the server actually runs
The fixes assume the page's updater can reach the server. If the server has no bash, the v9 page
(updater spawns "bash") cannot self-update in-page; use instead:
`curl -fsSL https://github.com/Rarder44/cockpit-mcp/releases/download/vN/install.sh | sudo sh`
(the pure installer is POSIX since this release). If the server has no systemd at all, install.sh
only notes it and the daemon must be started by hand - the operator should paste the output of
`command -v bash systemctl; ps aux | grep daemon.main` to decide.