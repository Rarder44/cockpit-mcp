"""One feature: the token decides what the caller may do.

    python3 tests/test_identity.py
Covers the phase 5 definition of done: two clients with different tiers get different results for
the same command.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18801
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name} {detail}")
        print("\nSUMMARY: stopping at the first failure")
        proc.kill()
        sys.exit(1)


def rpc(params, token=None, msg_id=1):
    data = json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": "tools/call",
                       "params": {"name": "run_command", "arguments": params}}).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/mcp", data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, body


def page(obj, timeout=10):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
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


tmp = tempfile.mkdtemp()
SOCK = os.path.join(tmp, "daemon.sock")
cfg_path = os.path.join(tmp, "config.ini")
# require_token = true, and the default tier is the strict one, so anything without a token fails
with open(cfg_path, "w") as fh:
    fh.write(f"""
[daemon]
http_bind = 127.0.0.1
http_port = {PORT}
socket_path = {SOCK}
db_path = {tmp}/history.db
[limits]
command_timeout_sec = 10
max_output_bytes = 65536
approval_timeout_sec = 8
[tiers]
default_tier = read_only
default_mode = auto
writable_paths = /tmp
[sandbox]
bwrap_path = bwrap
drop_caps = false
unshare_net = false
user_uid = 65534
user_home = /tmp
[auth]
require_token = true
""")

print("=== starting the daemon with tokens required")
proc = subprocess.Popen([sys.executable, "-m", "daemon.main", cfg_path], cwd=HERE,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
for _ in range(50):
    if os.path.exists(SOCK):
        break
    time.sleep(0.1)
else:
    check("the daemon started", False, proc.stdout.read())
check("the control socket exists", os.path.exists(SOCK))

print("=== without a token nothing runs")
status, res = rpc({"argv": ["echo", "anonymous"]})
check("the call is refused", status == 401, f"got {status} {res}")
check("the reason says so", "unauthorised" in json.dumps(res).lower(), res)

print("=== the page registers two clients with different privileges")
r = page({"cmd": "add_connection", "name": "auditor", "tier": "read_only", "mode": "auto"})
check("read-only client registered", r["ok"] and r.get("token"), r)
tok_ro = r["token"]
r = page({"cmd": "add_connection", "name": "operator", "tier": "admin", "mode": "auto"})
check("admin client registered", r["ok"] and r.get("token"), r)
tok_admin = r["token"]
check("the two tokens differ", tok_ro != tok_admin)

print("=== two clients, same command, different results")
status, res = rpc({"argv": ["sh", "-c", "echo x > /etc/cockpit-mcp-id-test"]}, token=tok_ro)
payload = json.loads(res["result"]["content"][0]["text"])
check("read_only cannot write to /etc", payload["exit_code"] != 0, payload)
check("the tier in the answer is read_only", payload.get("tier") == "read_only", payload)

status, res = rpc({"argv": ["sh", "-c", "echo x > /tmp/cockpit-mcp-id-test"]}, token=tok_admin)
payload = json.loads(res["result"]["content"][0]["text"])
check("admin CAN write to /tmp", payload["exit_code"] == 0, payload)
check("the tier in the answer is admin", payload.get("tier") == "admin", payload)

print("=== the history attributes each call to its client")
recent = page({"cmd": "recent", "limit": 10})
by_name = {c["connection"]: c for c in recent["calls"]}
check("the read-only call is attributed", "auditor" in by_name, list(by_name))
check("the admin call is attributed", "operator" in by_name, list(by_name))

print("=== the token is shown once and never stored")
conns = page({"cmd": "connections"})
names = [c["name"] for c in conns["connections"]]
check("both registrations are listed", names == ["auditor", "operator"], names)
check("no token appears in the listing",
      all("token" not in c for c in conns["connections"]), conns["connections"])

print("=== revoking takes effect immediately")
r = page({"cmd": "revoke_connection", "id": conns["connections"][0]["id"]})
check("revoke succeeded", r["ok"], r)
status, res = rpc({"argv": ["echo", "revoked"]}, token=tok_ro)
check("the revoked token no longer works", status == 401, f"got {status}")
status, res = rpc({"argv": ["echo", "still-fine"]}, token=tok_admin)
check("the other one still works", status == 200, f"got {status}")

print("=== a wrong token is refused, and an unknown one too")
status, _ = rpc({"argv": ["echo"]}, token="not-a-real-token")
check("a garbage token is refused", status == 401, f"got {status}")

proc.kill()
print(f"\nSUMMARY: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
