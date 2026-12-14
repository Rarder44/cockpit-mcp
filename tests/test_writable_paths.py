"""One feature: the writable-path exceptions (issue 60) travel set_settings -> settings table
-> the replies, the way tier/mode have since issue 24.

    python3 tests/test_writable_paths.py
"""
import json
import os
import socket
import sys
import tempfile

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
db_path = os.path.join(tmp, "history.db")
con = db.connect(db_path)
check("history opens", con is not None)
# http_bind/http_port are what the "settings" reply builds the mcp_url from (issue 25)
cfg = {"default_tier": "read_only", "default_mode": "auto", "writable_paths": ["/tmp"],
       "http_bind": "0.0.0.0", "http_port": 9090}
srv = control.serve({"cfg": cfg, "con": con}, SOCK)
check("socket file created", os.path.exists(SOCK))

print("=== set_settings carries the exceptions")
r = ask({"cmd": "set_settings", "writable_paths": ["/srv/data", "/home/me/work"]})
check("the reply echoes them", r["ok"] and r["writable_paths"] == ["/srv/data", "/home/me/work"], r)
check("the live cfg has them", cfg["writable_paths"] == ["/srv/data", "/home/me/work"], cfg)
check("tier/mode were kept", r["tier"] == "read_only" and r["mode"] == "auto", r)
r = ask({"cmd": "settings"})
check("the settings reply carries them", r["writable_paths"] == ["/srv/data", "/home/me/work"], r)

print("=== they persist in the settings table, like tier/mode do")
row = db.get_setting(con, "writable_paths")
check("the table holds the JSON", json.loads(row or "null") == ["/srv/data", "/home/me/work"], row)
# main.py reloads them over config.ini at startup with the issue-24 pattern; here only the
# storage half is checked - the load is the same get_setting call.
con2 = db.connect(db_path)
check("a fresh connection reads them back",
      json.loads(db.get_setting(con2, "writable_paths") or "null") == ["/srv/data", "/home/me/work"])
con2.close()

print("=== whitespace around the lines is trimmed, empty lines dropped")
r = ask({"cmd": "set_settings", "writable_paths": ["  /srv/data  ", "", "  "]})
check("only the real paths survive", r["ok"] and r["writable_paths"] == ["/srv/data"], r)

print("=== the operator's decisions: '/' is accepted as it comes, an empty list clears")
r = ask({"cmd": "set_settings", "writable_paths": ["/"]})
check("'/' goes through", r["ok"] and r["writable_paths"] == ["/"], r)
r = ask({"cmd": "set_settings", "writable_paths": []})
check("an empty list clears them", r["ok"] and r["writable_paths"] == [], r)

print("=== a non-list is data, not a crash")
r = ask({"cmd": "set_settings", "writable_paths": "/srv/data"})
check("a string is refused", not r["ok"] and "list of strings" in r.get("error", ""), r)
r = ask({"cmd": "set_settings", "writable_paths": ["/srv", 5]})
check("a non-string entry is refused", not r["ok"], r)

print("=== a tier-only change leaves the paths alone")
ask({"cmd": "set_settings", "writable_paths": ["/srv/data"]})
r = ask({"cmd": "set_settings", "tier": "admin"})
check("the paths are still there", r["ok"] and r["writable_paths"] == ["/srv/data"], r)
check("the cfg kept them", cfg["writable_paths"] == ["/srv/data"], cfg)

srv.close()
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)