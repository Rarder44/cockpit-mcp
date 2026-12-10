# 22 — Daemon: delete one command from the history

Status: **completed**

The page's new commands table has a delete button per row (operator's request, issue 23). The
daemon has no way to remove a row yet.

## Fix
- `db.delete(con, row_id)`: DELETE FROM calls, True if a row went, False otherwise (errors are
  data, same as everywhere else here).
- `control.py`: `{"cmd": "delete", "id": N}` -> ok/False.
- Test: a section in test_control_socket.py (delete removes the row, missing id reports False).

## How it was solved
`db.delete()` + `{"cmd": "delete"}` in control.py; test_control_socket.py 18/18.
