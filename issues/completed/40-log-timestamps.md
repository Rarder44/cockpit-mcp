# 40 — Timestamps in the daemon log

## Why
Diagnosing the "click took 160 seconds" report hit a wall: /var/log/cockpit-mcp.log has no
timestamps (the tee writes raw lines), and the journal has none either because the daemon
replaces its own stdout with the file (issue 20). Without park/decision times the delay cannot
be located. The log is the only record — it must say WHEN.

## Plan
- `daemon/main.py` `_Tee.write`: prefix every line that starts in the FILE with an ISO-8601
  local timestamp (`2026-12-11T18:14:05 `). The terminal stream stays untouched, so the
  foreground run looks as before. A line may arrive in several write() calls (print splits
  text and \n), so the timestamp is emitted at the start of each line, tracked by a flag.
- `tests/test_daemon_log.py`: the tee section gains checks — the file line starts with an
  ISO timestamp, the stream line does not, and a print split across two writes gets exactly
  one timestamp.

## Done-Solved: _Tee prefixes each FILE line with datetime.now().astimezone().isoformat(timespec=
"seconds") + " ", tracked by an _at_line flag so print()'s split writes get one timestamp.
Terminal stream untouched. test_daemon_log 13/13.
