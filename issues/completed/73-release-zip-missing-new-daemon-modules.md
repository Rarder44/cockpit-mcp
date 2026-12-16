# 73 — The release zip drops daemon modules added after the generator's file list froze

## THE operator's live-host root cause (2026-12-16)

Symptoms: install transcript all green (restart included), page "daemon unreachable, socket
does not exist", "in the log there is no error".

Chain:
- Issue 67 (8f6283c) added daemon/privilege.py; control.py and mcp_http.py import it.
- tools/generate_install.sh ships an EXPLICIT file list; privilege.py was never added.
- The release workflow (.github/workflows/release.yml) builds every release zip with that
  generator → every release zip from v67 on is missing daemon/privilege.py.
- The operator's host installed "daemon code from release v69" (fetch_daemon) → its daemon
  tree has no privilege.py → `python3 -m daemon.main` dies with an ImportError AT IMPORT
  TIME, before main() runs: no stage 1, no tee, no log line, no socket. Type=simple makes
  `systemctl restart` return 0 anyway → "[ok] restart", SUMMARY 0 failed. The only record is
  the journal - which is why "the log has no error".
- Same class as issue 44: "v30 shipped without docker_ro_proxy.py and the daemon died with
  an ImportError on the first update" - and tests/test_generate_install.sh ALREADY checks
  "every daemon/*.py module of the repo must be in the zip", but only when run locally.

## Fix

- tools/generate_install.sh: the daemon entries come from `daemon/*.py` in the repo, not a
  frozen list (the plugin/ files stay explicit - they are stable). The completeness check
  keeps validating the explicit ones.
- daemon/main.py: the runtime-module imports (control, db, docker_ro_proxy, mcp_http - the
  ones that pull in privilege/approval) move INSIDE main(), after the log tee is up (issue
  70), so an import-time failure lands in the log file the page reads instead of dying
  silently before any output exists. `config` stays at module top: pre_log_path needs it and
  config.py has been in every zip since phase 1.
- tests/test_daemon_startup_log.py gains the import-failure case: a daemon/ tree copied with
  privilege.py removed must exit non-zero AND say "privilege" in the log file.

## Operator's host, right now

Either wait for the next release and re-run the installer (fetch_daemon then pulls a complete
daemon tree), or copy the one missing file:

    sudo curl -fsSL https://github.com/Rarder44/cockpit-mcp/raw/main/daemon/privilege.py \
        -o /usr/share/cockpit-mcp-daemon/daemon/privilege.py
    sudo systemctl restart cockpit-mcp

## Resolution

(to be filled in when done)
## Resolution

generate_install.sh: the daemon entries come from `daemon/*.py` in the repo (plugin files stay
explicit); the completeness check still validates them. main.py: control/db/docker_ro_proxy/
mcp_http imported inside main() after the tee (issue 70), so an import-time failure lands in the
log file too; test_daemon_startup_log.py proves it with a tree copied minus privilege.py.
test_generate_install.sh (zip has every daemon/*.py) now green: 15 checks.

Operator's host: this WAS the root cause - their v69 zip had no privilege.py, the daemon died
with an ImportError at import time (before the tee existed), restart still returned [ok]. Fix
now: copy the file from main (command above) + restart; or re-run the installer once v70+ ships
(the complete daemon tree + the issue-71 verification will then confirm it).
