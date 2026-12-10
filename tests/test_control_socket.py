"""One feature: the Cockpit page can read the command history over the unix socket.

    python3 tests/test_control_socket.py
"""
import json
import os
import socket
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import control, db  # noqa: E402

passed = failed = 0
SOCK = None


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        print("\nSUMMARY: stopping at the first failure")
        sys.exit(1)


def ask(obj):
    """Send one request, get one response - exactly what the cockpit stream channel would do."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(SOCK)
    s.sendall((json.dumps(obj) + "\n").encode())
    buf = b""
    while b"\n" not in buf:
        d = s.recv(65536)
        if not d:
            break
        buf += d
    s.close()
    return json.loads(buf.decode())


print("=== starting the control socket on a temporary database")
tmp = tempfile.mkdtemp()
SOCK = os.path.join(tmp, "run", "daemon.sock")
con = db.connect(os.path.join(tmp, "history.db"))
check("history opens", con is not None)
row = db.record(con, ["echo", "via-page"], "/tmp", "read_only", "auto")
db.finish(con, row, 0, "via-page\n", 3, 65536)
db.record(con, ["journalctl", "-n", "5"], None, "admin", "approval")
cfg = {"default_tier": "read_only", "default_mode": "auto", "writable_paths": ["/tmp"]}
srv = control.serve({"cfg": cfg, "con": con}, SOCK)
check("socket file created", os.path.exists(SOCK))
# The daemon runs as root but the connecting side may not be: a umask-inherited rwxr-xr-x socket
# makes connect() fail with EACCES ("[Errno 13] Permission denied" on the page). Issue 19.
mode = os.stat(SOCK).st_mode
check("socket is connectable by non-root", mode & 0o006 == 0o006, oct(mode))

print("=== requests")
r = ask({"cmd": "status"})
check("status reports the tier and mode", r["ok"] and r["tier"] == "read_only", r)

r = ask({"cmd": "recent", "limit": 10})
check("recent lists both calls", r["ok"] and len(r["calls"]) == 2, r)
# NOTE: the delete section below removes `row`, so the checks after it expect one call left.
check("newest first", r["calls"][0]["argv"] == ["journalctl", "-n", "5"], r["calls"][0])
check("argv arrives as a list", r["calls"][1]["argv"] == ["echo", "via-page"])
check("output is NOT in the list", "output" not in r["calls"][0],
      "the page must fetch the body, not receive it (cockpit #12580)")

r = ask({"cmd": "get", "id": row})
check("get returns the output", r["ok"] and "via-page" in r["call"]["output"], r)

r = ask({"cmd": "search", "pattern": "journal"})
check("search finds the match", r["ok"] and len(r["calls"]) == 1, r)

print("=== the page can delete a command (issue 22)")
r = ask({"cmd": "delete", "id": row})
check("delete reports success", r["ok"] is True, r)
r = ask({"cmd": "get", "id": row})
check("the row is gone", r["ok"] and r["call"] is None, r)
r = ask({"cmd": "delete", "id": 99999})
check("deleting nothing says so", r["ok"] is False, r)

print("=== bad input is data, not a crash")
r = ask({"cmd": "nonsense"})
check("unknown cmd is reported", not r["ok"] and "unknown cmd" in r["error"], r)
r = ask({"cmd": "get", "id": "abc"})
check("a bad id is reported", not r["ok"], r)
r = ask({"cmd": "get", "id": 99999})
check("a missing id returns null", r["ok"] and r["call"] is None, r)

print("=== a second daemon must not steal the socket from the first")
# Unlinking the socket blindly would let a second instance take the path away from a running one,
# leaving the running daemon deaf. serve() has to refuse instead.
try:
    control.serve({"cfg": cfg, "con": con}, SOCK)
    check("a second daemon is refused", False, "it started anyway and took the socket")
except OSError as e:
    check("a second daemon is refused", "already listening" in str(e), str(e))
check("the first daemon still has its socket", os.path.exists(SOCK))

srv.close()
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
