"""One feature: the whole system has ONE Bearer token and system-wide tier/mode (issue 24).

    python3 tests/test_system_token.py
"""
import json
import os
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from daemon import control, db, mcp_http  # noqa: E402

passed = failed = 0
tmp = tempfile.mkdtemp()
SOCK = os.path.join(tmp, "daemon.sock")
PORT = 18766
BASE = f"http://127.0.0.1:{PORT}/mcp"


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


def rpc(token=None):
    data = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "run_command",
                                  "arguments": {"argv": ["echo", "via-system-token"]}}}).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read()


print("=== starting the daemon pieces on a temporary database")
con = db.connect(os.path.join(tmp, "history.db"))
check("history opens", con is not None)
cfg = {"default_tier": "admin", "default_mode": "auto", "writable_paths": ["/tmp"],
       "command_timeout_sec": 10, "max_output_bytes": 65536,
       "http_bind": "127.0.0.1", "http_port": PORT, "require_token": True}
srv = control.serve({"cfg": cfg, "con": con}, SOCK)

print("=== the token: one for the whole system, shown again, regenerable")
r = ask({"cmd": "token"})
check("the token is returned", r["ok"] and r.get("token"), r)
tok1 = r["token"]
r = ask({"cmd": "token"})
check("asking again shows the SAME token (the page must be able to copy it)",
      r["token"] == tok1, r)
r = ask({"cmd": "regenerate_token"})
tok2 = r["token"]
check("regenerate produces a different token", r["ok"] and tok2 != tok1, r)
r = ask({"cmd": "token"})
check("the new token is the stored one", r["token"] == tok2, r)

print("=== the system tier/mode are settings of the whole daemon")
r = ask({"cmd": "settings"})
check("settings reports the current tier/mode",
      r["ok"] and r["kind"] == "settings" and r["tier"] == "admin", r)
r = ask({"cmd": "set_settings", "tier": "read_only", "mode": "approval"})
check("set_settings accepts a valid pair", r["ok"] and r["tier"] == "read_only"
      and r["mode"] == "approval", r)
check("the daemon's own cfg followed", cfg["default_tier"] == "read_only", cfg)
check("and it persists in the db", db.get_setting(con, "default_tier") == "read_only")
r = ask({"cmd": "set_settings", "tier": "superuser"})
check("an invalid tier is refused", not r["ok"], r)

# issue 27: the Docker/Podman switch rides with settings and persists like tier/mode
print("=== the Docker/Podman switch is a persisted setting (issue 27)")
r = ask({"cmd": "settings"})
check("it defaults to off (hidden)", r.get("expose_container_sockets") is False, r)
r = ask({"cmd": "set_settings", "tier": "read_only", "mode": "approval",
         "expose_container_sockets": True})
check("set_settings turns it on", r["ok"] and r["expose_container_sockets"] is True, r)
check("the daemon's own cfg followed", cfg["expose_container_sockets"] is True, cfg)
check("and it persists in the db", db.get_setting(con, "expose_container_sockets") == "true")
r = ask({"cmd": "set_settings", "tier": "read_only", "mode": "approval",
         "expose_container_sockets": False})
check("it turns back off", r["ok"] and r["expose_container_sockets"] is False, r)
# a tier/mode-only change must leave the switch as it was (not reset it)
ask({"cmd": "set_settings", "tier": "admin", "mode": "auto", "expose_container_sockets": True})
r = ask({"cmd": "set_settings", "tier": "read_only", "mode": "approval"})
check("a tier/mode-only change leaves the switch alone",
      r["expose_container_sockets"] is True, r)

print("=== Bearer with the system token runs; a wrong one does not")
# back to admin/auto: a tier that needs no sandbox, and a mode that does not park for a human
# (the set_settings above deliberately left mode=approval, which would hang this call).
cfg["default_tier"] = "admin"
cfg["default_mode"] = "auto"
httpd = mcp_http.serve(cfg, con)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
status, body = rpc(tok2)
check("the system token is accepted", status == 200, (status, body))
check("the command actually ran", "via-system-token" in json.dumps(body), body)
status, body = rpc("totally-wrong")
check("a wrong token is refused", status == 401, (status, body))
status, body = rpc(None)
check("no token at all is refused when one is required", status == 401, (status, body))

httpd.server_close()
srv.close()
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)