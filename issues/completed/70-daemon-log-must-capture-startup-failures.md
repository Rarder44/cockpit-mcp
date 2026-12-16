# 70 — The daemon log must capture startup failures: the tee goes up BEFORE config.load()

## Request (operator report, 2026-12-16)

The install transcript is all green (restart included), yet the page says the socket does not
exist, and "in the log there is no error". The page's Daemon log reads /var/log/cockpit-mcp.log.

## Root cause

`main()` loads the config (stage 1) and only THEN opens the log file and installs the tee
(stage 2). Every failure of `config.load()` — a missing asserted key, an unusable value, an
unparseable file — prints its reason to stderr, which at that moment is the real stderr: the
systemd journal. The log file the page reads never sees a word of it. A daemon that dies on
config validation is therefore invisible on the page: empty (or stale) log, no socket, and the
only clue is behind `journalctl`, which the operator does not have on the page.

This is exactly the reported state: green install, "no error" in the log, no socket.

## Fix

- `main.py`: read `[daemon] log_path` with a bare configparser parse FIRST (the documented
  default as fallback — the same value `config.load()` would settle on), open the log, install
  the tee, and only then run the real config load. Every later failure — bad config included —
  now lands in the file the page reads. Stage 2 keeps reporting the path; it no longer reopens
  the file (reopening would nest the tees and double-write every line).
- `open_log`/`_Tee` are untouched: if the log file cannot be opened, the daemon runs as before
  (warning, no tee) — this changes when the tee goes up, not what it does.

## Tests

tests/test_daemon_startup_log.py (new): run `python3 -m daemon.main` as a subprocess against a
config with an asserted key removed; the process must exit non-zero AND the reason (the key
name) must be in the log file the config names.

## Resolution

(to be filled in when done)
## Resolution

`pre_log_path()` (bare configparser read of log_path, documented default as fallback) + the tee
moved before `config.load()`; stage 2 only reports the path (no reopen - it would nest the tees
and double-write). tests/test_daemon_startup_log.py: bad config → non-zero exit + the key name in
the log file AND on the terminal. 4 checks green; a healthy daemon still boots clean (smoke).
