# 20 — The operator wants errors visible DIRECTLY ON THE PAGE, no ssh

Status: **completed**

## What the operator asked
"From now on I just want to update and see DIRECTLY ON THE PAGE the log of any errors or test
scripts." Today a failure (like issue 19's EACCES) is only visible via `ssh + journalctl`. The
page already shows the install/update output (`#install-log`), but the daemon's own log —
startup stages, bind failures, sandbox errors — is not.

## Fix
- Daemon tees all stdout/stderr to a log file: new `[daemon] log_path` (default
  `/var/log/cockpit-mcp.log`, mode 0644 so the page can read it). Old config.ini files without
  the key keep working: tolerate the missing key like `sandbox`/`auth` already do. A log file that
  cannot be opened is a warning, never a reason for the daemon to die.
- Page: a "Daemon log" section with a Refresh button; `loadLog()` runs `tail -n 120 <log_path>`
  via cockpit.spawn (no root needed: the file is 0644) and also loads after install/update.

## Files
- daemon/config.py, config-DEFAULT.ini, daemon/main.py
- plugin/index.html, plugin/app.js, plugin/style.css
- tests/test_daemon_log.py (new, small: config default + tee behaviour)

## How it was solved
- `daemon/main.py`: `_Tee` class + `open_log()`; stdout/stderr are teed right after the config
  loads (stage 2/5). A log that cannot be opened is a warning, the daemon runs anyway.
  Stages renumbered 1/5..5/5.
- `daemon/config.py`: `log_path` tolerated as missing (same pattern as sandbox/auth), default
  `/var/log/cockpit-mcp.log`; `config-DEFAULT.ini` documents it.
- Page: "Daemon log" section + Refresh button; `loadLog()` spawns `tail -n 120 <log_path>`
  (0644 file, no root), runs at startup, on connect, after install/update retries.
- Tests: test_daemon_log.py 10/10, test_plugin.js 29/29 (spawn stub added + log checks),
  test_update.js 21/21 (counts only curl spawns now), test_control_socket.py 15/15 (issue 19).